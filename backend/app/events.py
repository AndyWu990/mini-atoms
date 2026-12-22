"""Run event log: persisted in `run_events`, replayed + tailed over SSE.

The database is the single source of truth. The in-process `EventBus` is only a wake-up hint so
SSE connections don't have to poll quickly; if the process (or the executor) is later split into
API + worker, the SSE loop still works because it re-reads the table on every wake-up / timeout.
"""

import asyncio
import json
from collections import defaultdict
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import RunEvent

TERMINAL_EVENTS = frozenset({"run.completed", "run.failed"})


class EventBus:
    def __init__(self) -> None:
        self._waiters: dict[str, set[asyncio.Event]] = defaultdict(set)

    def subscribe(self, run_id: str) -> asyncio.Event:
        ev = asyncio.Event()
        self._waiters[run_id].add(ev)
        return ev

    def unsubscribe(self, run_id: str, ev: asyncio.Event) -> None:
        waiters = self._waiters.get(run_id)
        if waiters:
            waiters.discard(ev)
            if not waiters:
                del self._waiters[run_id]

    def notify(self, run_id: str) -> None:
        for ev in self._waiters.get(run_id, ()):
            ev.set()


class EventEmitter:
    """Single writer of one run's events; assigns monotonically increasing `seq` starting at 1."""

    def __init__(
        self, run_id: str, sessionmaker: async_sessionmaker, bus: EventBus, start_seq: int = 0
    ):
        self.run_id = run_id
        self._sm = sessionmaker
        self._bus = bus
        self._seq = start_seq

    @classmethod
    async def create(cls, run_id: str, sessionmaker: async_sessionmaker, bus: EventBus):
        async with sessionmaker() as s:
            last = await s.scalar(select(func.max(RunEvent.seq)).where(RunEvent.run_id == run_id))
        return cls(run_id, sessionmaker, bus, start_seq=last or 0)

    def stage(self, session, type: str, payload: dict[str, Any] | None = None) -> int:
        """Add an event to a caller-owned transaction (commit it, then call `notify`)."""
        self._seq += 1
        session.add(RunEvent(run_id=self.run_id, seq=self._seq, type=type, payload=payload or {}))
        return self._seq

    def notify(self) -> None:
        self._bus.notify(self.run_id)

    async def emit(self, type: str, payload: dict[str, Any] | None = None) -> int:
        self._seq += 1
        async with self._sm() as s:
            s.add(RunEvent(run_id=self.run_id, seq=self._seq, type=type, payload=payload or {}))
            await s.commit()
        self._bus.notify(self.run_id)
        return self._seq


def format_sse(seq: int, type: str, payload: dict[str, Any]) -> str:
    data = json.dumps(payload, ensure_ascii=False)
    return f"id: {seq}\nevent: {type}\ndata: {data}\n\n"
