from __future__ import annotations

import json
import os
from typing import Any

from pydantic import BaseModel, Field


class VlanSpec(BaseModel):
    name: str
    vlan_id: int = Field(alias="id")
    subnet: str
    gateway: str
    dhcp_start: str
    dhcp_stop: str
    purpose: str = "corporate"  # corporate | guest | vlan-only
    domain: str | None = None
    description: str | None = None

    model_config = {"populate_by_name": True}

    def unifi_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "purpose": self.purpose,
            "vlan_enabled": True,
            "vlan": self.vlan_id,
            "ip_subnet": f"{self.gateway}/{self.subnet.split('/')[-1]}",
            "dhcpd_enabled": True,
            "dhcpd_start": self.dhcp_start,
            "dhcpd_stop": self.dhcp_stop,
            "networkgroup": "LAN",
            "enabled": True,
        }
        if self.domain:
            payload["domain_name"] = self.domain
        return payload


def load_vlan_specs(raw: str | None = None) -> list[VlanSpec]:
    """Load desired VLANs from UNIFI_VLANS JSON (env / Settings.unifi_vlans). No hardcoded defaults."""
    text = (raw if raw is not None else os.environ.get("UNIFI_VLANS", "") or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"UNIFI_VLANS must be valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise ValueError("UNIFI_VLANS must be a JSON array of VLAN objects")
    return [VlanSpec.model_validate(item) for item in data]


def summarize_live_network(net: dict[str, Any]) -> dict[str, Any]:
    """Normalize a UniFi networkconf object into a readable summary."""
    vlan = net.get("vlan")
    try:
        vlan_id = int(vlan) if vlan is not None else None
    except (TypeError, ValueError):
        vlan_id = None
    return {
        "id": net.get("_id"),
        "name": net.get("name"),
        "vlan_id": vlan_id,
        "purpose": net.get("purpose"),
        "subnet": net.get("ip_subnet") or net.get("networkgroup"),
        "dhcp_enabled": net.get("dhcpd_enabled"),
        "dhcp_start": net.get("dhcpd_start"),
        "dhcp_stop": net.get("dhcpd_stop"),
        "domain": net.get("domain_name"),
        "enabled": net.get("enabled", True),
        "is_guest": net.get("purpose") == "guest" or bool(net.get("is_guest")),
        "vlan_enabled": bool(net.get("vlan_enabled") or vlan_id is not None),
    }


def format_live_vlans_message(networks: list[dict[str, Any]]) -> str:
    if not networks:
        return "No networks returned from UniFi."
    lines = [f"Live UniFi networks ({len(networks)}):"]
    for net in networks:
        vlan = net.get("vlan_id")
        vlan_s = f"VLAN {vlan}" if vlan is not None else "no VLAN tag"
        subnet = net.get("subnet") or "n/a"
        purpose = net.get("purpose") or "n/a"
        dhcp = ""
        if net.get("dhcp_enabled"):
            dhcp = f", DHCP {net.get('dhcp_start')}–{net.get('dhcp_stop')}"
        lines.append(f"- {net.get('name')} ({vlan_s}), {subnet}, purpose={purpose}{dhcp}")
    return "\n".join(lines)
