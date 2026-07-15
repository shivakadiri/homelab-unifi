from __future__ import annotations

try:
    from prometheus_client import Counter

    AGENT_RUNS = Counter("homelab_agent_runs", "Agent runs", ["agent", "framework"])
    TOOL_ERRORS = Counter("homelab_tool_errors", "Tool errors", ["agent", "tool"])
except Exception:  # pragma: no cover

    class _Nop:
        def labels(self, **kwargs):  # noqa: ANN003
            return self

        def inc(self, *args, **kwargs):  # noqa: ANN003
            return None

    AGENT_RUNS = _Nop()  # type: ignore[assignment]
    TOOL_ERRORS = _Nop()  # type: ignore[assignment]


def setup_observability(service_name: str = "homelab-unifi") -> None:
    return None
