from __future__ import annotations

from typing import Any

from homelab_unifi.runtime.protocol import AgentResult, Health, MonitorJob, MonitorResult
from homelab_unifi.runtime.settings import Settings, get_settings
from homelab_unifi.runtime.events import EventBus, get_event_bus
from homelab_unifi.runtime.hitl import HitlManager
from homelab_unifi.runtime.llm import LLMRouter, get_llm_router
from homelab_unifi.runtime.memory import HybridMemory, get_memory
from homelab_unifi.runtime.observability import AGENT_RUNS
from homelab_unifi.runtime.request_mode import dry_run_override, resolve_dry_run
from homelab_unifi.client import UniFiClient
from homelab_unifi.hitl_vlan import VlanHitlFlow
from homelab_unifi.skills import (
    FALLBACK_SYSTEM_PROMPT,
    FRAMEWORK,
    looks_like_bulk_vlan_setup,
    looks_like_client_query,
    looks_like_vlan_create,
    looks_like_vlan_query,
    looks_like_vlan_recreate,
    wants_delete_vlans,
    wants_vlan_setup,
)
from homelab_unifi.tools import build_openai_agent
from homelab_unifi.clients import format_live_clients_message
from homelab_unifi.vlans import VlanSpec, format_live_vlans_message, load_vlan_specs


class UniFiAgent:
    """UniFi agent built on the OpenAI Agents SDK (with LiteLLM-backed fallback)."""

    name = "unifi"
    framework = FRAMEWORK

    def __init__(
        self,
        settings: Settings | None = None,
        events: EventBus | None = None,
        llm: LLMRouter | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.events = events or get_event_bus()
        self.llm = llm or get_llm_router()
        self.client = UniFiClient(self.settings, self.events)
        self._memory: HybridMemory | None = None

    async def _mem(self) -> HybridMemory:
        if self._memory is None:
            self._memory = await get_memory()
        return self._memory

    async def _hitl(self) -> HitlManager:
        return HitlManager(await self._mem(), agent=self.name, events=self.events)

    async def _vlan_flow(self) -> VlanHitlFlow:
        return VlanHitlFlow(
            await self._hitl(),
            self.name,
            self.framework,
            list_networks=self.client.live_vlan_inventory,
        )

    async def _persist_vlan_setup(self, specs: list[VlanSpec]) -> None:
        hitl = await self._hitl()
        await hitl.save_last_setup(
            "vlans",
            {"vlans": [s.model_dump(by_alias=True) for s in specs]},
        )

    async def _apply_vlan_specs(self, specs: list[VlanSpec]) -> dict[str, Any]:
        result = await self.client.ensure_vlans(specs)
        hitl = await self._hitl()
        last = await hitl.get_last_setup("vlans")
        existing_specs: list[VlanSpec] = []
        if last and (last.get("setup") or {}).get("vlans"):
            existing_specs = [VlanSpec.model_validate(v) for v in last["setup"]["vlans"]]
        by_id = {s.vlan_id: s for s in existing_specs}
        for s in specs:
            by_id[s.vlan_id] = s
        merged = list(by_id.values())
        await self._persist_vlan_setup(merged)
        result["stored_setup_count"] = len(merged)
        return result

    async def run(self, message: str, context: dict[str, Any] | None = None) -> AgentResult:
        ctx = context or {}
        mode_dry = resolve_dry_run(self.settings.dry_run, ctx)
        with dry_run_override(mode_dry):
            return await self._run(message, ctx)

    async def _run(self, message: str, context: dict[str, Any]) -> AgentResult:
        await self.events.emit_type(
            "agent.message",
            source="user",
            target=self.name,
            payload={"message": message, "dry_run": resolve_dry_run(self.settings.dry_run, context)},
        )
        AGENT_RUNS.labels(agent=self.name, framework=self.framework).inc()

        if looks_like_client_query(message):
            inventory = await self.client.live_client_inventory()
            text = format_live_clients_message(inventory["clients"])
            if inventory.get("dry_run") and not inventory.get("clients"):
                text = (
                    "Dry-run is enabled — not querying live UniFi clients "
                    f"({inventory.get('unifi_url') or 'no UNIFI_URL'}). "
                    "Restart with DRY_RUN=false."
                )
            mem = await self._mem()
            await mem.set("last_live_clients", inventory, namespace="unifi")
            return AgentResult(
                agent=self.name,
                message=text,
                data=inventory,
                framework=self.framework,
            )

        if looks_like_vlan_query(message):
            inventory = await self.client.live_vlan_inventory()
            text = format_live_vlans_message(inventory["networks"])
            if inventory.get("dry_run") and not inventory.get("networks"):
                text = (
                    "Dry-run is enabled — not querying the live UniFi controller "
                    f"({inventory.get('unifi_url') or 'no UNIFI_URL'}). "
                    "Restart with DRY_RUN=false. "
                    "API key loads from Keychain service `homelab` account `unifi_api_key` "
                    "when SECRETS_BACKEND=passwords."
                )
            mem = await self._mem()
            await mem.set("last_live_vlans", inventory, namespace="unifi")
            return AgentResult(
                agent=self.name,
                message=text,
                data=inventory,
                framework=self.framework,
            )

        flow = await self._vlan_flow()
        hitl_result = await flow.handle_pending_or_new(message)
        if hitl_result is not None:
            action = (hitl_result.data or {}).get("action")
            if action == "use_existing_vlan":
                return hitl_result
            if action == "create_vlan":
                spec = VlanSpec.model_validate(hitl_result.data["vlan"])
                applied = await self._apply_vlan_specs([spec])
                hitl_result.data["ensure"] = applied
                hitl_result.message = (
                    f"Created VLAN '{spec.name}' (id {spec.vlan_id}, {spec.subnet}). "
                    f"Setup saved for future recreate "
                    f"({hitl_result.data['ensure'].get('stored_setup_count')} VLAN(s) remembered)."
                )
                await self.events.emit_type(
                    "agent.message",
                    source=self.name,
                    target="user",
                    payload={"action": "create_vlan", "vlan_id": spec.vlan_id},
                )
                return hitl_result
            if action == "apply_last_setup":
                specs = [VlanSpec.model_validate(v) for v in hitl_result.data.get("vlans") or []]
                applied = await self._apply_vlan_specs(specs)
                return AgentResult(
                    agent=self.name,
                    message=(
                        f"Reused last setup: created={len(applied['created'])} "
                        f"already_present={len(applied['skipped'])}."
                    ),
                    data={"ensure": applied, "reuse": True},
                    framework=self.framework,
                )
            return hitl_result

        if wants_delete_vlans(message):
            hitl = await self._hitl()
            last = await hitl.get_last_setup("vlans")
            if last and (last.get("setup") or {}).get("vlans"):
                specs = [VlanSpec.model_validate(v) for v in last["setup"]["vlans"]]
            else:
                specs = load_vlan_specs(self.settings.unifi_vlans)
            if not specs:
                return AgentResult(
                    agent=self.name,
                    message=(
                        "No remembered or env-configured VLANs to delete. "
                        "Set UNIFI_VLANS or create VLANs first."
                    ),
                    data={"deleted": []},
                    framework=self.framework,
                )
            deleted = await self.client.clear_managed_vlans(specs)
            mem = await self._mem()
            await mem.set("last_vlan_delete", deleted, namespace="unifi")
            return AgentResult(
                agent=self.name,
                message=(
                    f"Deleted {len(deleted['deleted'])} managed VLAN(s). "
                    "Last setup is still remembered — ask me to recreate to reuse it."
                ),
                data=deleted,
                framework=self.framework,
            )

        if looks_like_bulk_vlan_setup(message) or (
            wants_vlan_setup(message) and not looks_like_vlan_create(message)
        ):
            specs = load_vlan_specs(self.settings.unifi_vlans)
            hitl = await self._hitl()
            last = await hitl.get_last_setup("vlans")
            if not specs and last and (last.get("setup") or {}).get("vlans"):
                return await flow._start_recreate()
            if not specs:
                return AgentResult(
                    agent=self.name,
                    message=(
                        "No desired VLANs configured. Set UNIFI_VLANS in .env as a JSON array, "
                        "or say 'create a vlan' to add one interactively."
                    ),
                    data={"created": [], "skipped": []},
                    framework=self.framework,
                )
            status = await self.client.vlan_status(specs)
            if last and (last.get("setup") or {}).get("vlans") and status.get("missing"):
                if looks_like_vlan_recreate(message):
                    return await flow._start_recreate()
            result = await self._apply_vlan_specs(specs)
            mem = await self._mem()
            await mem.set("last_vlan_ensure", result, namespace="unifi")
            summary = (
                f"Ensured VLANs: created={len(result['created'])} "
                f"already_present={len(result['skipped'])} dry_run={result['dry_run']}. "
                "Setup saved for recreate."
            )
            return AgentResult(
                agent=self.name,
                message=summary,
                data=result,
                framework=self.framework,
            )

        try:
            return await self._run_openai_agents(message)
        except Exception as exc:  # noqa: BLE001
            await self.events.emit_type(
                "agent.message",
                source=self.name,
                target="user",
                payload={"fallback": "llm_router", "reason": str(exc)},
            )
            return await self._run_simple(message)

    async def _run_openai_agents(self, message: str) -> AgentResult:
        from agents import Runner, set_tracing_disabled

        set_tracing_disabled(True)
        sdk_agent = build_openai_agent(self.client)
        result = await Runner.run(sdk_agent, message)
        text = str(result.final_output)
        mem = await self._mem()
        await mem.set("last_run", {"message": message, "result": text}, namespace="unifi")
        await self.events.emit_type(
            "agent.message",
            source=self.name,
            target="user",
            payload={"framework": self.framework},
        )
        return AgentResult(agent=self.name, message=text, framework=self.framework)

    async def _run_simple(self, message: str) -> AgentResult:
        summary = await self.client.health_summary()
        live = await self.client.live_vlan_inventory()
        llm = await self.llm.chat(
            [
                {"role": "system", "content": FALLBACK_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"{message}\n\nHealth: {summary}\nLive networks: {live}",
                },
            ],
            source=self.name,
        )
        mem = await self._mem()
        await mem.set(
            "last_run",
            {"message": message, "result": llm.content, "live_networks": live},
            namespace="unifi",
        )
        return AgentResult(
            agent=self.name,
            message=llm.content,
            data={"health": summary, "live_networks": live, "provider": llm.provider},
            framework=self.framework,
        )

    async def monitor(self, job: MonitorJob) -> MonitorResult:
        await self.events.emit_type(
            "schedule.tick",
            source="scheduler",
            target=self.name,
            payload={"job": job.name},
        )
        health = await self.client.health_summary()
        findings = []
        if health.get("offline_devices", 0) > 0:
            findings.append(
                {"severity": "warning", "msg": f"{health['offline_devices']} offline devices"}
            )
        vlan_state = health.get("vlans") or {}
        missing = vlan_state.get("missing") or []
        if missing:
            findings.append(
                {
                    "severity": "warning",
                    "msg": (
                        f"missing VLANs: {', '.join(missing)} "
                        "(ask human to recreate / reuse last setup)"
                    ),
                }
            )
        mem = await self._mem()
        await mem.set("last_monitor", health, namespace="unifi")
        return MonitorResult(
            agent=self.name,
            job=job.name,
            ok=len(findings) == 0,
            findings=findings,
            summary=(
                f"devices={health.get('device_count')} "
                f"clients={health.get('client_count')} "
                f"vlans_ok={vlan_state.get('ok')}"
            ),
        )

    async def health(self) -> Health:
        summary = await self.client.health_summary()
        return Health(agent=self.name, healthy=True, details=summary)

    async def live_client_inventory(self) -> dict[str, Any]:
        """RPC: connected clients with IPs (used by Proxmox host discovery)."""
        return await self.client.live_client_inventory()

