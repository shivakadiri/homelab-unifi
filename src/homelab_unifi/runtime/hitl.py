from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from homelab_unifi.runtime.events import EventBus, get_event_bus
from homelab_unifi.runtime.memory import HybridMemory


class HitlQuestion(BaseModel):
    id: str
    field: str
    prompt: str
    required: bool = True
    choices: list[str] | None = None
    default: Any | None = None
    help: str | None = None


class HitlSession(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    agent: str
    kind: str
    status: str = "awaiting_input"  # awaiting_input | complete | cancelled
    questions: list[HitlQuestion] = Field(default_factory=list)
    answers: dict[str, Any] = Field(default_factory=dict)
    current_index: int = 0
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def current_question(self) -> HitlQuestion | None:
        if self.current_index >= len(self.questions):
            return None
        return self.questions[self.current_index]

    def pending_questions(self) -> list[HitlQuestion]:
        return self.questions[self.current_index :]

    def is_complete(self) -> bool:
        return self.current_index >= len(self.questions) and self.status != "cancelled"


YES_RE = re.compile(r"^\s*(y|yes|yeah|yep|sure|ok|okay|reuse|use it|do it)\s*$", re.I)
NO_RE = re.compile(r"^\s*(n|no|nope|nah|fresh|new|start over)\s*$", re.I)


def parse_yes_no(text: str) -> bool | None:
    if YES_RE.match(text):
        return True
    if NO_RE.match(text):
        return False
    return None


class HitlManager:
    """Persist pending HITL sessions and durable 'last setup' snapshots in HybridMemory."""

    def __init__(
        self,
        memory: HybridMemory,
        agent: str,
        events: EventBus | None = None,
    ) -> None:
        self.memory = memory
        self.agent = agent
        self.events = events or get_event_bus()
        self.namespace = f"hitl:{agent}"

    async def get_pending(self) -> HitlSession | None:
        rec = await self.memory.get("pending_session", namespace=self.namespace)
        if not rec:
            return None
        if rec.value.get("status") in {"cleared", "complete", "cancelled"}:
            return None
        if "agent" not in rec.value or "kind" not in rec.value:
            return None
        session = HitlSession.model_validate(rec.value)
        if session.status != "awaiting_input":
            return None
        return session

    async def save_pending(self, session: HitlSession) -> None:
        session.updated_at = datetime.now(UTC)
        await self.memory.set(
            "pending_session",
            session.model_dump(mode="json"),
            namespace=self.namespace,
        )
        await self.events.emit_type(
            "agent.message",
            source=self.agent,
            target="user",
            payload={
                "hitl": True,
                "session_id": session.id,
                "kind": session.kind,
                "awaiting": session.current_question().field if session.current_question() else None,
            },
        )

    async def clear_pending(self) -> None:
        await self.memory.set(
            "pending_session",
            {"status": "cleared", "agent": self.agent, "kind": "none"},
            namespace=self.namespace,
        )

    async def save_last_setup(self, kind: str, setup: dict[str, Any]) -> None:
        payload = {
            "kind": kind,
            "setup": setup,
            "saved_at": datetime.now(UTC).isoformat(),
        }
        await self.memory.set("last_setup", payload, namespace=self.namespace)
        # also keep typed alias for VLANs
        if kind == "vlans":
            await self.memory.set("last_vlan_setup", payload, namespace=self.agent)

    async def get_last_setup(self, kind: str | None = None) -> dict[str, Any] | None:
        rec = await self.memory.get("last_setup", namespace=self.namespace)
        if not rec:
            # fallback legacy key
            legacy = await self.memory.get("last_vlan_setup", namespace=self.agent)
            if not legacy:
                return None
            return legacy.value
        if kind and rec.value.get("kind") != kind:
            return None
        return rec.value

    async def start(
        self,
        kind: str,
        questions: list[HitlQuestion],
        *,
        meta: dict[str, Any] | None = None,
        prefill: dict[str, Any] | None = None,
    ) -> HitlSession:
        answers = dict(prefill or {})
        # skip already answered
        remaining = [q for q in questions if q.field not in answers]
        session = HitlSession(
            agent=self.agent,
            kind=kind,
            questions=remaining,
            answers=answers,
            meta=meta or {},
        )
        if not remaining:
            session.status = "complete"
            await self.clear_pending()
            return session
        await self.save_pending(session)
        return session

    async def answer(self, text: str) -> HitlSession:
        session = await self.get_pending()
        if not session:
            raise RuntimeError("No pending HITL session")

        # allow cancel
        if text.strip().lower() in {"cancel", "abort", "stop"}:
            session.status = "cancelled"
            await self.clear_pending()
            return session

        q = session.current_question()
        if not q:
            session.status = "complete"
            await self.clear_pending()
            return session

        # support "field: value" for out-of-order fills
        kv = re.match(r"^\s*([a-zA-Z0-9_]+)\s*[:=]\s*(.+)\s*$", text)
        if kv and any(qq.field == kv.group(1) for qq in session.questions):
            field = kv.group(1)
            value = kv.group(2).strip()
            session.answers[field] = value
            # rebuild index to next unanswered
            session.current_index = 0
            while session.current_index < len(session.questions):
                f = session.questions[session.current_index].field
                if f not in session.answers:
                    break
                session.current_index += 1
        else:
            value = text.strip()
            if not value and q.default is not None:
                value = q.default
            if not value and q.required:
                # leave index, re-ask
                await self.save_pending(session)
                return session
            if q.choices:
                lowered = str(value).lower()
                matched = next((c for c in q.choices if c.lower() == lowered), None)
                if matched is None and parse_yes_no(str(value)) is not None and set(q.choices) >= {
                    "yes",
                    "no",
                }:
                    matched = "yes" if parse_yes_no(str(value)) else "no"
                if matched is None:
                    await self.save_pending(session)
                    return session
                value = matched
            session.answers[q.field] = value
            session.current_index += 1

        if session.current_index >= len(session.questions):
            session.status = "complete"
            await self.clear_pending()
        else:
            await self.save_pending(session)
        return session

    def format_prompt(self, session: HitlSession) -> str:
        q = session.current_question()
        if not q:
            return "All set — no further input needed."
        remaining = len(session.pending_questions())
        lines = [
            f"I need a few details before I continue ({remaining} left).",
            "",
            q.prompt,
        ]
        if q.choices:
            lines.append(f"Choices: {', '.join(q.choices)}")
        if q.default is not None:
            lines.append(f"Default: {q.default} (press Enter / reply with default to accept)")
        if q.help:
            lines.append(f"Hint: {q.help}")
        lines.append("")
        lines.append("Reply with the value, or `cancel` to abort. You can also send `field: value`.")
        return "\n".join(lines)
