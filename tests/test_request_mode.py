from __future__ import annotations

from homelab_unifi.runtime.request_mode import dry_run_override, resolve_dry_run


def test_resolve_dry_run_prefers_context():
    assert resolve_dry_run(True, {"dry_run": False}) is False
    assert resolve_dry_run(False, {"dry_run": True}) is True
    assert resolve_dry_run(True, {}) is True


def test_dry_run_override_contextvar():
    assert resolve_dry_run(False) is False
    with dry_run_override(True):
        assert resolve_dry_run(False) is True
    assert resolve_dry_run(False) is False
