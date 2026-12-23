import re
from typing import Any

from app.agent.prompts import ENGINEER_SYSTEM, build_engineer_prompt
from app.agent.types import AgentError, RunContext
from app.agent.workspace import ENTRY, PathError, ReservedPathError, normalize_path
from app.llm.base import StreamEvent, ToolCall, ToolCallDelta, ToolCallDone

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or fully overwrite a file with the given complete content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path, e.g. /App.tsx"},
                    "content": {"type": "string", "description": "Complete file content"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": "Delete a file that is no longer needed.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "Call last, after all files are written. Ends the task.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
        },
    },
]

_PATH_RE = re.compile(r'"path"\s*:\s*"((?:[^"\\]|\\.)*)"')


class EngineerStep:
    """Runs the tool-calling loop until the model calls finish(), mutating `ctx.files`."""

    name = "engineer"

    async def run(self, ctx: RunContext) -> None:
        attempt = 1 if not ctx.issues else 2
        label = "Writing code" if attempt == 1 else "Fixing issues found by the checker"
        await ctx.emit("step.started", step=self.name, label=label, attempt=attempt)

        ctx.summary = ""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": ENGINEER_SYSTEM},
            {
                "role": "user",
                "content": build_engineer_prompt(
                    kind=ctx.kind,
                    request=ctx.request,
                    files=ctx.files,
                    spec=ctx.spec,
                    history=ctx.history,
                    issues=ctx.issues,
                ),
            },
        ]
        wrote_anything = False

        for _turn in range(ctx.settings.engineer_max_turns):
            results: dict[str, str] = {}
            announced: set[int] = set()

            async def on_event(ev: StreamEvent, results=results, announced=announced) -> None:
                if isinstance(ev, ToolCallDelta):
                    # Announce the file as soon as its path is known, before the body finishes.
                    if ev.name == "write_file" and ev.index not in announced:
                        m = _PATH_RE.search(ev.arguments)
                        if m:
                            announced.add(ev.index)
                            await ctx.emit("file.writing", path=m.group(1))
                elif isinstance(ev, ToolCallDone):
                    results[ev.call.id] = await self._apply(ctx, ev.call)

            resp = await ctx.llm.chat(
                model=ctx.settings.llm_model_engineer,
                messages=messages,
                max_tokens=ctx.settings.max_tokens_engineer,
                tools=TOOLS,
                on_event=on_event,
            )
            ctx.usage.add(resp.usage)
            messages.append(resp.to_message())

            if not resp.tool_calls:
                messages.append(
                    {
                        "role": "user",
                        "content": "You must act through tools. Use write_file to write the files, "
                        "then call finish(summary).",
                    }
                )
                continue

            for call in resp.tool_calls:
                if call.id not in results:  # non-streaming providers
                    results[call.id] = await self._apply(ctx, call)
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": results[call.id]}
                )
                wrote_anything = wrote_anything or call.name == "write_file"

            if any(c.name == "finish" and results[c.id] == "OK" for c in resp.tool_calls):
                return

        if not wrote_anything:
            raise AgentError(
                "The engineer did not produce any files. Please try rephrasing your request."
            )
        ctx.summary = ctx.summary or "Updated the app."

    async def _apply(self, ctx: RunContext, call: ToolCall) -> str:
        try:
            args = call.parse()
        except ValueError as e:
            return f"ERROR: {e}. If your output was cut off, write smaller files."

        try:
            if call.name == "write_file":
                path = normalize_path(args.get("path", ""))
                content = args.get("content")
                if not isinstance(content, str) or not content.strip():
                    return "ERROR: content must be a non-empty string"
                size = len(content.encode("utf-8"))
                if size > ctx.settings.max_file_bytes:
                    await ctx.emit("file.rejected", path=path, reason="too large")
                    return (
                        f"ERROR: {path} is {size} bytes, over the {ctx.settings.max_file_bytes} limit. "
                        "Split it into smaller modules."
                    )
                action = "update" if path in ctx.files else "create"
                ctx.files[path] = content
                await ctx.emit("file.written", path=path, bytes=size, action=action)
                return f"OK: wrote {path} ({size} bytes)"

            if call.name == "delete_file":
                path = normalize_path(args.get("path", ""))
                if ctx.files.pop(path, None) is None:
                    return f"ERROR: {path} does not exist"
                await ctx.emit("file.deleted", path=path)
                return f"OK: deleted {path}"

            if call.name == "finish":
                if ENTRY not in ctx.files:
                    # Cheaper than a full Checker round-trip: same conversation, one more file.
                    return f"ERROR: {ENTRY} does not exist. Write it (default export of the root component), then call finish again."
                ctx.summary = str(args.get("summary", "")).strip()[:1000] or "Done."
                return "OK"
        except ReservedPathError as e:
            # The model wrote a file the sandbox provides anyway. Nothing is lost, so the timeline
            # hides it (silent) and the model is told to move on rather than retry.
            await ctx.emit(
                "file.rejected", path=str(args.get("path", "")), reason=str(e), silent=True
            )
            return f"SKIPPED: {e}. Do not write it; continue with the remaining files."
        except PathError as e:
            await ctx.emit("file.rejected", path=str(args.get("path", "")), reason=str(e))
            return f"ERROR: {e}"

        return f"ERROR: unknown tool {call.name!r}"
