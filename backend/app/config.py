import json
from functools import lru_cache
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/mini_atoms"
    static_dir: str | None = None

    # LLM (any OpenAI-compatible endpoint; OpenRouter by default)
    llm_provider: Literal["openai", "demo"] = "openai"
    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: str = ""
    llm_model_planner: str = "google/gemini-2.5-flash"
    llm_model_engineer: str = "anthropic/claude-sonnet-4.5"
    # Comma-separated backup models (max 2 are used). OpenRouter retries them when the primary errors out (e.g. the
    # shared pool behind a free model is rate-limited). Ignored by endpoints without that feature.
    llm_model_fallbacks: str = ""
    # Provider-specific request fields as a JSON object, merged into every request. Examples:
    #   DeepSeek / Zhipu GLM:  {"thinking": {"type": "disabled"}}   (thinking + tools needs extra care)
    #   Alibaba Qwen (DashScope): {"enable_thinking": false}
    llm_extra_body: str = ""
    # Ask for several tool calls per response (the Engineer then writes many files per round-trip
    # instead of one, which is the main lever for speed). None = auto: on for OpenRouter only,
    # because other vendors may reject the field. Set true for vendors that document it (Qwen, DeepSeek).
    llm_parallel_tool_calls: bool | None = None
    # Seconds to wait before each retry when the provider is rate-limited / unavailable.
    llm_retry_delays: str = "3,8,15"
    planner_timeout_seconds: int = 45  # the Planner is optional: never let it eat the run budget
    max_tokens_planner: int = 2000
    max_tokens_engineer: int = 16000

    # Agent / run limits
    run_timeout_seconds: int = 180
    max_concurrent_runs: int = 3
    engineer_max_turns: int = 12
    checker_max_retries: int = 1
    max_auto_fixes_per_version: int = 2

    # Abuse / cost protection
    rate_limit_per_hour: int = 10  # create+iterate runs per anonymous owner; per IP is 3x (NAT)
    daily_budget_usd: float = 5.0  # global; 0 disables. Estimated from token usage and prices below
    daily_run_limit: int = 0  # global cap on runs per UTC day; 0 disables. Use with free models
    llm_price_in_per_m: float = 3.0  # USD per 1M input tokens (set 0 for free models)
    llm_price_out_per_m: float = 15.0
    trusted_proxy_hops: int = 1  # reverse proxies in front of us; 0 = use the socket address

    # Server-side fallback preview (esbuild). None = backend/preview (repo) or /app/preview (image).
    preview_dir: str | None = None
    preview_build_timeout_seconds: int = 30
    preview_concurrency: int = 2

    # Generated project limits (enforced by the Checker)
    max_files: int = 25
    max_file_bytes: int = 40_000
    max_total_bytes: int = 150_000
    allowed_dependencies: str = "lucide-react,recharts,date-fns"

    @field_validator("llm_extra_body")
    @classmethod
    def _extra_body_is_json_object(cls, v: str) -> str:
        if v.strip():
            try:
                parsed = json.loads(v)
            except json.JSONDecodeError as e:
                raise ValueError(f"LLM_EXTRA_BODY must be valid JSON: {e.msg}") from e
            if not isinstance(parsed, dict):
                raise ValueError("LLM_EXTRA_BODY must be a JSON object")
        return v

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, v: str) -> str:
        # Railway / Heroku style URLs have no async driver in the scheme.
        if v.startswith("postgres://"):
            v = "postgresql://" + v.removeprefix("postgres://")
        if v.startswith("postgresql://"):
            v = "postgresql+asyncpg://" + v.removeprefix("postgresql://")
        return _asyncpg_query(v) if v.startswith("postgresql+asyncpg://") else v

    @property
    def llm_extra_body_dict(self) -> dict:
        return json.loads(self.llm_extra_body) if self.llm_extra_body.strip() else {}

    @property
    def llm_retry_delay_list(self) -> list[float]:
        return [float(d) for d in self.llm_retry_delays.split(",") if d.strip()]

    @property
    def llm_fallbacks(self) -> list[str]:
        return [m.strip() for m in self.llm_model_fallbacks.split(",") if m.strip()]

    @property
    def dependency_whitelist(self) -> frozenset[str]:
        extra = {d.strip() for d in self.allowed_dependencies.split(",") if d.strip()}
        return frozenset(extra | {"react", "react-dom"})


def _asyncpg_query(url: str) -> str:
    """Hosted Postgres (Neon, Supabase, ...) hands out libpq-style URLs that asyncpg rejects:
    `sslmode=require` must be `ssl=require`, and `channel_binding` is unsupported."""
    parts = urlsplit(url)
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "channel_binding":
            continue
        query.append(("ssl", value) if key == "sslmode" else (key, value))
    return urlunsplit(parts._replace(query=urlencode(query)))


@lru_cache
def get_settings() -> Settings:
    return Settings()
