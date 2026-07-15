from __future__ import annotations

from typing import Any

from homelab_unifi.client import UniFiClient
from homelab_unifi.skills import AGENT_INSTRUCTIONS


def build_openai_agent_tools(client: UniFiClient) -> list[Any]:
    """Register OpenAI Agents SDK function tools bound to a UniFiClient."""
    from agents import function_tool

    @function_tool
    async def list_unifi_devices() -> str:
        devices = await client.list_devices()
        return str({"count": len(devices), "sample": devices[:5]})

    @function_tool
    async def list_unifi_clients() -> str:
        clients = await client.list_clients()
        return str({"count": len(clients), "sample": clients[:5]})

    @function_tool
    async def list_live_clients() -> str:
        """List connected UniFi clients with IP addresses and hostnames."""
        return str(await client.live_client_inventory())

    @function_tool
    async def unifi_health() -> str:
        return str(await client.health_summary())

    @function_tool
    async def list_live_networks() -> str:
        """List networks/VLANs currently configured on the live UniFi controller."""
        return str(await client.live_vlan_inventory())

    @function_tool
    async def ensure_vlans() -> str:
        """Create missing VLANs from UNIFI_VLANS env desired state. Prefer HITL for a single custom VLAN."""
        return str(await client.ensure_vlans())

    return [
        list_unifi_devices,
        list_unifi_clients,
        list_live_clients,
        unifi_health,
        list_live_networks,
        ensure_vlans,
    ]


def build_openai_agent(client: UniFiClient):
    """Build the OpenAI Agents SDK Agent with UniFi tools."""
    from agents import Agent

    return Agent(
        name="UniFi Homelab Agent",
        instructions=AGENT_INSTRUCTIONS,
        tools=build_openai_agent_tools(client),
    )
