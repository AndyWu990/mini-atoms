#!/usr/bin/env bash
# End-to-end smoke test with curl. Usage: scripts/smoke.sh [base_url] ["prompt"]
set -euo pipefail
BASE="${1:-http://localhost:8000}"
PROMPT="${2:-A pomodoro timer with task list}"
JAR="$(mktemp)"

echo "# create project"
RESP=$(curl -fsS -c "$JAR" -b "$JAR" -X POST "$BASE/api/projects" \
  -H 'content-type: application/json' -d "$(python3 -c 'import json,sys;print(json.dumps({"prompt":sys.argv[1]}))' "$PROMPT")")
RUN=$(echo "$RESP" | python3 -c 'import sys,json;print(json.load(sys.stdin)["run"]["id"])')
PID=$(echo "$RESP" | python3 -c 'import sys,json;print(json.load(sys.stdin)["project"]["id"])')

echo "# stream events of run $RUN (ends at run.completed / run.failed)"
curl -fsSN -b "$JAR" "$BASE/api/runs/$RUN/events"

echo "# replay from seq 3 (what a refreshed page does)"
curl -fsSN -b "$JAR" "$BASE/api/runs/$RUN/events?after=3" | grep -E '^(id|event):' | paste - -

echo "# project files"
curl -fsS -b "$JAR" "$BASE/api/projects/$PID" | python3 -c '
import sys, json
d = json.load(sys.stdin)
v = d["current_version"]
print("version", v["number"], "-", v["summary"]) if v else print("no version:", d["runs"][-1]["error"])
for p, c in (v["files"].items() if v else []): print(" ", p, len(c), "bytes")'

if [ "${EXPECT_PREVIEW:-0}" = "1" ]; then
  echo "# server-side preview (EXPECT_PREVIEW=1)"
  VID=$(curl -fsS -b "$JAR" "$BASE/api/projects/$PID" | python3 -c 'import sys,json;print(json.load(sys.stdin)["current_version"]["id"])')
  curl -fsS -D - -o /dev/null -b "$JAR" "$BASE/api/preview/$VID" | grep -iE '^(HTTP|content-security-policy)'
  # to a file first: `curl | grep -q` fails with curl error 23 when grep exits before the body is read
  PREVIEW_HTML=$(mktemp)
  curl -fsS -b "$JAR" -o "$PREVIEW_HTML" "$BASE/api/preview/$VID"
  grep -q 'id="root"' "$PREVIEW_HTML"
  rm -f "$PREVIEW_HTML"
  curl -fsS -o /dev/null "$BASE/api/preview-assets/tailwind.js"
  echo "preview ok"
fi
