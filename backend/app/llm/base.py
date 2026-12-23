"""Provider-neutral LLM interface.

Messages and tool schemas use the OpenAI chat format because it is the de-facto lingua franca
(OpenRouter, vLLM, Ollama, ... all speak it). To support another vendor, implement `LLMProvider`.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMError(Exception):
    """Raised by providers with a message that is safe to show to end users.

    `retryable` means "the provider was temporarily unavailable" (rate limit, timeout, 5xx):
    callers with a sensible fallback (the Planner) can degrade instead of failing the run.
    """

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string as produced by the model

    def parse(self) -> dict[str, Any]:
        try:
            data = json.loads(self.arguments or "{}")
        except json.JSONDecodeError as e:
            raise ValueError(f"arguments are not valid JSON ({e.msg})") from e
        if not isinstance(data, dict):
            raise ValueError("arguments must be a JSON object")
        return data


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    finish_reason: str | None = None

    def to_message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or None}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": c.arguments or "{}"},
                }
                for c in self.tool_calls
            ]
        return msg


@dataclass
class ToolCallDelta:
    """A tool call is being streamed; `arguments` is the (partial) JSON received so far."""

    index: int
    name: str
    arguments: str


@dataclass
class ToolCallDone:
    """A tool call finished streaming, before the whole response ends."""

    call: ToolCall


StreamEvent = ToolCallDelta | ToolCallDone
StreamCallback = Callable[[StreamEvent], Awaitable[None]]


class LLMProvider(Protocol):
    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        on_event: StreamCallback | None = None,
    ) -> LLMResponse: ...
