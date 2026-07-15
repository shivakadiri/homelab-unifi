from __future__ import annotations

import re


FRAMEWORK = "openai-agents"

AGENT_INSTRUCTIONS = (
    "You manage a UniFi network. Use tools to inspect devices, clients (with IPs), and live networks. "
    "When asked what VLANs/networks exist, call list_live_networks — never invent from config. "
    "When asked about clients, IPs, or who is online, call list_live_clients. "
    "When a VLAN is referenced by name, resolve it against live UniFi networks first. "
    "If it exists, use it. If similar names exist, ask the human to choose. "
    "Only create a new VLAN when asked, using name-based defaults (no technical questionnaire). "
    "Be concise and actionable."
)

FALLBACK_SYSTEM_PROMPT = (
    "You are the UniFi homelab agent. Answer from live UniFi data only; "
    "do not invent networks from desired-state config."
)


def looks_like_client_query(message: str) -> bool:
    """Read-only questions about connected clients / IPs."""
    lower = message.lower()
    if not any(
        k in lower
        for k in ("client", "clients", "device", "devices", "who is online", "connected")
    ):
        # bare "list ips" / "show ip addresses"
        if not (("ip" in lower or "ips" in lower) and any(
            q in lower for q in ("list", "show", "get", "what", "which")
        )):
            return False
    if re.search(r"\b(create|add|delete|remove|ensure|configure)\b", lower):
        return False
    query_words = (
        "show",
        "list",
        "get",
        "what",
        "which",
        "existing",
        "current",
        "info",
        "status",
        "summarize",
        "summary",
        "describe",
        "how many",
        "display",
        "fetch",
        "who",
    )
    return any(q in lower for q in query_words)


def looks_like_vlan_query(message: str) -> bool:
    """Read-only questions about current UniFi VLANs/networks."""
    lower = message.lower()
    if not any(k in lower for k in ("vlan", "network", "ssid", "subnet")):
        return False
    query_words = (
        "show",
        "list",
        "get",
        "what",
        "which",
        "existing",
        "current",
        "info",
        "status",
        "summarize",
        "summary",
        "describe",
        "how many",
        "display",
        "fetch",
    )
    if re.search(r"\b(create|add|make|setup|configure|recreate|delete|remove|ensure)\b", lower):
        if not any(
            q in lower
            for q in ("show", "list", "existing", "current", "what", "which", "info", "status")
        ):
            return False
    return any(q in lower for q in query_words)


def looks_like_vlan_create(message: str) -> bool:
    lower = message.lower()
    if looks_like_vlan_query(message):
        return False
    # "create a vm with vlan X" is not a UniFi VLAN-create request.
    if re.search(r"\b(create|add|make)\b.*\b(vm|vms|qemu|lxc|container)s?\b", lower):
        return False
    return bool(
        re.search(r"\b(create|add|make|setup|configure)\b.*\bvlan\b", lower)
        or re.search(r"\bvlan\b.*\b(create|add|make|setup)\b", lower)
        or "create a vlan" in lower
        or "new vlan" in lower
    )


def looks_like_vlan_recreate(message: str) -> bool:
    lower = message.lower()
    if looks_like_vlan_query(message):
        return False
    return bool(
        re.search(r"\b(recreate|restore|rebuild)\b.*\bvlan", lower)
        or re.search(r"\bvlan.*\b(recreate|restore|rebuild)\b", lower)
        or "create them again" in lower
        or "set up the vlans again" in lower
        or "recreate my vlans" in lower
        or "recreate vlans" in lower
    )


def looks_like_bulk_vlan_setup(message: str) -> bool:
    lower = message.lower()
    if looks_like_vlan_query(message):
        return False
    names = ("general", "homelab", "iot", "restricted", "guest")
    has_create = bool(re.search(r"\b(create|add|setup|configure|ensure)\b", lower))
    return has_create and ("vlan" in lower or "network" in lower) and sum(
        1 for n in names if n in lower
    ) >= 2


def wants_vlan_setup(message: str) -> bool:
    """True only for ensure/create intents — not for show/list queries."""
    if looks_like_vlan_query(message):
        return False
    return (
        looks_like_vlan_create(message)
        or looks_like_bulk_vlan_setup(message)
        or looks_like_vlan_recreate(message)
    )


def wants_delete_vlans(message: str) -> bool:
    lower = message.lower()
    if looks_like_vlan_query(message):
        return False
    return ("delete" in lower or "remove" in lower) and "vlan" in lower
