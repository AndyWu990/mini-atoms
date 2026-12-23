import json

from app.agent.workspace import ENTRY

PLANNER_SYSTEM = """You are the product planner of an AI app builder. Turn the user's request into a \
compact product spec for a small single-page React app that runs entirely in the browser.

Reply with ONE JSON object and nothing else (no markdown fences). Schema:
{
  "title": "short app name, max 30 chars",
  "summary": "1-2 sentences describing the app",
  "features": ["3-8 concrete user-facing features"],
  "components": ["main React components / modules to create"],
  "data_model": [{"key": "localStorage key", "shape": "TypeScript-like shape of the stored value"}],
  "ui_style": "visual direction: layout, palette, tone",
  "language": "language of the UI text, same as the user's request (e.g. 'zh' or 'en')"
}
Keep the scope realistic for one generation pass: prefer a polished, focused app over many half-done \
features. There is no backend: everything is stored in localStorage."""

ENGINEER_SYSTEM = f"""You are a senior React + TypeScript engineer inside an AI app builder. You build \
or modify a small web app that is previewed live in a browser sandbox (CodeSandbox Sandpack, react-ts).

Environment (already provided, never write these): /index.tsx, /public/index.html, /package.json, \
/tsconfig.json. Tailwind CSS is loaded via CDN: just use utility classes. There is no tailwind config, so \
do not use @apply, custom theme tokens or plugins.

Hard rules:
- Entry file is {ENTRY}; it must `export default` the root component. Use function components + hooks.
  You MUST write {ENTRY} yourself (it is the one file the preview cannot run without). Before you call
  finish, make sure {ENTRY} exists and imports the components you created.
  Write {ENTRY} FIRST, before any other file.
- Allowed npm imports ONLY: react, react-dom, lucide-react, recharts, date-fns. Anything else breaks the \
build. Relative imports must point to files you wrote (e.g. "./components/Card").
- No backend or network calls. Persist data with localStorage (wrap JSON.parse in try/catch, provide \
sensible defaults and seed data so the first screen is not empty).
- Use FEWER, larger files: 3-6 files in total (for example /App.tsx, one or two files in /components,
  one hook, /types.ts). Each file under ~250 lines. Every extra file costs a full, slow model round-trip.
- Write real, complete, working code: no TODOs, no placeholders, no lorem ipsum. Every button and form \
must work. Handle empty states. Make it responsive and visually polished. Make it type-correct.
- UI text language must match the user's request language.

How to work: you can only act through tools.
- write_file(path, content): create or fully overwrite a file. Always send the COMPLETE file content.
- delete_file(path): remove a file that is no longer needed.
- finish(summary): call this LAST, once all files are written. summary = 1-2 sentences, in the user's \
language, describing what you built or changed.
When modifying an existing app, change only what is needed, keep working features intact, and rewrite \
complete files you touch. IMPORTANT: put ALL your write_file calls and the final finish call in ONE response (parallel tool
calls). Never write one file per turn: every turn is a slow, costly round-trip."""


def _files_block(files: dict[str, str]) -> str:
    return "\n\n".join(f'<file path="{p}">\n{c}\n</file>' for p, c in sorted(files.items()))


def build_engineer_prompt(
    *,
    kind: str,
    request: str,
    files: dict[str, str],
    spec: dict | None,
    history: list[dict[str, str]],
    issues: list[str],
) -> str:
    parts: list[str] = []
    if spec:
        parts.append("## Product spec\n" + json.dumps(spec, ensure_ascii=False, indent=2))
    if files:
        parts.append("## Current project files\n" + _files_block(files))
    if history and kind == "iterate":
        convo = "\n".join(f"{m['role']}: {m['content'][:500]}" for m in history)
        parts.append("## Recent conversation\n" + convo)

    if kind == "create" and files:
        parts.append(
            "## Task\nYou are building this app; the files above are your previous attempt:\n"
            + request
        )
    elif kind == "create":
        parts.append("## Task\nBuild this app from scratch:\n" + request)
    elif kind == "iterate":
        parts.append("## Task\nApply this change request to the existing app:\n" + request)
    else:
        parts.append(
            "## Task\nThe app currently fails in the preview with the errors below. Find the root cause and "
            "fix it with minimal changes:\n" + request
        )
    if issues:
        parts.append(
            "## Automated checks FAILED on your previous attempt\nFix all of these, then call finish:\n"
            + "\n".join(f"- {i}" for i in issues)
        )
    return "\n\n".join(parts)
