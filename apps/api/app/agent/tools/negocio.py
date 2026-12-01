"""Información del negocio: la consultan todos, la actualiza el equipo con permiso."""

import json
from typing import Literal

from pydantic import Field

from app.agent.tools.base import Tool, ToolContext, ToolInput
from app.domains.audit.service import record
from app.domains.permissions.catalog import Perm

PROFILE_FIELDS = (
    "rubro",
    "horarios",
    "direccion",
    "servicios_y_precios",
    "medios_de_pago",
    "politicas",
    "preguntas_frecuentes",
    "tono",
    "otros",
)
ProfileField = Literal[
    "rubro",
    "horarios",
    "direccion",
    "servicios_y_precios",
    "medios_de_pago",
    "politicas",
    "preguntas_frecuentes",
    "tono",
    "otros",
]


class InfoIn(ToolInput):
    pass


async def info_negocio(ctx: ToolContext, _: InfoIn) -> str:
    profile = {k: v for k, v in (ctx.tenant.profile or {}).items() if v}
    if not profile:
        return "Todavía no hay información cargada del negocio."
    return json.dumps({"negocio": ctx.tenant.name, **profile}, ensure_ascii=False, sort_keys=True)


class ActualizarIn(ToolInput):
    campo: ProfileField = Field(description="Qué dato del negocio cambiar.")
    valor: str = Field(description="Valor nuevo completo (reemplaza al anterior).")


async def actualizar_info_negocio(ctx: ToolContext, data: ActualizarIn) -> str:
    profile = dict(ctx.tenant.profile or {})
    before = profile.get(data.campo)
    profile[data.campo] = data.valor.strip()
    ctx.tenant.profile = profile
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="negocio.actualizar",
        tool="actualizar_info_negocio",
        input={"campo": data.campo, "antes": before, "despues": data.valor},
    )
    return f"Actualizado «{data.campo}»."


TOOLS = [
    Tool(
        name="info_negocio",
        description=(
            "Devuelve la información cargada del negocio: rubro, horarios, dirección, "
            "servicios y precios, medios de pago, políticas y preguntas frecuentes. "
            "Usala SIEMPRE antes de responder sobre horarios, precios, servicios, pagos o "
            "políticas; no inventes nada que no esté acá."
        ),
        input_model=InfoIn,
        handler=info_negocio,
        audiences=frozenset({"interno", "cliente"}),
    ),
    Tool(
        name="actualizar_info_negocio",
        description=(
            "Cambia un dato del perfil del negocio (horarios, precios, dirección, etc.). "
            "Usala cuando alguien del equipo te pida actualizar esa información. Pasá el "
            "valor completo: reemplaza al anterior, así que si sólo cambia una parte, "
            "consultá primero info_negocio y armá el texto entero."
        ),
        input_model=ActualizarIn,
        handler=actualizar_info_negocio,
        audiences=frozenset({"interno"}),
        permission=Perm.CONOCIMIENTO_GESTIONAR,
        feature="asistente.personal",
    ),
]
