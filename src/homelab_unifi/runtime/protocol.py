from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field


class AgentResult(BaseModel):
    agent: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    framework: str | None = None
    needs_input: bool = False
    session_id: str | None = None
    questions: list[dict[str, Any]] = Field(default_factory=list)


class MonitorJob(BaseModel):
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class MonitorResult(BaseModel):
    agent: str
    job: str
    ok: bool
    findings: list[dict[str, Any]] = Field(default_factory=list)
    summary: str = ""


class Health(BaseModel):
    agent: str
    healthy: bool
    details: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class AgentAdapter(Protocol):
    name: str
    framework: str

    async def run(self, message: str, context: dict[str, Any] | None = None) -> AgentResult: ...

    async def monitor(self, job: MonitorJob) -> MonitorResult: ...

    async def health(self) -> Health: ...
