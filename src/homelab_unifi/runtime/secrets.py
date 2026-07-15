from __future__ import annotations

from typing import Protocol


class SecretStore(Protocol):
    def get(self, key: str, *, service: str = "homelab") -> str | None: ...
    def set(self, key: str, value: str, *, service: str = "homelab") -> None: ...


class FakeSecretStore:
    """In-memory secrets for unit tests — never touches Keychain/Passwords."""

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self._data = dict(initial or {})

    def get(self, key: str, *, service: str = "homelab") -> str | None:
        return self._data.get(key)

    def set(self, key: str, value: str, *, service: str = "homelab") -> None:
        self._data[key] = value

    def delete(self, key: str, *, service: str = "homelab") -> bool:
        return self._data.pop(key, None) is not None


_store: FakeSecretStore | SecretStore | None = None


def get_secret_store(*, reset: bool = False) -> FakeSecretStore | SecretStore:
    """Default to FakeSecretStore; production wiring overrides via set_secret_store."""
    global _store
    if reset or _store is None:
        import os

        if os.environ.get("HOMELAB_SECRETS_BACKEND", "memory") == "memory":
            _store = FakeSecretStore()
        else:
            # Lazy real backends only when explicitly requested
            from homelab_unifi.runtime.secrets_backends import build_production_store

            _store = build_production_store()
    return _store


def set_secret_store(store: FakeSecretStore | SecretStore) -> None:
    global _store
    _store = store
