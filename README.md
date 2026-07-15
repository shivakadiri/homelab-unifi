# UniFi Homelab Agent

HTTP agent service for UniFi (OpenAI Agents SDK). Speaks the **RemoteAgentClient** API.
The UI never calls this directly — it goes through the orchestrator (`POST /agents/unifi/chat`).

## Run

```bash
uv sync --extra dev
# Live UniFi (Keychain secret + disable dry-run):
DRY_RUN=false uv run homelab-agent-unifi
# listens on http://127.0.0.1:8081
```

Defaults:
- `SECRETS_BACKEND=passwords` — loads `unifi_api_key` from Keychain (service `homelab`, account `unifi_api_key`)
- `DRY_RUN=true` — no live UniFi calls until you set `DRY_RUN=false`

Also exposes RPC `live_client_inventory` (connected clients + IPs) for Proxmox auto-discovery.

Endpoints: `POST /run`, `POST /monitor`, `GET /health`, `GET /meta`, `POST /rpc`

Unit tests use in-memory `FakeSecretStore` only (`SECRETS_BACKEND=memory`).
