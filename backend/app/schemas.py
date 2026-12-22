from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CreateProjectIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)

    @field_validator("prompt")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("prompt must not be blank")
        return v


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("content must not be blank")
        return v


class RunOut(ORM):
    id: str
    project_id: str
    kind: str
    status: str
    error: str | None
    tokens_in: int
    tokens_out: int
    created_at: datetime
    finished_at: datetime | None


class ProjectSummary(ORM):
    id: str
    title: str
    published_slug: str | None
    published_version_id: str | None
    current_version_id: str | None
    created_at: datetime
    updated_at: datetime


class MessageOut(ORM):
    id: int
    run_id: str | None
    role: str
    content: str
    created_at: datetime


class VersionSummary(ORM):
    id: str
    run_id: str | None
    number: int
    summary: str
    created_at: datetime


class VersionOut(VersionSummary):
    files: dict[str, str]


class ProjectDetail(BaseModel):
    project: ProjectSummary
    messages: list[MessageOut]
    versions: list[VersionSummary]
    current_version: VersionOut | None
    runs: list[RunOut]
    active_run: RunOut | None


class ProjectCreated(BaseModel):
    project: ProjectSummary
    run: RunOut


class MessageCreated(BaseModel):
    message: MessageOut
    run: RunOut


class RuntimeErrorItem(BaseModel):
    message: str = Field(max_length=2000)
    file: str | None = Field(default=None, max_length=300)
    line: int | None = None
    column: int | None = None


class RuntimeErrorsIn(BaseModel):
    errors: list[RuntimeErrorItem] = Field(min_length=1, max_length=10)

    @field_validator("errors", mode="before")
    @classmethod
    def _accept_plain_strings(cls, v: Any) -> Any:
        if isinstance(v, list):
            return [{"message": e} if isinstance(e, str) else e for e in v]
        return v


class FixOut(BaseModel):
    triggered: bool
    reason: str | None = None  # why no fix run was started
    run: RunOut | None = None


class PublishOut(BaseModel):
    slug: str
    version_id: str
    version_number: int


class PublicApp(BaseModel):
    slug: str
    title: str
    version_number: int
    summary: str
    files: dict[str, str]
    published_at: datetime
