from __future__ import annotations

import pytest

from homelab_unifi.runtime.settings import Settings
from homelab_unifi.runtime.events import EventBus
from homelab_unifi.runtime.memory import HybridMemory
from homelab_unifi.agent import UniFiAgent
from homelab_unifi.skills import looks_like_vlan_create
from homelab_unifi.vlan_resolve import (
    extract_vlan_name_reference,
    find_exact_vlan,
    find_similar_vlans,
)


async def _agent(tmp_path, networks=None) -> UniFiAgent:
    settings = Settings(
        secrets_backend="memory",
        load_secrets=False,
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
    if networks is not None:

        async def fake_inventory():
            return {"networks": networks, "dry_run": True}

        agent.client.live_vlan_inventory = fake_inventory  # type: ignore[method-assign]
    return agent


def test_extract_vlan_name_from_vm_phrase():
    assert extract_vlan_name_reference("create a vm with vlan downloads") == "downloads"
    assert extract_vlan_name_reference("create vlan Homelab") == "Homelab"


def test_looks_like_vlan_create_ignores_vm_requests():
    assert looks_like_vlan_create("create vlan downloads") is True
    assert looks_like_vlan_create("create a vm with vlan downloads") is False


def test_find_exact_and_similar():
    nets = [
        {"name": "Downloads", "vlan_id": 70, "subnet": "10.70.0.0/24"},
        {"name": "Homelab", "vlan_id": 20, "subnet": "10.20.0.0/24"},
        {"name": "IoT", "vlan_id": 30, "subnet": "10.30.0.0/24"},
    ]
    assert find_exact_vlan(nets, "downloads")["vlan_id"] == 70
    similar = find_similar_vlans(nets, "downld")
    assert any(n["name"] == "Downloads" for n in similar)


@pytest.mark.asyncio
async def test_create_vlan_asks_for_name_only(tmp_path):
    agent = await _agent(tmp_path, networks=[])
    r1 = await agent.run("create a vlan")
    assert r1.needs_input is True
    assert "named" in r1.message.lower() or "name" in r1.message.lower()

    msg = await agent.run("Cameras")
    assert msg.needs_input is False
    assert "Created VLAN" in msg.message
    assert msg.data["vlan"]["name"] == "Cameras"
    assert msg.data["vlan"]["id"] == 60


@pytest.mark.asyncio
async def test_create_vlan_with_inline_name_skips_prompts(tmp_path):
    agent = await _agent(tmp_path, networks=[])
    msg = await agent.run("create vlan Homelab")
    assert msg.needs_input is False
    assert "Created VLAN" in msg.message
    assert msg.data["vlan"]["name"] == "Homelab"
    assert msg.data["vlan"]["id"] == 20


@pytest.mark.asyncio
async def test_existing_vlan_is_reused(tmp_path):
    agent = await _agent(
        tmp_path,
        networks=[
            {
                "name": "Downloads",
                "vlan_id": 70,
                "subnet": "10.70.0.0/24",
                "purpose": "corporate",
            }
        ],
    )
    msg = await agent.run("create vlan downloads")
    assert msg.needs_input is False
    assert msg.data.get("action") == "use_existing_vlan"
    assert "already exists" in msg.message.lower()
    assert msg.data["vlan"]["vlan_id"] == 70


@pytest.mark.asyncio
async def test_similar_vlan_offers_choices(tmp_path):
    agent = await _agent(
        tmp_path,
        networks=[
            {
                "name": "Download-LAN",
                "vlan_id": 71,
                "subnet": "10.71.0.0/24",
                "purpose": "corporate",
            }
        ],
    )
    msg = await agent.run("create vlan downloads")
    assert msg.needs_input is True
    assert "similar" in msg.message.lower()
    chosen = await agent.run("1")
    assert chosen.needs_input is False
    assert chosen.data.get("action") == "use_existing_vlan"
    assert chosen.data["vlan"]["vlan_id"] == 71


@pytest.mark.asyncio
async def test_recreate_offers_reuse_of_last_setup(tmp_path):
    agent = await _agent(tmp_path, networks=[])

    create = await agent.run("create vlan Homelab")
    assert create.needs_input is False
    assert "Created VLAN" in create.message

    deleted = await agent.run("delete all vlans")
    assert "Deleted" in deleted.message

    recreate = await agent.run("recreate my vlans")
    assert recreate.needs_input is True
    assert "reuse" in recreate.message.lower()

    reused = await agent.run("yes")
    assert reused.needs_input is False
    assert reused.data.get("reuse") is True
    assert len(reused.data["ensure"]["created"]) >= 1


@pytest.mark.asyncio
async def test_stale_vlan_id_prompt_recovers_with_name(tmp_path):
    """Old HITL sessions stuck on VLAN ID should accept a name instead."""
    agent = await _agent(tmp_path, networks=[])
    hitl = await agent._hitl()
    from homelab_unifi.runtime.hitl import HitlQuestion

    await hitl.start(
        "create_vlan",
        [
            HitlQuestion(
                id="vlan_id",
                field="vlan_id",
                prompt="VLAN ID?",
            )
        ],
        meta={},
    )
    msg = await agent.run("downloads")
    assert msg.needs_input is False
    assert msg.data.get("action") in {"create_vlan", "use_existing_vlan"}
    if msg.data.get("action") == "create_vlan":
        assert msg.data["vlan"]["name"].lower() == "downloads"
