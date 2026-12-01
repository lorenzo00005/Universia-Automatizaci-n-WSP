"""Puesta en marcha del negocio y modo entrenamiento."""

from pydantic import Field

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.domains.audit.service import record
from app.domains.permissions.catalog import Perm
from app.models.tenancy import TenantStatus


class TerminarIn(ToolInput):
    pass


async def terminar_configuracion(ctx: ToolContext, _: TerminarIn) -> str:
    if ctx.tenant.status != TenantStatus.ONBOARDING:
        raise ToolError("El negocio ya estaba configurado.")
    missing = [
        k for k in ("horarios", "servicios_y_precios") if not (ctx.tenant.profile or {}).get(k)
    ]
    if missing:
        raise ToolError(f"Antes de terminar faltan estos datos: {', '.join(missing)}.")
    ctx.tenant.status = TenantStatus.ACTIVE
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="negocio.configurado",
    )
    mode = "activado" if ctx.tenant.training_mode else "desactivado"
    return f"Configuración terminada. El modo entrenamiento quedó {mode}."


class EntrenamientoIn(ToolInput):
    activar: bool = Field(description="true para revisar cada respuesta antes de que salga.")


async def modo_entrenamiento(ctx: ToolContext, data: EntrenamientoIn) -> str:
    ctx.tenant.training_mode = data.activar
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="negocio.modo_entrenamiento",
        input={"activo": data.activar},
    )
    if data.activar:
        return "Modo entrenamiento activado: te muestro cada respuesta antes de mandarla."
    return "Modo entrenamiento desactivado: respondo a los clientes directamente."


TOOLS = [
    Tool(
        name="terminar_configuracion",
        description=(
            "Marca el negocio como configurado cuando ya están los datos principales. Usala "
            "sólo durante la puesta en marcha."
        ),
        input_model=TerminarIn,
        handler=terminar_configuracion,
        audiences=frozenset({"interno"}),
        permission=Perm.EQUIPO_GESTIONAR,
        feature="asistente.personal",
    ),
    Tool(
        name="modo_entrenamiento",
        description=(
            "Activa o desactiva el modo entrenamiento (revisar cada respuesta a clientes antes "
            "de mandarla). Usala sólo si el dueño lo pide."
        ),
        input_model=EntrenamientoIn,
        handler=modo_entrenamiento,
        audiences=frozenset({"interno"}),
        permission=Perm.EQUIPO_GESTIONAR,
        feature="asistente.personal",
    ),
]
