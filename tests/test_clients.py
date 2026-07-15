from __future__ import annotations

from homelab_unifi.clients import format_live_clients_message, summarize_client
from homelab_unifi.skills import looks_like_client_query


def test_summarize_client_extracts_ip():
    row = summarize_client(
        {
            "hostname": "pve1",
            "ip": "10.10.15.20",
            "mac": "aa:bb:cc:dd:ee:ff",
            "is_wired": True,
            "network": "homelab",
        }
    )
    assert row["ip"] == "10.10.15.20"
    assert row["name"] == "pve1"
    assert row["is_wired"] is True


def test_format_live_clients_message():
    text = format_live_clients_message(
        [{"name": "pve1", "ip": "10.0.0.5", "is_wired": True, "network": "lan"}]
    )
    assert "pve1" in text
    assert "10.0.0.5" in text


def test_looks_like_client_query():
    assert looks_like_client_query("list clients")
    assert looks_like_client_query("show connected devices")
    assert looks_like_client_query("list ips")
    assert not looks_like_client_query("create a vlan")
