"""Vendored runtime for the UniFi agent (no shared package)."""

from homelab_unifi.runtime.events import EventBus, get_event_bus
from homelab_unifi.runtime.protocol import AgentResult, Health, MonitorJob, MonitorResult
from homelab_unifi.runtime.settings import Settings, get_settings

__all__ = [
    "AgentResult",
    "EventBus",
    "Health",
    "MonitorJob",
    "MonitorResult",
    "Settings",
    "get_event_bus",
    "get_settings",
]
