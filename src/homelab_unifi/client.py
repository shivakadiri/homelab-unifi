from __future__ import annotations

import time
from typing import Any

import httpx

from homelab_unifi.runtime.settings import Settings
from homelab_unifi.runtime.events import EventBus
from homelab_unifi.runtime.observability import TOOL_ERRORS
from homelab_unifi.clients import format_live_clients_message, summarize_client
from homelab_unifi.runtime.request_mode import resolve_dry_run
from homelab_unifi.vlans import VlanSpec, load_vlan_specs, summarize_live_network


class UniFiClient:
    """HTTP client for the UniFi Network application API."""

    def __init__(self, settings: Settings, events: EventBus) -> None:
        self.settings = settings
        self.events = events
        self._dry_networks: list[dict[str, Any]] = []

    def _dry_run(self) -> bool:
        # Plan mode forces dry-run; live Agent mode still needs a configured URL.
        return resolve_dry_run(self.settings.dry_run) or not self.settings.unifi_url

    def _site_path(self, suffix: str) -> str:
        return f"/proxy/network/api/s/{self.settings.unifi_site}/{suffix}"

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if self._dry_run():
            await self.events.emit_type(
                "tool.api",
                source="unifi",
                target="unifi-api",
                payload={
                    "method": method,
                    "path": path,
                    "dry_run": True,
                    "json": kwargs.get("json"),
                },
            )
            if path.endswith("/rest/networkconf") and method.upper() == "GET":
                return {"dry_run": True, "data": list(self._dry_networks)}
            if path.endswith("/rest/networkconf") and method.upper() == "POST":
                body = dict(kwargs.get("json") or {})
                body["_id"] = f"dry-{body.get('vlan')}-{body.get('name')}"
                self._dry_networks.append(body)
                return {"dry_run": True, "data": [body]}
            return {"dry_run": True, "path": path, "data": []}

        started = time.perf_counter()
        headers = {}
        if self.settings.unifi_api_key:
            headers["X-API-KEY"] = self.settings.unifi_api_key
        url = self.settings.unifi_url.rstrip("/") + path
        try:
            async with httpx.AsyncClient(verify=False, timeout=30.0, headers=headers) as client:
                resp = await client.request(method, url, **kwargs)
                resp.raise_for_status()
                data = resp.json()
            await self.events.emit_type(
                "tool.api",
                source="unifi",
                target="unifi-api",
                payload={"method": method, "path": path},
                duration_ms=(time.perf_counter() - started) * 1000,
            )
            return data
        except Exception as exc:  # noqa: BLE001
            TOOL_ERRORS.labels(agent="unifi", tool=path).inc()
            await self.events.emit_type(
                "tool.api",
                source="unifi",
                target="unifi-api",
                error=str(exc),
                payload={"method": method, "path": path},
            )
            raise

    async def list_devices(self) -> list[dict[str, Any]]:
        data = await self._request("GET", self._site_path("stat/device"))
        if isinstance(data, dict) and "data" in data:
            return list(data["data"])
        return []

    async def list_clients(self) -> list[dict[str, Any]]:
        data = await self._request("GET", self._site_path("stat/sta"))
        if isinstance(data, dict) and "data" in data:
            return list(data["data"])
        return []

    async def live_client_inventory(self) -> dict[str, Any]:
        """Connected clients with IP/hostname — used by UI and Proxmox discovery."""
        raw = await self.list_clients()
        summarized = [summarize_client(c) for c in raw]
        summarized.sort(
            key=lambda c: (
                c.get("ip") is None,
                str(c.get("ip") or ""),
                str(c.get("name") or "").lower(),
            )
        )
        with_ip = [c for c in summarized if c.get("ip")]
        return {
            "count": len(summarized),
            "with_ip": len(with_ip),
            "clients": summarized,
            "unifi_url": self.settings.unifi_url,
            "dry_run": self._dry_run(),
        }

    async def list_networks(self) -> list[dict[str, Any]]:
        data = await self._request("GET", self._site_path("rest/networkconf"))
        if isinstance(data, dict) and "data" in data:
            return list(data["data"])
        return []

    async def create_network(self, payload: dict[str, Any]) -> dict[str, Any]:
        data = await self._request(
            "POST",
            self._site_path("rest/networkconf"),
            json=payload,
        )
        if isinstance(data, dict) and data.get("data"):
            created = data["data"][0]
            return created if isinstance(created, dict) else {"data": created}
        return data if isinstance(data, dict) else {"result": data}

    async def live_vlan_inventory(self) -> dict[str, Any]:
        networks = await self.list_networks()
        summarized = [summarize_live_network(n) for n in networks]
        summarized.sort(
            key=lambda n: (n.get("vlan_id") is None, n.get("vlan_id") or 0, n.get("name") or "")
        )
        return {
            "count": len(summarized),
            "networks": summarized,
            "unifi_url": self.settings.unifi_url,
            "dry_run": self._dry_run(),
        }

    async def ensure_vlans(self, specs: list[VlanSpec] | None = None) -> dict[str, Any]:
        specs = specs if specs is not None else load_vlan_specs(self.settings.unifi_vlans)
        existing = await self.list_networks()
        by_vlan: dict[int, dict[str, Any]] = {}
        by_name: dict[str, dict[str, Any]] = {}
        for net in existing:
            vlan = net.get("vlan")
            if vlan is not None:
                try:
                    by_vlan[int(vlan)] = net
                except (TypeError, ValueError):
                    pass
            if net.get("name"):
                by_name[str(net["name"]).lower()] = net

        created: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for spec in specs:
            match = by_vlan.get(spec.vlan_id) or by_name.get(spec.name.lower())
            if match:
                skipped.append(
                    {
                        "name": spec.name,
                        "vlan_id": spec.vlan_id,
                        "status": "exists",
                        "existing_id": match.get("_id"),
                    }
                )
                continue
            payload = spec.unifi_payload()
            result = await self.create_network(payload)
            created.append(
                {
                    "name": spec.name,
                    "vlan_id": spec.vlan_id,
                    "status": "created",
                    "subnet": spec.subnet,
                    "purpose": spec.purpose,
                    "result_id": result.get("_id"),
                    "dry_run": bool(result.get("dry_run") or self._dry_run()),
                }
            )
            await self.events.emit_type(
                "agent.call",
                source="unifi",
                target="vlan",
                payload={
                    "action": "create",
                    "name": spec.name,
                    "vlan_id": spec.vlan_id,
                    "subnet": spec.subnet,
                },
            )

        return {
            "desired": [s.model_dump(by_alias=True) for s in specs],
            "created": created,
            "skipped": skipped,
            "missing_before": len(created),
            "dry_run": self._dry_run(),
        }

    async def vlan_status(self, specs: list[VlanSpec] | None = None) -> dict[str, Any]:
        specs = specs if specs is not None else load_vlan_specs(self.settings.unifi_vlans)
        existing = await self.list_networks()
        present_vlans = set()
        for net in existing:
            vlan = net.get("vlan")
            if vlan is not None:
                try:
                    present_vlans.add(int(vlan))
                except (TypeError, ValueError):
                    pass
        report = []
        missing = []
        for spec in specs:
            ok = spec.vlan_id in present_vlans
            item = {
                "name": spec.name,
                "vlan_id": spec.vlan_id,
                "subnet": spec.subnet,
                "purpose": spec.purpose,
                "present": ok,
            }
            report.append(item)
            if not ok:
                missing.append(spec.name)
        return {
            "vlans": report,
            "missing": missing,
            "ok": len(missing) == 0,
            "dry_run": self._dry_run(),
        }

    async def health_summary(self) -> dict[str, Any]:
        try:
            devices = await self.list_devices()
            clients = await self.list_clients()
            vlan_state = await self.vlan_status()
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": str(exc),
                "unifi_url": self.settings.unifi_url,
                "dry_run": self._dry_run(),
            }
        offline = [
            d for d in devices if d.get("state") not in (1, "1", None) and not d.get("dry_run")
        ]
        return {
            "device_count": len(devices),
            "client_count": len(clients),
            "offline_devices": len(offline),
            "vlans": vlan_state,
            "unifi_url": self.settings.unifi_url,
            "dry_run": self._dry_run(),
        }

    async def delete_network(self, network_id: str) -> dict[str, Any]:
        if self._dry_run():
            self._dry_networks = [n for n in self._dry_networks if n.get("_id") != network_id]
            await self.events.emit_type(
                "tool.api",
                source="unifi",
                target="unifi-api",
                payload={
                    "method": "DELETE",
                    "path": "rest/networkconf",
                    "id": network_id,
                    "dry_run": True,
                },
            )
            return {"dry_run": True, "deleted": network_id}
        data = await self._request(
            "DELETE",
            self._site_path(f"rest/networkconf/{network_id}"),
        )
        return data if isinstance(data, dict) else {"result": data}

    async def clear_managed_vlans(self, specs: list[VlanSpec] | None = None) -> dict[str, Any]:
        """Delete networks matching desired/managed VLAN ids or names."""
        specs = specs if specs is not None else load_vlan_specs(self.settings.unifi_vlans)
        wanted_ids = {s.vlan_id for s in specs}
        wanted_names = {s.name.lower() for s in specs}
        existing = await self.list_networks()
        deleted = []
        for net in existing:
            vlan = net.get("vlan")
            name = str(net.get("name") or "").lower()
            try:
                vlan_i = int(vlan) if vlan is not None else None
            except (TypeError, ValueError):
                vlan_i = None
            if vlan_i in wanted_ids or name in wanted_names:
                nid = net.get("_id")
                if nid:
                    await self.delete_network(str(nid))
                    deleted.append({"name": net.get("name"), "vlan": vlan_i, "_id": nid})
        return {"deleted": deleted, "dry_run": self._dry_run()}
