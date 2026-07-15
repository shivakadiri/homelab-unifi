from __future__ import annotations

import ipaddress
import re
from typing import Any

from homelab_unifi.runtime.protocol import AgentResult
from homelab_unifi.runtime.hitl import HitlManager, HitlQuestion, HitlSession, parse_yes_no
from homelab_unifi.skills import (
    looks_like_bulk_vlan_setup,
    looks_like_vlan_create,
    looks_like_vlan_recreate,
)
from homelab_unifi.vlan_resolve import (
    extract_vlan_name_reference,
    find_exact_vlan,
    find_similar_vlans,
    format_vlan_choice_prompt,
    live_network_to_summary,
)
from homelab_unifi.vlans import VlanSpec


VLAN_CREATE_FIELDS: list[HitlQuestion] = [
    HitlQuestion(
        id="name",
        field="name",
        prompt="What should this VLAN be named? (e.g. Homelab, IoT, Cameras)",
        help="Human-readable network name in UniFi. Other settings are filled from the name.",
    ),
]


# Well-known name → id/subnet/purpose (gateway + DHCP inferred).
NAME_PRESETS: dict[str, dict[str, Any]] = {
    "general": {"vlan_id": 10, "subnet": "10.10.0.0/24", "purpose": "corporate"},
    "homelab": {"vlan_id": 20, "subnet": "10.20.0.0/24", "purpose": "corporate"},
    "iot": {"vlan_id": 30, "subnet": "10.30.0.0/24", "purpose": "corporate"},
    "restricted": {"vlan_id": 40, "subnet": "10.40.0.0/24", "purpose": "corporate"},
    "guest": {"vlan_id": 50, "subnet": "10.50.0.0/24", "purpose": "guest"},
    "guests": {"vlan_id": 50, "subnet": "10.50.0.0/24", "purpose": "guest"},
    "cameras": {"vlan_id": 60, "subnet": "10.60.0.0/24", "purpose": "corporate"},
    "camera": {"vlan_id": 60, "subnet": "10.60.0.0/24", "purpose": "corporate"},
}


def _slug_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def defaults_from_name(name: str) -> dict[str, Any]:
    """Fill VLAN id/subnet/purpose (and related) from a human name alone."""
    raw_name = name.strip()
    slug = _slug_name(raw_name)
    preset = NAME_PRESETS.get(slug)
    if preset:
        out: dict[str, Any] = {"name": raw_name, **preset}
    else:
        # Stable id in 100–254 so subnet fits 10.{id}.0.0/24 and avoids 10–60 presets.
        digest = sum((i + 1) * ord(c) for i, c in enumerate(slug)) or 1
        vlan_id = 100 + (digest % 155)
        purpose = "guest" if "guest" in slug else "corporate"
        out = {
            "name": raw_name,
            "vlan_id": vlan_id,
            "subnet": f"10.{vlan_id}.0.0/24",
            "purpose": purpose,
        }
    if "subnet" in out:
        gw = _infer_gateway(str(out["subnet"]))
        if gw:
            out.setdefault("gateway", gw)
        start, stop = _infer_dhcp(str(out["subnet"]))
        if start:
            out.setdefault("dhcp_start", start)
        if stop:
            out.setdefault("dhcp_stop", stop)
    out.setdefault("purpose", "corporate")
    out.setdefault("domain", "none")
    out.setdefault("description", "none")
    return out


def _infer_gateway(subnet: str) -> str | None:
    try:
        net = ipaddress.ip_network(subnet, strict=False)
        return str(next(net.hosts()))
    except ValueError:
        return None


def _infer_dhcp(subnet: str) -> tuple[str | None, str | None]:
    try:
        net = ipaddress.ip_network(subnet, strict=False)
        hosts = list(net.hosts())
        if len(hosts) < 10:
            return (str(hosts[1]), str(hosts[-1])) if len(hosts) > 2 else (None, None)
        start = hosts[min(49, len(hosts) // 5)]
        stop = hosts[min(len(hosts) - 2, max(len(hosts) - 6, 200))]
        return str(start), str(stop)
    except ValueError:
        return None, None


def answers_to_spec(answers: dict[str, Any]) -> VlanSpec:
    domain = answers.get("domain")
    if domain in (None, "", "none", "skip", "-"):
        domain = None
    description = answers.get("description")
    if description in (None, "", "none", "skip", "-"):
        description = None
    return VlanSpec(
        name=str(answers["name"]).strip(),
        id=int(answers["vlan_id"]),
        subnet=str(answers["subnet"]).strip(),
        gateway=str(answers["gateway"]).strip(),
        dhcp_start=str(answers["dhcp_start"]).strip(),
        dhcp_stop=str(answers["dhcp_stop"]).strip(),
        purpose=str(answers.get("purpose") or "corporate").strip(),
        domain=domain,
        description=description,
    )


def validate_partial(answers: dict[str, Any]) -> str | None:
    if "vlan_id" in answers:
        try:
            vid = int(answers["vlan_id"])
        except (TypeError, ValueError):
            return "VLAN ID must be an integer between 1 and 4094."
        if not 1 <= vid <= 4094:
            return "VLAN ID must be between 1 and 4094."
    if "subnet" in answers:
        try:
            ipaddress.ip_network(str(answers["subnet"]), strict=False)
        except ValueError:
            return "Subnet must be a valid CIDR like 10.20.0.0/24."
    for key in ("gateway", "dhcp_start", "dhcp_stop"):
        if key in answers:
            try:
                ipaddress.ip_address(str(answers[key]))
            except ValueError:
                return f"{key} must be a valid IP address."
    return None


def apply_smart_defaults(answers: dict[str, Any]) -> dict[str, Any]:
    out = dict(answers)
    # Name alone is enough — fill the rest unless the user already provided values.
    if "name" in out and str(out["name"]).strip():
        inferred = defaults_from_name(str(out["name"]))
        for key, value in inferred.items():
            if key == "name":
                continue
            out.setdefault(key, value)
    if "subnet" in out and "gateway" not in out:
        gw = _infer_gateway(str(out["subnet"]))
        if gw:
            out["gateway"] = gw
    if "subnet" in out and ("dhcp_start" not in out or "dhcp_stop" not in out):
        start, stop = _infer_dhcp(str(out["subnet"]))
        if start and "dhcp_start" not in out:
            out["dhcp_start"] = start
        if stop and "dhcp_stop" not in out:
            out["dhcp_stop"] = stop
    out.setdefault("purpose", "corporate")
    out.setdefault("domain", "none")
    out.setdefault("description", "none")
    return out


def extract_inline_answers(message: str) -> dict[str, Any]:
    """Pull obvious key/value pairs from a free-form create request."""
    found: dict[str, Any] = {}
    patterns = {
        "name": r"(?:name|called|named)\s*[:=]?\s*([A-Za-z0-9 _-]{2,32})",
        "vlan_id": r"vlan\s*(?:id)?\s*[:=]?\s*(\d{1,4})\b",
        "subnet": r"(?:subnet|cidr)\s*[:=]?\s*(\d+\.\d+\.\d+\.\d+/\d+)",
        "gateway": r"gateway\s*[:=]?\s*(\d+\.\d+\.\d+\.\d+)",
        "purpose": r"purpose\s*[:=]?\s*(corporate|guest|vlan-only)",
    }
    for field, pat in patterns.items():
        m = re.search(pat, message, re.I)
        if m:
            found[field] = m.group(1).strip()
    name = extract_vlan_name_reference(message)
    if name and "name" not in found:
        found["name"] = name
    return apply_smart_defaults(found)


class VlanHitlFlow:
    def __init__(
        self,
        hitl: HitlManager,
        agent_name: str,
        framework: str,
        *,
        list_networks: Any | None = None,
    ) -> None:
        self.hitl = hitl
        self.agent_name = agent_name
        self.framework = framework
        self._list_networks = list_networks

    async def _networks(self) -> list[dict[str, Any]]:
        if self._list_networks is None:
            return []
        try:
            result = await self._list_networks()
        except Exception:  # noqa: BLE001
            return []
        if isinstance(result, dict):
            nets = result.get("networks") or []
            return [n for n in nets if isinstance(n, dict)]
        if isinstance(result, list):
            return [n for n in result if isinstance(n, dict)]
        return []

    def _awaiting_result(self, session: HitlSession, extra: dict[str, Any] | None = None) -> AgentResult:
        return AgentResult(
            agent=self.agent_name,
            message=self.hitl.format_prompt(session),
            data={
                "hitl": True,
                "kind": session.kind,
                "answers_so_far": session.answers,
                **(extra or {}),
            },
            framework=self.framework,
            needs_input=True,
            session_id=session.id,
            questions=[qq.model_dump() for qq in session.pending_questions()],
        )

    def _existing_result(self, net: dict[str, Any]) -> AgentResult:
        summary = live_network_to_summary(net)
        return AgentResult(
            agent=self.agent_name,
            message=(
                f"VLAN '{summary.get('name')}' already exists "
                f"(id {summary.get('vlan_id')}, {summary.get('subnet')}). Using it."
            ),
            data={"action": "use_existing_vlan", "vlan": summary},
            framework=self.framework,
            needs_input=False,
        )

    def _create_result(self, answers: dict[str, Any]) -> AgentResult:
        filled = apply_smart_defaults(answers)
        spec = answers_to_spec(filled)
        return AgentResult(
            agent=self.agent_name,
            message=(
                f"Got it — creating VLAN '{spec.name}' "
                f"(id {spec.vlan_id}, {spec.subnet})."
            ),
            data={"action": "create_vlan", "vlan": spec.model_dump(by_alias=True)},
            framework=self.framework,
        )

    async def handle_pending_or_new(self, message: str) -> AgentResult | None:
        pending = await self.hitl.get_pending()

        # New create/resolve intent cancels stale technical questionnaires.
        if pending and looks_like_vlan_create(message) and pending.kind == "create_vlan":
            await self.hitl.clear_pending()
            pending = None
        if pending and pending.kind == "create_vlan" and extract_vlan_name_reference(message):
            # User restated a named VLAN request while stuck in an old form.
            await self.hitl.clear_pending()
            pending = None

        if pending:
            return await self._continue(pending, message)

        if looks_like_vlan_recreate(message):
            return await self._start_recreate()

        if looks_like_vlan_create(message) and not looks_like_bulk_vlan_setup(message):
            return await self._start_create(message)

        # Resolve a bare "vlan Foo" reference without a create verb.
        name = extract_vlan_name_reference(message)
        if name and re.search(r"\bvlan\b", message, re.I):
            return await self._resolve_name(name)

        return None

    async def _resolve_name(self, name: str) -> AgentResult:
        networks = await self._networks()
        exact = find_exact_vlan(networks, name)
        if exact:
            return self._existing_result(exact)

        similar = find_similar_vlans(networks, name)
        if similar:
            session = await self.hitl.start(
                "choose_vlan",
                [
                    HitlQuestion(
                        id="choice",
                        field="choice",
                        prompt=format_vlan_choice_prompt(name, similar),
                        help="Number, existing name, or `create`",
                    )
                ],
                meta={"requested_name": name, "similar": similar},
            )
            return self._awaiting_result(session, {"similar": similar, "requested_name": name})

        # Nothing similar — create with name-based defaults (no questionnaire).
        return self._create_result({"name": name})

    async def _continue(self, session: HitlSession, message: str) -> AgentResult:
        if session.kind == "reuse_vlan_setup":
            yn = parse_yes_no(message)
            if yn is None:
                return self._awaiting_result(session)
            await self.hitl.clear_pending()
            if yn:
                last = await self.hitl.get_last_setup("vlans")
                setup = (last or {}).get("setup") or {}
                vlans = setup.get("vlans") or []
                return AgentResult(
                    agent=self.agent_name,
                    message="Reusing your last VLAN setup.",
                    data={"action": "apply_last_setup", "vlans": vlans, "reuse": True},
                    framework=self.framework,
                    needs_input=False,
                )
            return await self._start_create("create a vlan")

        if session.kind == "choose_vlan":
            return await self._continue_choose(session, message)

        # Stale technical questionnaire: if user sends a name-like answer for vlan_id, recover.
        q = session.current_question()
        text = message.strip()
        if q and q.field in {"vlan_id", "subnet", "gateway", "dhcp_start", "dhcp_stop", "purpose"}:
            if not text.isdigit() and not re.match(r"^\d+\.\d+\.\d+\.\d+", text):
                name = extract_vlan_name_reference(text) or text.split()[0]
                await self.hitl.clear_pending()
                return await self._resolve_name(name)

        before = dict(session.answers)
        updated = await self.hitl.answer(message)
        if updated.status == "cancelled":
            return AgentResult(
                agent=self.agent_name,
                message="Cancelled. No changes were made.",
                data={"hitl": True, "cancelled": True},
                framework=self.framework,
            )

        err = validate_partial(updated.answers)
        if err:
            bad_fields = [k for k in updated.answers.keys() if k not in before]
            for f in bad_fields:
                updated.answers.pop(f, None)
            updated.status = "awaiting_input"
            updated.current_index = 0
            while updated.current_index < len(updated.questions):
                f = updated.questions[updated.current_index].field
                if f not in updated.answers:
                    break
                updated.current_index += 1
            await self.hitl.save_pending(updated)
            prompt = self.hitl.format_prompt(updated)
            return AgentResult(
                agent=self.agent_name,
                message=f"{err}\n\n{prompt}",
                data={"hitl": True, "validation_error": err},
                framework=self.framework,
                needs_input=True,
                session_id=updated.id,
                questions=[qq.model_dump() for qq in updated.pending_questions()],
            )

        if "name" in updated.answers:
            name = str(updated.answers["name"]).strip()
            await self.hitl.clear_pending()
            return await self._resolve_name(name)

        if updated.status != "complete":
            return self._awaiting_result(updated)

        return self._create_result(updated.answers)

    async def _continue_choose(self, session: HitlSession, message: str) -> AgentResult:
        text = message.strip()
        similar = list((session.meta or {}).get("similar") or [])
        requested = str((session.meta or {}).get("requested_name") or "vlan")
        lower = text.lower()

        if lower in {"create", "new", "make", "add"}:
            await self.hitl.clear_pending()
            return self._create_result({"name": requested})

        if text.isdigit():
            idx = int(text) - 1
            if 0 <= idx < len(similar):
                await self.hitl.clear_pending()
                return self._existing_result(similar[idx])

        # Match by name against similar or live inventory.
        networks = similar or await self._networks()
        exact = find_exact_vlan(networks, text)
        if exact:
            await self.hitl.clear_pending()
            return self._existing_result(exact)

        await self.hitl.save_pending(session)
        return AgentResult(
            agent=self.agent_name,
            message=(
                "I didn't catch that. "
                + format_vlan_choice_prompt(requested, similar or networks[:5])
            ),
            data={"hitl": True, "kind": "choose_vlan"},
            framework=self.framework,
            needs_input=True,
            session_id=session.id,
            questions=[qq.model_dump() for qq in session.pending_questions()],
        )

    async def _start_create(self, message: str) -> AgentResult:
        name = extract_vlan_name_reference(message)
        prefill = extract_inline_answers(message)
        if name or prefill.get("name"):
            return await self._resolve_name(str(name or prefill["name"]))

        session = await self.hitl.start(
            "create_vlan",
            VLAN_CREATE_FIELDS,
            meta={"source_message": message},
        )
        return self._awaiting_result(session, {"prefilled": prefill})

    async def _start_recreate(self) -> AgentResult:
        last = await self.hitl.get_last_setup("vlans")
        if not last or not (last.get("setup") or {}).get("vlans"):
            return await self._start_create("create a vlan")

        vlans = last["setup"]["vlans"]
        summary_lines = [
            f"- {v.get('name')} (VLAN {v.get('id')}) {v.get('subnet')} [{v.get('purpose')}]"
            for v in vlans
        ]
        session = await self.hitl.start(
            "reuse_vlan_setup",
            [
                HitlQuestion(
                    id="reuse",
                    field="reuse",
                    prompt=(
                        "I found your last VLAN setup:\n"
                        + "\n".join(summary_lines)
                        + "\n\nReuse this setup?"
                    ),
                    choices=["yes", "no"],
                )
            ],
            meta={"last_setup": last},
        )
        return self._awaiting_result(session)
