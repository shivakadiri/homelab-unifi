"""Per-request dry_run override (Plan vs Agent mode from the UI)."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_dry_run_override: ContextVar[bool | None] = ContextVar("homelab_dry_run", default=None)


def get_dry_run_override() -> bool | None:
    return _dry_run_override.get()


@contextmanager
def dry_run_override(value: bool | None) -> Iterator[None]:
    """Temporarily force dry_run for the current async task."""
    if value is None:
        yield
        return
    token = _dry_run_override.set(bool(value))
    try:
        yield
    finally:
        _dry_run_override.reset(token)


def resolve_dry_run(default: bool, context: dict | None = None) -> bool:
    """Prefer explicit context.dry_run, then task override, then settings default."""
    if context and "dry_run" in context:
        return bool(context["dry_run"])
    override = _dry_run_override.get()
    if override is not None:
        return override
    return default
