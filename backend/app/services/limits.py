"""Abuse and cost protection, evaluated from the `runs` table (no extra state to keep in sync).

Three layers, cheapest first:
  1. Global daily run cap  - protects free-tier model quotas (e.g. OpenRouter `:free` = 50 req/day)
  2. Global daily budget   - estimated USD spend from recorded token usage
  3. Per-owner / per-IP hourly cap on user-initiated runs (auto-fix runs are exempt: users did
     not ask for them, but they still count toward the global limits)

Known approximations: tokens are recorded when a run ends, so in-flight runs are not yet in the
budget, and two simultaneous requests can both pass the same check. Both overshoot by at most a
handful of runs, which is acceptable here; a Redis counter would make it exact.
"""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import Run

IP_LIMIT_MULTIPLIER = 3  # several people can legitimately share one IP (office, campus NAT)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _too_many(message: str, retry_after: int) -> HTTPException:
    return HTTPException(429, message, headers={"Retry-After": str(max(int(retry_after), 1))})


def _until_midnight(now: datetime) -> int:
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((tomorrow - now).total_seconds())


def _human(seconds: int) -> str:
    return f"{seconds // 60 + 1} 分钟" if seconds < 3600 else f"{seconds // 3600 + 1} 小时"


async def spent_usd_today(session: AsyncSession, settings: Settings, since: datetime) -> float:
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(Run.tokens_in), 0),
                func.coalesce(func.sum(Run.tokens_out), 0),
            ).where(Run.created_at >= since)
        )
    ).one()
    return (
        row[0] * settings.llm_price_in_per_m + row[1] * settings.llm_price_out_per_m
    ) / 1_000_000


async def _hourly(session: AsyncSession, column, value: str, since: datetime):
    """(count, oldest created_at) of user-initiated runs in the window."""
    return (
        await session.execute(
            select(func.count(), func.min(Run.created_at)).where(
                column == value, Run.kind != "fix", Run.created_at >= since
            )
        )
    ).one()


async def enforce_limits(
    session: AsyncSession,
    *,
    settings: Settings,
    kind: str,
    owner_id: str,
    ip: str,
    is_retry: bool = False,
) -> None:
    now = datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    if settings.daily_run_limit > 0:
        today = await session.scalar(
            select(func.count()).select_from(Run).where(Run.created_at >= day_start)
        )
        if (today or 0) >= settings.daily_run_limit:
            raise _too_many(
                "今天的生成额度已用完（模型调用有每日上限），请明天再来。", _until_midnight(now)
            )

    if settings.daily_budget_usd > 0:
        if await spent_usd_today(session, settings, day_start) >= settings.daily_budget_usd:
            raise _too_many("今天的总预算已用完，请明天再来。", _until_midnight(now))

    # Auto-fixes and retries of a failed run are not something the user "spent" on purpose.
    if kind == "fix" or is_retry or settings.rate_limit_per_hour <= 0:
        return

    window = now - timedelta(hours=1)
    for column, value, limit, who in (
        (Run.owner_id, owner_id, settings.rate_limit_per_hour, "你"),
        (Run.client_ip, ip, settings.rate_limit_per_hour * IP_LIMIT_MULTIPLIER, "当前网络"),
    ):
        if not value:
            continue
        count, oldest = await _hourly(session, column, value, window)
        if count >= limit:
            wait = int((_aware(oldest) + timedelta(hours=1) - now).total_seconds())
            raise _too_many(
                f"{who}在过去一小时内的生成次数已达上限（{limit} 次），请约 {_human(wait)}后再试。",
                wait,
            )
