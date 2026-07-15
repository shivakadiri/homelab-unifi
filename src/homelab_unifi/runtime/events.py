from __future__ import annotations

import asyncio
import json
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable, Awaitable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class Event(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    type: str
    source: str
    target: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    duration_ms: float | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def to_graph_edge(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "source": self.source,
            "target": self.target or "unknown",
            "payload": self.payload,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "timestamp": self.timestamp.isoformat(),
        }


Subscriber = Callable[[Event], Awaitable[None]]


class EventBus:
    """In-process event bus with ring buffer and optional JSONL persistence."""

    def __init__(self, max_events: int = 2000, persist_path: Path | None = None) -> None:
        self._events: deque[Event] = deque(maxlen=max_events)
        self._subscribers: list[Subscriber] = []
        self._queues: list[asyncio.Queue[Event]] = []
        self._lock = asyncio.Lock()
        self._persist_path = persist_path
        if persist_path:
            persist_path.parent.mkdir(parents=True, exist_ok=True)

    def subscribe(self, callback: Subscriber) -> None:
        self._subscribers.append(callback)

    def add_queue(self) -> asyncio.Queue[Event]:
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize=500)
        self._queues.append(q)
        return q

    def remove_queue(self, q: asyncio.Queue[Event]) -> None:
        if q in self._queues:
            self._queues.remove(q)

    async def emit(self, event: Event) -> Event:
        async with self._lock:
            self._events.append(event)
            if self._persist_path:
                with self._persist_path.open("a") as f:
                    f.write(event.model_dump_json() + "\n")

        for callback in list(self._subscribers):
            try:
                await callback(event)
            except Exception:
                pass

        for q in list(self._queues):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    q.put_nowait(event)
                except asyncio.QueueFull:
                    pass
        return event

    async def emit_type(
        self,
        type: str,
        source: str,
        *,
        target: str | None = None,
        payload: dict[str, Any] | None = None,
        error: str | None = None,
        duration_ms: float | None = None,
    ) -> Event:
        return await self.emit(
            Event(
                type=type,
                source=source,
                target=target,
                payload=payload or {},
                error=error,
                duration_ms=duration_ms,
            )
        )

    def recent(self, limit: int = 100, event_type: str | None = None) -> list[Event]:
        items = list(self._events)
        if event_type:
            items = [e for e in items if e.type == event_type or e.type.startswith(event_type)]
        return items[-limit:]

    async def stream(self) -> AsyncIterator[Event]:
        q = self.add_queue()
        try:
            while True:
                event = await q.get()
                yield event
        finally:
            self.remove_queue(q)

    def dump_json(self, limit: int = 200) -> str:
        return json.dumps([e.to_graph_edge() for e in self.recent(limit)], indent=2)


_bus: EventBus | None = None


def get_event_bus(persist_path: Path | None = None) -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus(persist_path=persist_path)
    return _bus
