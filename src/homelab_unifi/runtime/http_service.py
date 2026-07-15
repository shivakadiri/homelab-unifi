from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from homelab_unifi.runtime.protocol import AgentAdapter, MonitorJob
from homelab_unifi.runtime.events import get_event_bus


class RunBody(BaseModel):
    message: str
    context: dict[str, Any] = Field(default_factory=dict)


class RpcBody(BaseModel):
    method: str
    kwargs: dict[str, Any] = Field(default_factory=dict)


RpcHandler = Callable[..., Awaitable[Any]]


def create_agent_app(
    agent: AgentAdapter,
    *,
    rpc_methods: dict[str, RpcHandler] | None = None,
) -> FastAPI:
    """HTTP service surface for a single agent process."""
    events = get_event_bus()
    methods = dict(rpc_methods or {})

    app = FastAPI(title=f"Homelab Agent: {agent.name}", version="0.1.0")

    @app.get("/meta")
    async def meta() -> dict[str, str]:
        return {"name": agent.name, "framework": agent.framework}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        result = await agent.health()
        return result.model_dump()

    @app.post("/run")
    async def run(body: RunBody) -> dict[str, Any]:
        await events.emit_type(
            "agent.call",
            source="http",
            target=agent.name,
            payload={"action": "run", "remote": True},
        )
        try:
            result = await agent.run(body.message, body.context)
            return result.model_dump()
        except Exception as exc:  # noqa: BLE001
            await events.emit_type(
                "agent.message",
                source=agent.name,
                target="user",
                error=str(exc),
            )
            from homelab_unifi.runtime.protocol import AgentResult

            return AgentResult(
                agent=agent.name,
                message=f"Agent error: {exc}",
                data={"error": str(exc)},
                framework=getattr(agent, "framework", None),
            ).model_dump()

    @app.post("/monitor")
    async def monitor(body: MonitorJob) -> dict[str, Any]:
        result = await agent.monitor(body)
        return result.model_dump()

    @app.post("/rpc")
    async def rpc(body: RpcBody) -> dict[str, Any]:
        if body.method not in methods:
            # fall back to attribute on agent if awaitable callable
            attr = getattr(agent, body.method, None)
            if attr is None or not callable(attr):
                raise HTTPException(404, f"Unknown RPC method: {body.method}")
            await events.emit_type(
                "agent.call",
                source="http",
                target=agent.name,
                payload={"action": "rpc", "method": body.method, "remote": True},
            )
            result = await attr(**body.kwargs)
            return {"result": result}
        await events.emit_type(
            "agent.call",
            source="http",
            target=agent.name,
            payload={"action": "rpc", "method": body.method, "remote": True},
        )
        result = await methods[body.method](**body.kwargs)
        return {"result": result}

    return app


def run_agent_service(
    agent: AgentAdapter,
    *,
    host: str = "0.0.0.0",
    port: int = 8081,
    rpc_methods: dict[str, RpcHandler] | None = None,
) -> None:
    import uvicorn

    app = create_agent_app(agent, rpc_methods=rpc_methods)
    uvicorn.run(app, host=host, port=port, log_level="info")
