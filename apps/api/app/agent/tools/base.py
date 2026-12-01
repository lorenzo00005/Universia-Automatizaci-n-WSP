"""Contrato de las herramientas del agente.

Cada herramienta declara para quién está (equipo interno o clientes del negocio), qué permiso
necesita y qué feature del plan. El registro filtra con eso antes de mandarle la lista al
modelo, así el modelo nunca ve una herramienta que el usuario no puede usar. Además se vuelve
a chequear al ejecutar (por si el modelo inventa un nombre).
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.queue import JobQueue
from app.models import Channel, Contact, Conversation, Tenant, User

Audience = Literal["interno", "cliente"]


class ToolError(Exception):
    """Error que se le devuelve al modelo como resultado de la herramienta (is_error)."""


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass
class ToolContext:
    session: AsyncSession
    tenant: Tenant
    channel: Channel
    conversation: Conversation
    audience: Audience
    queue: JobQueue
    user: User | None = None  # quién escribe, si es del equipo
    contact: Contact | None = None  # quién escribe, si es cliente
    permissions: frozenset[str] = frozenset()
    plan: str | None = None
    # Efectos que el orquestador necesita saber al terminar el turno.
    handed_off: bool = False
    approval_ids: list[uuid.UUID] = field(default_factory=list)

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.tenant.id


Handler = Callable[[ToolContext, Any], Awaitable[str]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[ToolInput]
    handler: Handler
    audiences: frozenset[Audience]
    permission: str | None = None
    feature: str | None = None  # feature del plan requerida (plan_features)

    def definition(self) -> dict[str, Any]:
        schema = self.input_model.model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": schema,
            "strict": True,
        }

    def parse(self, raw: dict[str, Any]) -> ToolInput:
        try:
            return self.input_model.model_validate(raw)
        except ValidationError as exc:
            raise ToolError(f"Parámetros inválidos: {exc.errors(include_url=False)}") from exc
