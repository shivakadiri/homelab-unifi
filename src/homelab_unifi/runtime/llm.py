from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from homelab_unifi.runtime.events import EventBus, get_event_bus
from homelab_unifi.runtime.settings import Settings, get_settings


class LLMResponse(BaseModel):
    content: str
    provider: str
    model: str
    raw: dict[str, Any] = Field(default_factory=dict)


class LLMRouter:
    def __init__(
        self,
        settings: Settings | None = None,
        events: EventBus | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.events = events or get_event_bus()

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        source: str = "llm",
        temperature: float = 0.2,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse:
        try:
            import litellm

            litellm.drop_params = True
            model = f"anthropic/{self.settings.anthropic_model}"
            if self.settings.anthropic_api_key:
                resp = await litellm.acompletion(
                    model=model,
                    messages=messages,
                    temperature=temperature,
                    api_key=self.settings.anthropic_api_key,
                )
                content = resp.choices[0].message.content or ""
                return LLMResponse(content=content, provider="anthropic", model=model)
        except Exception:
            pass
        summary = messages[-1]["content"] if messages else ""
        return LLMResponse(
            content=f"[dry-llm] Echoing: {summary[:500]}",
            provider="dry-llm",
            model="none",
        )


_router: LLMRouter | None = None


def get_llm_router() -> LLMRouter:
    global _router
    if _router is None:
        _router = LLMRouter()
    return _router
