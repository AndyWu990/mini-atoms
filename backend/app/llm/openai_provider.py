import asyncio
import logging
from typing import Any

import openai
from openai import AsyncOpenAI

from app.llm.base import (
    LLMError,
    LLMResponse,
    StreamCallback,
    ToolCall,
    ToolCallDelta,
    ToolCallDone,
    Usage,
)

logger = logging.getLogger(__name__)


def _log_failure(kind: str, model: str, exc: Exception) -> None:
    """The user only sees a friendly message; this keeps the real cause in the server logs.
    (Never log request headers: they carry the API key.)"""
    status = getattr(exc, "status_code", None)
    detail = str(getattr(exc, "message", None) or exc)[:300]
    logger.warning("llm failed kind=%s model=%s status=%s detail=%s", kind, model, status, detail)


class OpenAICompatProvider:
    """Streams chat completions from any OpenAI-compatible endpoint (OpenRouter by default)."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        fallbacks: list[str] | None = None,
        retry_delays: list[float] | None = None,
        extra_body: dict[str, Any] | None = None,
        parallel_tool_calls: bool | None = None,
    ):
        # `models` (fallback chain) and `parallel_tool_calls` are OpenRouter features; other
        # OpenAI-compatible vendors may reject unknown fields, so only send them there.
        self._is_openrouter = "openrouter.ai" in base_url
        self._extra_body = dict(extra_body or {})
        self._parallel = self._is_openrouter if parallel_tool_calls is None else parallel_tool_calls
        self._fallbacks = fallbacks or []
        self._retry_delays = [3.0, 8.0, 15.0] if retry_delays is None else retry_delays
        self._configured = bool(api_key)
        # Retries are done here (with longer waits than the SDK's sub-second backoff), because a
        # rate-limited free-model pool typically stays limited for tens of seconds.
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key or "missing", max_retries=0)

    async def _open_stream(self, kwargs: dict[str, Any], model: str):
        """Start the request, retrying only while nothing has been streamed yet (so a retry can
        never duplicate side effects such as file writes)."""
        attempt = 0
        while True:
            try:
                return await self._client.chat.completions.create(**kwargs)
            except (
                openai.RateLimitError,
                openai.APITimeoutError,
                openai.APIConnectionError,
                openai.InternalServerError,
            ) as e:
                if attempt >= len(self._retry_delays):
                    raise
                delay = self._retry_delays[attempt]
                attempt += 1
                logger.warning(
                    "llm retry %d/%d in %.0fs model=%s cause=%s",
                    attempt,
                    len(self._retry_delays),
                    delay,
                    model,
                    type(e).__name__,
                )
                await asyncio.sleep(delay)

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        max_tokens: int,
        tools: list[dict[str, Any]] | None = None,
        on_event: StreamCallback | None = None,
    ) -> LLMResponse:
        if not self._configured:
            raise LLMError("LLM_API_KEY is not configured on the server")

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            kwargs["tools"] = tools
            if self._parallel:
                # Several tool calls per response (one file per round-trip is slow).
                kwargs["parallel_tool_calls"] = True
        extra_body = dict(self._extra_body)
        if self._fallbacks and self._is_openrouter:
            # OpenRouter accepts at most 3 entries in `models` (primary + 2 backups).
            chain = [model, *[m for m in self._fallbacks if m != model]]
            extra_body["models"] = chain[:3]
        if extra_body:
            kwargs["extra_body"] = extra_body

        content: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        done: set[int] = set()
        usage = Usage()
        finish_reason: str | None = None
        served_by = model

        async def finish_call(index: int) -> None:
            if index in done or index not in calls:
                return
            done.add(index)
            if on_event:
                c = calls[index]
                await on_event(ToolCallDone(ToolCall(c["id"], c["name"], c["arguments"])))

        try:
            stream = await self._open_stream(kwargs, model)
            async for chunk in stream:
                served_by = getattr(chunk, "model", None) or served_by
                if chunk.usage:
                    usage = Usage(
                        chunk.usage.prompt_tokens or 0, chunk.usage.completion_tokens or 0
                    )
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                if delta.content:
                    content.append(delta.content)
                for tc in delta.tool_calls or []:
                    # A new index means all lower indexes are complete.
                    for earlier in sorted(i for i in calls if i < tc.index):
                        await finish_call(earlier)
                    slot = calls.setdefault(
                        tc.index, {"id": tc.id or f"call_{tc.index}", "name": "", "arguments": ""}
                    )
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function:
                        if tc.function.name:
                            slot["name"] = tc.function.name
                        if tc.function.arguments:
                            slot["arguments"] += tc.function.arguments
                    if on_event:
                        await on_event(ToolCallDelta(tc.index, slot["name"], slot["arguments"]))
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
            for index in sorted(calls):
                await finish_call(index)
        except openai.AuthenticationError as e:
            _log_failure("auth", model, e)
            raise LLMError("LLM authentication failed (check LLM_API_KEY)") from e
        except openai.RateLimitError as e:
            _log_failure("rate_limited", model, e)
            raise LLMError("模型服务额度已用完或触发限流，请稍后再试", retryable=True) from e
        except openai.APITimeoutError as e:
            _log_failure("timeout", model, e)
            raise LLMError("模型请求超时，请重试", retryable=True) from e
        except openai.APIConnectionError as e:
            _log_failure("connection", model, e)
            raise LLMError("无法连接模型服务，请稍后再试", retryable=True) from e
        except openai.APIStatusError as e:
            _log_failure("http_error", model, e)
            raise LLMError(
                f"LLM provider error ({e.status_code}): {e.message[:200]}",
                retryable=e.status_code >= 500,
            ) from e

        if usage.input_tokens == 0 and usage.output_tokens == 0:
            # Some gateways omit streaming usage; fall back to a rough estimate (~4 chars/token).
            usage = Usage(
                input_tokens=sum(len(str(m.get("content") or "")) for m in messages) // 4,
                output_tokens=(
                    len("".join(content)) + sum(len(c["arguments"]) for c in calls.values())
                )
                // 4,
            )

        logger.info(
            "llm ok requested=%s served_by=%s tokens_in=%d tokens_out=%d finish=%s tool_calls=%d",
            model,
            served_by,
            usage.input_tokens,
            usage.output_tokens,
            finish_reason,
            len(calls),
        )
        return LLMResponse(
            content="".join(content),
            tool_calls=[
                ToolCall(c["id"], c["name"], c["arguments"]) for _, c in sorted(calls.items())
            ],
            usage=usage,
            finish_reason=finish_reason,
        )
