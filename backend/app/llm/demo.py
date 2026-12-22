"""Offline provider (LLM_PROVIDER=demo): lets you run the whole pipeline without an API key.

It ignores the prompt's meaning and returns a canned planner spec plus a small working app.
Meant for smoke tests, CI and local development - not for real generation.
"""

import json
import re
from typing import Any

from app.llm.base import LLMResponse, StreamCallback, ToolCall, ToolCallDelta, ToolCallDone, Usage

APP_TSX = """import { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";

type Item = { id: number; text: string; done: boolean };
const KEY = "demo-items";

export default function App() {
  const [items, setItems] = useState<Item[]>(() => {
    try { return JSON.parse(localStorage.getItem(KEY) ?? "[]"); } catch { return []; }
  });
  const [text, setText] = useState("");
  useEffect(() => localStorage.setItem(KEY, JSON.stringify(items)), [items]);

  const add = () => {
    if (!text.trim()) return;
    setItems([...items, { id: Date.now(), text: text.trim(), done: false }]);
    setText("");
  };

  return (
    <main className="mx-auto max-w-md p-6">
      <h1 className="mb-4 text-2xl font-bold">__TITLE__</h1>
      <div className="mb-4 flex gap-2">
        <input className="flex-1 rounded border px-3 py-2" value={text}
          onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} />
        <button className="rounded bg-indigo-600 px-3 text-white" onClick={add}><Plus size={18} /></button>
      </div>
      <ul className="space-y-2">
        {items.map((i) => (
          <li key={i.id} className="flex items-center gap-2 rounded border p-2">
            <input type="checkbox" checked={i.done}
              onChange={() => setItems(items.map((x) => (x.id === i.id ? { ...x, done: !x.done } : x)))} />
            <span className={"flex-1 " + (i.done ? "line-through text-gray-400" : "")}>{i.text}</span>
            <button onClick={() => setItems(items.filter((x) => x.id !== i.id))}><Trash2 size={16} /></button>
          </li>
        ))}
      </ul>
    </main>
  );
}
"""


class DemoProvider:
    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        on_event: StreamCallback | None = None,
    ) -> LLMResponse:
        user_text = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        usage = Usage(input_tokens=len(str(user_text)) // 4, output_tokens=200)

        if not tools:  # planner
            m = re.search(r"User request:\s*(.+)", str(user_text), re.S)
            title = (m.group(1) if m else "Demo app").strip().splitlines()[0][:24] or "Demo app"
            spec = {
                "title": title,
                "summary": f"A small list app for: {title}",
                "features": [
                    "Add items",
                    "Mark items done",
                    "Delete items",
                    "Persist in localStorage",
                ],
                "components": ["App"],
                "data_model": [{"key": "demo-items", "shape": "Item[]"}],
                "ui_style": "clean, indigo accent",
                "language": "en",
            }
            return LLMResponse(content=json.dumps(spec), usage=usage, finish_reason="stop")

        if any(m["role"] == "tool" for m in messages):  # already wrote files
            return LLMResponse(content="done", usage=usage, finish_reason="stop")

        title = "Demo app"
        calls = [
            ToolCall(
                "c1",
                "write_file",
                json.dumps({"path": "/App.tsx", "content": APP_TSX.replace("__TITLE__", title)}),
            ),
            ToolCall(
                "c2",
                "finish",
                json.dumps({"summary": "Created a demo list app (offline demo provider)."}),
            ),
        ]
        if on_event:
            for i, c in enumerate(calls):
                await on_event(ToolCallDelta(i, c.name, c.arguments))
                await on_event(ToolCallDone(c))
        return LLMResponse(tool_calls=calls, usage=usage, finish_reason="tool_calls")
