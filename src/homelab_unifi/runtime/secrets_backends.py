from __future__ import annotations

import os
import platform
import shutil
import subprocess
from abc import ABC, abstractmethod

DEFAULT_SERVICE = "homelab"

SECRET_KEYS = (
    "anthropic_api_key",
    "openai_api_key",
    "unifi_api_key",
    "unifi_username",
    "unifi_password",
)


class SecretBackend(ABC):
    name: str

    @abstractmethod
    def get(self, key: str, *, service: str = DEFAULT_SERVICE) -> str | None: ...

    @abstractmethod
    def set(self, key: str, value: str, *, service: str = DEFAULT_SERVICE) -> None: ...


class KeyringBackend(SecretBackend):
    name = "passwords"

    def get(self, key: str, *, service: str = DEFAULT_SERVICE) -> str | None:
        import keyring

        return keyring.get_password(service, key)

    def set(self, key: str, value: str, *, service: str = DEFAULT_SERVICE) -> None:
        import keyring

        keyring.set_password(service, key, value)


class MacOSSecurityBackend(SecretBackend):
    name = "macos-keychain"

    def get(self, key: str, *, service: str = DEFAULT_SERVICE) -> str | None:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", key, "-w"],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip() or None
        return None

    def set(self, key: str, value: str, *, service: str = DEFAULT_SERVICE) -> None:
        subprocess.run(
            ["security", "add-generic-password", "-s", service, "-a", key, "-w", value, "-U"],
            check=True,
            capture_output=True,
            text=True,
        )


class ProductionSecretStore:
    def __init__(self, backends: list[SecretBackend]) -> None:
        self.backends = backends

    def get(self, key: str, *, service: str = DEFAULT_SERVICE) -> str | None:
        for b in self.backends:
            try:
                val = b.get(key, service=service)
                if val:
                    return val
            except Exception:
                continue
        return None

    def set(self, key: str, value: str, *, service: str = DEFAULT_SERVICE) -> None:
        if not self.backends:
            raise RuntimeError("No secret backends available")
        self.backends[0].set(key, value, service=service)


def build_production_store() -> ProductionSecretStore:
    backends: list[SecretBackend] = []
    try:
        backends.append(KeyringBackend())
    except Exception:
        pass
    if platform.system() == "Darwin" and shutil.which("security"):
        backends.append(MacOSSecurityBackend())
    return ProductionSecretStore(backends)
