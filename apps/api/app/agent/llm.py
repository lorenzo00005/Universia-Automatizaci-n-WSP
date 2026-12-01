"""Proveedor de LLM.

El resto del sistema habla con `LLMProvider`, no con el SDK. Así los tests usan un proveedor
falso con respuestas guionadas y, si algún día hace falta, se cambia de proveedor sin tocar
el orquestador.

Modelos (configurables por .env):
- Agente: Claude Sonnet 5.5 (`claude-sonnet-5-5`), con fallback del lado del servidor si el
  modelo declina por política.
- Clasificación y ruteo: Claude Haiku 5.5 (`claude-haiku-5-5`), con salida estructurada.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

import anthropic

from app.core.config import get_settings

Effort = Literal["low", "medium", "high"]

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(Exception):
    """No se pudo obtener respuesta del modelo (red, cuota, credenciales)."""


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass
class LLMRequest:
    model: str
    messages: list[dict[str, Any]]
    system: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=list)
    max_tokens: int = 4096
    effort: Effort = "medium"
    # JSON Schema para salida estructurada (sólo para clasificaciones).
    output_schema: dict[str, Any] | None = None
    # Reintento en otro modelo del lado del servidor si el pedido es declinado.
    server_fallback: bool = False


@dataclass
class LLMResponse:
    # Bloques tal como los devuelve la API (dicts). Se reenvían sin tocar en el loop.
    content: list[dict[str, Any]]
    stop_reason: str | None
    model: str
    usage: LLMUsage

    @property
    def text(self) -> str:
        return "\n".join(b["text"] for b in self.content if b.get("type") == "text").strip()

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b for b in self.content if b.get("type") == "tool_use"]


class LLMProvider(Protocol):
    async def complete(self, req: LLMRequest) -> LLMResponse: ...


class AnthropicProvider:
    """Implementación con el SDK oficial de Anthropic (cliente async)."""

    def __init__(self, api_key: str | None = None) -> None:
        key = api_key if api_key is not None else get_settings().anthropic_api_key
        self._client = anthropic.AsyncAnthropic(api_key=key or None, max_retries=3, timeout=90.0)

    async def complete(self, req: LLMRequest) -> LLMResponse:
        params: dict[str, Any] = {
            "model": req.model,
            "max_tokens": req.max_tokens,
            "messages": req.messages,
            "output_config": {"effort": req.effort},
            # Caché automático: cachea el último bloque cacheable (sistema + historial).
            "cache_control": {"type": "ephemeral"},
        }
        if req.system:
            params["system"] = req.system
        if req.tools:
            params["tools"] = req.tools
        if req.output_schema is not None:
            params["output_config"]["format"] = {"type": "json_schema", "schema": req.output_schema}
        try:
            if req.server_fallback:
                resp: Any = await self._client.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **params
                )
            else:
                resp = await self._client.messages.create(**params)
        except anthropic.AuthenticationError as exc:
            raise LLMError("La API key de Anthropic no es válida (ANTHROPIC_API_KEY).") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"Error de la API de Anthropic ({exc.status_code}).") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("No se pudo conectar con la API de Anthropic.") from exc

        usage = resp.usage
        return LLMResponse(
            content=[cast(dict[str, Any], b.to_dict()) for b in resp.content],
            stop_reason=resp.stop_reason,
            model=resp.model,
            usage=LLMUsage(
                input_tokens=usage.input_tokens or 0,
                output_tokens=usage.output_tokens or 0,
                cache_read_tokens=usage.cache_read_input_tokens or 0,
                cache_write_tokens=usage.cache_creation_input_tokens or 0,
            ),
        )


_provider: LLMProvider | None = None


def get_provider() -> LLMProvider:
    global _provider
    if _provider is None:
        _provider = AnthropicProvider()
    return _provider


def set_provider(provider: LLMProvider | None) -> None:
    """Para tests: reemplaza el proveedor (None vuelve al real)."""
    global _provider
    _provider = provider


def is_configured() -> bool:
    return _provider is not None or bool(get_settings().anthropic_api_key)
