import logging
from types import SimpleNamespace

import httpx
import openai
import pytest

from app.llm.base import LLMError
from app.llm.openai_provider import OpenAICompatProvider

SECRET = "sk-or-v1-THIS-MUST-NEVER-BE-LOGGED"


def provider_raising(exc: Exception) -> OpenAICompatProvider:
    async def create(**kwargs):
        raise exc

    p = OpenAICompatProvider(base_url="https://example.invalid/v1", api_key=SECRET, retry_delays=[])
    p._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return p


def status_error(cls, status: int, message: str):
    req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
    resp = httpx.Response(status, request=req, json={"error": {"message": message}})
    return cls(message, response=resp, body={"error": {"message": message}})


@pytest.mark.parametrize(
    "exc, kind, status, user_text",
    [
        (
            status_error(openai.RateLimitError, 429, "upstream pool exhausted"),
            "rate_limited",
            429,
            "限流",
        ),
        (status_error(openai.AuthenticationError, 401, "bad key"), "auth", 401, "authentication"),
        (status_error(openai.InternalServerError, 500, "boom"), "http_error", 500, "500"),
        (
            openai.APIConnectionError(request=httpx.Request("POST", "https://example.invalid")),
            "connection",
            None,
            "无法连接",
        ),
    ],
)
async def test_failures_are_logged_with_the_real_cause_but_not_the_key(
    caplog, exc, kind, status, user_text
):
    caplog.set_level(logging.INFO)
    with pytest.raises(LLMError) as raised:
        await provider_raising(exc).chat(
            model="some/model:free", messages=[{"role": "user", "content": "hi"}], max_tokens=10
        )
    assert user_text in str(raised.value)

    text = caplog.text
    assert f"kind={kind}" in text and "model=some/model:free" in text and f"status={status}" in text
    assert SECRET not in text and SECRET not in str(raised.value)


async def test_success_log_shows_which_model_actually_served_the_call(caplog):
    caplog.set_level(logging.INFO)

    def chunk(content=None, finish=None, usage=None, model="fallback/model:free"):
        delta = SimpleNamespace(content=content, tool_calls=None)
        choice = SimpleNamespace(delta=delta, finish_reason=finish)
        return SimpleNamespace(
            model=model, usage=usage, choices=[choice] if (content or finish) else []
        )

    async def stream():
        yield chunk(content='{"ok": true}')
        yield chunk(finish="stop")
        yield chunk(usage=SimpleNamespace(prompt_tokens=12, completion_tokens=5))

    async def create(**kwargs):
        # fallbacks are forwarded to OpenRouter as `models`
        assert kwargs["extra_body"] == {"models": ["primary/model:free", "fallback/model:free"]}
        return stream()

    p = OpenAICompatProvider(
        base_url="https://openrouter.ai/api/v1",
        api_key=SECRET,
        fallbacks=["fallback/model:free"],
        retry_delays=[],
    )
    p._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    resp = await p.chat(
        model="primary/model:free", messages=[{"role": "user", "content": "x"}], max_tokens=5
    )

    assert resp.content == '{"ok": true}' and resp.usage.input_tokens == 12
    assert "requested=primary/model:free served_by=fallback/model:free" in caplog.text
    assert SECRET not in caplog.text
