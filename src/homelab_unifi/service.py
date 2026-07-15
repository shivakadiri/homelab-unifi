from __future__ import annotations

import os

from homelab_unifi.agent import UniFiAgent
from homelab_unifi.runtime.http_service import run_agent_service
from homelab_unifi.runtime.observability import setup_observability
from homelab_unifi.runtime.settings import get_settings


def main() -> None:
    settings = get_settings()
    setup_observability("homelab-unifi")
    port = int(os.environ.get("AGENT_SERVICE_PORT", settings.agent_service_port or 8081))
    run_agent_service(
        UniFiAgent(),
        host=settings.agent_service_host,
        port=port,
    )


if __name__ == "__main__":
    main()
