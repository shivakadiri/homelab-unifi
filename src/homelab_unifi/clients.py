from __future__ import annotations

from typing import Any


def summarize_client(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a UniFi ``stat/sta`` client into a readable row with IP."""
    ip = raw.get("ip") or raw.get("last_ip") or raw.get("fixed_ap_ip")
    name = (
        raw.get("hostname")
        or raw.get("name")
        or raw.get("oui")
        or raw.get("mac")
        or "unknown"
    )
    return {
        "name": str(name),
        "hostname": raw.get("hostname"),
        "ip": ip,
        "mac": raw.get("mac"),
        "network": raw.get("network") or raw.get("essid"),
        "vlan_id": raw.get("vlan") or raw.get("network_id"),
        "is_wired": bool(raw.get("is_wired")),
        "is_guest": bool(raw.get("is_guest")),
        "oui": raw.get("oui"),
        "uptime_s": raw.get("uptime"),
        "rx_bytes": raw.get("rx_bytes"),
        "tx_bytes": raw.get("tx_bytes"),
        "ap_mac": raw.get("ap_mac") or raw.get("sw_mac"),
    }


def format_live_clients_message(clients: list[dict[str, Any]]) -> str:
    if not clients:
        return "No connected clients returned from UniFi."
    lines = [f"Live UniFi clients ({len(clients)}):"]
    for c in clients:
        ip = c.get("ip") or "no-ip"
        link = "wired" if c.get("is_wired") else "wifi"
        net = c.get("network") or "n/a"
        lines.append(f"- {c.get('name')} · {ip} · {link} · {net}")
    return "\n".join(lines)
