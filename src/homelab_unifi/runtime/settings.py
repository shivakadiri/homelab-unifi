from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from homelab_unifi.runtime.network import default_unifi_url
from homelab_unifi.runtime.secrets import get_secret_store


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    dry_run: bool = True
    data_dir: Path = Path("./data")
    sqlite_path: Path | None = None

    secrets_backend: str = "passwords"  # passwords | macos-keychain | memory
    secrets_service: str = "homelab"

    llm_providers: list[str] = Field(default_factory=lambda: ["ollama", "anthropic"])
    ollama_api_base: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-4-5"
    litellm_proxy_port: int = 4000

    unifi_url: str | None = None
    unifi_api_key: str | None = None
    unifi_site: str = "default"
    unifi_url_scheme: str = "https"
    unifi_vlans: str | None = None

    agent_service_host: str = "0.0.0.0"
    agent_service_port: int = 8081

    load_secrets: bool = True

    @model_validator(mode="after")
    def _apply_runtime(self) -> Settings:
        import os

        os.environ.setdefault("HOMELAB_SECRETS_BACKEND", self.secrets_backend)

        if self.load_secrets and self.secrets_backend != "memory":
            store = get_secret_store()
            for key in ("anthropic_api_key", "unifi_api_key"):
                val = store.get(key, service=self.secrets_service)
                if val:
                    object.__setattr__(self, key, val)

        if self.sqlite_path is None:
            object.__setattr__(self, "sqlite_path", self.data_dir / "memory.db")

        detected = default_unifi_url(scheme=self.unifi_url_scheme)
        if detected and self.unifi_url is None:
            object.__setattr__(self, "unifi_url", detected)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings() -> None:
    get_settings.cache_clear()
