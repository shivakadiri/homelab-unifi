from __future__ import annotations

import json

import pytest

from homelab_unifi.runtime.settings import Settings
from homelab_unifi.runtime.events import EventBus
from homelab_unifi.runtime.memory import HybridMemory
from homelab_unifi.agent import UniFiAgent
from homelab_unifi.client import UniFiClient
from homelab_unifi.skills import looks_like_vlan_query
from homelab_unifi.vlans import VlanSpec, load_vlan_specs

SAMPLE_VLANS = [
    {
        "name": "General",
        "id": 10,
        "subnet": "10.10.0.0/24",
        "gateway": "10.10.0.1",
        "dhcp_start": "10.10.0.50",
        "dhcp_stop": "10.10.0.249",
        "purpose": "corporate",
    },
    {
        "name": "Homelab",
        "id": 20,
        "subnet": "10.20.0.0/24",
        "gateway": "10.20.0.1",
        "dhcp_start": "10.20.0.50",
        "dhcp_stop": "10.20.0.249",
        "purpose": "corporate",
    },
    {
        "name": "IoT",
        "id": 30,
        "subnet": "10.30.0.0/24",
        "gateway": "10.30.0.1",
        "dhcp_start": "10.30.0.50",
        "dhcp_stop": "10.30.0.249",
        "purpose": "corporate",
    },
    {
        "name": "Restricted",
        "id": 40,
        "subnet": "10.40.0.0/24",
        "gateway": "10.40.0.1",
        "dhcp_start": "10.40.0.50",
        "dhcp_stop": "10.40.0.249",
        "purpose": "corporate",
    },
    {
        "name": "Guests",
        "id": 50,
        "subnet": "10.50.0.0/24",
        "gateway": "10.50.0.1",
        "dhcp_start": "10.50.0.50",
        "dhcp_stop": "10.50.0.249",
        "purpose": "guest",
    },
]


@pytest.fixture
def sample_specs() -> list[VlanSpec]:
    return [VlanSpec.model_validate(v) for v in SAMPLE_VLANS]


def test_load_vlan_specs_from_env(monkeypatch):
    monkeypatch.setenv("UNIFI_VLANS", json.dumps(SAMPLE_VLANS))
    specs = load_vlan_specs()
    assert {v.name for v in specs} == {"General", "Homelab", "IoT", "Restricted", "Guests"}
    assert {v.vlan_id for v in specs} == {10, 20, 30, 40, 50}
    guests = next(v for v in specs if v.name == "Guests")
    assert guests.purpose == "guest"


def test_load_vlan_specs_from_raw_string():
    specs = load_vlan_specs(json.dumps(SAMPLE_VLANS))
    assert len(specs) == 5


def test_load_vlan_specs_empty_without_env(monkeypatch):
    monkeypatch.delenv("UNIFI_VLANS", raising=False)
    assert load_vlan_specs() == []
    assert load_vlan_specs("") == []


def test_show_existing_vlans_is_query_not_setup():
    msg = "show me existing VLANs and their info in unifi"
    assert looks_like_vlan_query(msg) is True


@pytest.mark.asyncio
async def test_ensure_vlans_dry_run_creates_all(tmp_path, sample_specs):
    settings = Settings(secrets_backend="memory", load_secrets=False, dry_run=True, data_dir=tmp_path, unifi_url=None)
    events = EventBus()
    client = UniFiClient(settings, events)
    first = await client.ensure_vlans(sample_specs)
    assert first["dry_run"] is True
    assert len(first["created"]) == 5
    assert first["skipped"] == []

    second = await client.ensure_vlans(sample_specs)
    assert len(second["created"]) == 0
    assert len(second["skipped"]) == 5

    status = await client.vlan_status(sample_specs)
    assert status["ok"] is True
    assert status["missing"] == []


@pytest.mark.asyncio
async def test_agent_query_uses_live_inventory_not_hitl(tmp_path):
    settings = Settings(secrets_backend="memory", load_secrets=False, 
        dry_run=True,
        data_dir=tmp_path,
        sqlite_path=tmp_path / "memory.db",
        unifi_url=None,
    )
    events = EventBus()
    mem = HybridMemory(settings=settings, events=events)
    await mem.init()
    agent = UniFiAgent(settings=settings, events=events)
    agent._memory = mem
    # Seed remembered setup that used to wrongly trigger reuse HITL
    hitl = await agent._hitl()
    await hitl.save_last_setup(
        "vlans",
        {"vlans": SAMPLE_VLANS},
    )
    result = await agent.run("show me existing VLANs and their info in unifi")
    assert result.needs_input is False
    assert "Reuse" not in result.message
    assert result.data is not None
    assert "networks" in result.data


@pytest.mark.asyncio
async def test_agent_bulk_vlan_setup_from_env(tmp_path):
    settings = Settings(secrets_backend="memory", load_secrets=False, 
        dry_run=True,
        data_dir=tmp_path,
        sqlite_path=tmp_path / "memory.db",
        unifi_url=None,
        unifi_vlans=json.dumps(SAMPLE_VLANS),
    )
    events = EventBus()
    mem = HybridMemory(settings=settings, events=events)
    await mem.init()
    agent = UniFiAgent(settings=settings, events=events)
    agent._memory = mem
    result = await agent.run("create the homelab vlans for general iot restricted and guests")
    assert result.needs_input is False
    assert "Ensured VLANs" in result.message or result.data.get("created") is not None
    assert len(result.data.get("created", [])) == 5
