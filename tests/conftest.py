"""Test fixtures — never touch OS Keychain/Passwords."""

from __future__ import annotations

import os

import pytest

from homelab_unifi.runtime.secrets import FakeSecretStore, set_secret_store
from homelab_unifi.runtime.settings import reset_settings


@pytest.fixture(autouse=True)
def _mock_secrets(monkeypatch):
    monkeypatch.setenv("HOMELAB_SECRETS_BACKEND", "memory")
    store = FakeSecretStore()
    set_secret_store(store)
    reset_settings()

    # Guard: fail if tests try to shell out to keychain helpers
    real_run = __import__("subprocess").run

    def guarded_run(args, *a, **kw):  # noqa: ANN001
        cmd0 = args[0] if args else ""
        if cmd0 in {"security", "pass"} or (isinstance(cmd0, str) and "passwords" in cmd0):
            raise AssertionError(f"Unit tests must not call real secret backends: {args}")
        return real_run(args, *a, **kw)

    monkeypatch.setattr("subprocess.run", guarded_run)
    yield store
    reset_settings()


@pytest.fixture
def settings(tmp_path):
    from homelab_unifi.runtime.settings import Settings

    return Settings(
        dry_run=True,
        data_dir=tmp_path,
        sqlite_path=tmp_path / "memory.db",
        unifi_url=None,
        secrets_backend="memory",
        load_secrets=False,
    )
