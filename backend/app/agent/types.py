from dataclasses import dataclass, field
from typing import Any, Protocol

from app.config import Settings
from app.events import EventEmitter
from app.llm.base import LLMProvider, Usage


class AgentError(Exception):
    """A run failed in an expected way; the message is shown to the user."""


@dataclass
class RunContext:
    """Mutable state shared by the steps of one run."""

    run_id: str
    project_id: str
    kind: str  # create | iterate | fix
    request: str  # user prompt / change request / runtime error report
    settings: Settings
    llm: LLMProvider
    emitter: EventEmitter
    sessionmaker: Any
    files: dict[str, str] = field(default_factory=dict)  # working copy, starts at base version
    history: list[dict[str, str]] = field(default_factory=list)  # recent chat, oldest first
    base_fix_attempts: int = 0
    spec: dict[str, Any] | None = None  # Planner output
    issues: list[str] = field(default_factory=list)  # Checker feedback for the Engineer
    summary: str = ""  # Engineer's finish(summary)
    usage: Usage = field(default_factory=Usage)
    version_id: str | None = None
    version_number: int | None = None

    async def emit(self, type: str, **payload: Any) -> None:
        await self.emitter.emit(type, payload)


class Step(Protocol):
    """One unit of an agent pipeline. Pipelines are plain lists of steps (see pipeline.py)."""

    name: str

    async def run(self, ctx: RunContext) -> None: ...
