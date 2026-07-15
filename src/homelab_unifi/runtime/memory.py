from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite
from pydantic import BaseModel, Field

from homelab_unifi.runtime.events import EventBus, get_event_bus
from homelab_unifi.runtime.settings import Settings, get_settings


class MemoryRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    namespace: str = "default"
    key: str
    value: dict[str, Any] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class HybridMemory:
    """SQLite-only memory (local) — no remote pgvector required."""

    def __init__(
        self,
        settings: Settings | None = None,
        events: EventBus | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.events = events or get_event_bus()
        path = self.settings.sqlite_path or (self.settings.data_dir / "memory.db")
        self.path = Path(path)
        self._ready = False

    async def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS memory (
                    id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(namespace, key)
                )
                """
            )
            await db.commit()
        self._ready = True

    async def set(self, key: str, value: dict[str, Any] | Any, namespace: str = "default") -> None:
        if not self._ready:
            await self.init()
        if not isinstance(value, dict):
            value = {"value": value}
        rec = MemoryRecord(namespace=namespace, key=key, value=value)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT INTO memory (id, namespace, key, value, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(namespace, key) DO UPDATE SET
                    id=excluded.id, value=excluded.value, updated_at=excluded.updated_at
                """,
                (rec.id, rec.namespace, rec.key, json.dumps(rec.value), rec.updated_at.isoformat()),
            )
            await db.commit()

    async def get(self, key: str, namespace: str = "default") -> MemoryRecord | None:
        if not self._ready:
            await self.init()
        async with aiosqlite.connect(self.path) as db:
            cur = await db.execute(
                "SELECT id, namespace, key, value, updated_at FROM memory WHERE namespace=? AND key=?",
                (namespace, key),
            )
            row = await cur.fetchone()
        if not row:
            return None
        return MemoryRecord(
            id=row[0],
            namespace=row[1],
            key=row[2],
            value=json.loads(row[3]),
            updated_at=datetime.fromisoformat(row[4]),
        )


_memory: HybridMemory | None = None


async def get_memory() -> HybridMemory:
    global _memory
    if _memory is None:
        _memory = HybridMemory()
        await _memory.init()
    return _memory
