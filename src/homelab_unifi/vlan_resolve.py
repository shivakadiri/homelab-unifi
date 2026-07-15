"""Resolve VLAN names against live UniFi networks before creating."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def extract_vlan_name_reference(message: str) -> str | None:
    """Extract a VLAN name from phrases like 'vlan downloads' or 'create vlan Homelab'."""
    patterns = [
        r"\bvlan\s+(?:named\s+|called\s+|name\s*[:=]\s*)([A-Za-z][A-Za-z0-9_-]*)",
        r"\bwith\s+vlan\s+([A-Za-z][A-Za-z0-9_-]*)",
        r"\bon\s+vlan\s+([A-Za-z][A-Za-z0-9_-]*)",
        r"\b(?:create|add|make|setup|configure)\s+(?:a\s+)?vlan\s+(?:named\s+|called\s+)?([A-Za-z][A-Za-z0-9_-]*)",
        r"\b(?:create|add|make)\s+(?:a\s+)?([A-Za-z][A-Za-z0-9_-]*)\s+vlan\b",
    ]
    for pat in patterns:
        m = re.search(pat, message, re.I)
        if not m:
            continue
        name = m.group(1).strip()
        if name.lower() in {"a", "the", "new", "my", "id", "for", "with", "vm", "lxc"}:
            continue
        return name
    return None


def find_exact_vlan(networks: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    needle = _slug(name)
    if not needle:
        return None
    for net in networks:
        if _slug(str(net.get("name") or "")) == needle:
            return net
    return None


def find_similar_vlans(
    networks: list[dict[str, Any]],
    name: str,
    *,
    limit: int = 5,
    threshold: float = 0.45,
) -> list[dict[str, Any]]:
    needle = _slug(name)
    if not needle:
        return []
    scored: list[tuple[float, dict[str, Any]]] = []
    for net in networks:
        candidate = str(net.get("name") or "")
        slug = _slug(candidate)
        if not slug:
            continue
        ratio = SequenceMatcher(None, needle, slug).ratio()
        if needle in slug or slug in needle:
            ratio = max(ratio, 0.8)
        if ratio >= threshold:
            scored.append((ratio, net))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [net for _, net in scored[:limit]]


def format_vlan_choice_prompt(name: str, similar: list[dict[str, Any]]) -> str:
    lines = [
        f"No exact VLAN named '{name}' on UniFi.",
        "Similar networks:",
    ]
    for i, net in enumerate(similar, start=1):
        vlan = net.get("vlan_id")
        vlan_s = f"VLAN {vlan}" if vlan is not None else "no VLAN tag"
        subnet = net.get("subnet") or "n/a"
        lines.append(f"  {i}. {net.get('name')} ({vlan_s}, {subnet})")
    lines.append("")
    lines.append(
        "Reply with a number to use one of these, the exact network name, "
        f"or `create` to make a new '{name}' VLAN."
    )
    return "\n".join(lines)


def live_network_to_summary(net: dict[str, Any]) -> dict[str, Any]:
    """Normalize a live network summary for agent responses."""
    return {
        "name": net.get("name"),
        "id": net.get("vlan_id"),
        "vlan_id": net.get("vlan_id"),
        "subnet": net.get("subnet"),
        "purpose": net.get("purpose"),
        "dhcp_start": net.get("dhcp_start"),
        "dhcp_stop": net.get("dhcp_stop"),
        "domain": net.get("domain"),
        "existing": True,
        "unifi_id": net.get("id"),
    }
