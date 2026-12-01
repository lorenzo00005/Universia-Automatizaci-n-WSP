"""Herramientas de aprobaciones: pedir el OK del dueño y decidir pendientes."""

from typing import Literal

from pydantic import Field

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.domains.approvals import service as approvals
from app.domains.permissions.catalog import Perm
from app.models.agent import ApprovalStatus

Kind = Literal["precio", "descuento", "gasto", "publicacion", "envio_masivo", "otro"]


class SolicitarIn(ToolInput):
    tipo: Kind = Field(description="Qué se está pidiendo aprobar.")
    resumen: str = Field(description="Una línea clara para el dueño. Ej.: «Juan pide 15 % off».")
    detalle: str = Field(default="", description="Contexto útil para decidir (opcional).")


async def solicitar_aprobacion(ctx: ToolContext, data: SolicitarIn) -> str:
    if ctx.audience == "interno" and Perm.APROBACIONES_DECIDIR in ctx.permissions:
        raise ToolError(
            "Quien te escribe puede decidir esto por su cuenta: no hace falta pedir aprobación."
        )
    if ctx.contact is not None:
        requester = f"cliente {ctx.contact.name or ''} ({ctx.contact.phone})".replace("  ", " ")
    elif ctx.user is not None:
        requester = ctx.user.name or ctx.user.phone or "alguien del equipo"
    else:
        requester = ""
    approval = await approvals.request_approval(
        ctx.session,
        tenant_id=ctx.tenant_id,
        channel_kind=ctx.channel.kind,
        kind=data.tipo,
        summary=data.resumen.strip(),
        detail=data.detalle.strip(),
        tool_input={"tipo": data.tipo},
        conversation_id=ctx.conversation.id,
        requested_by_user_id=ctx.user.id if ctx.user else None,
        requester_label=requester,
    )
    ctx.approval_ids.append(approval.id)
    return (
        f"Pedido enviado al dueño (ref. {approvals.short_id(approval.id)}). Avisá que lo estás "
        "consultando y que vas a volver a escribir apenas tengas respuesta. No prometas nada "
        "hasta que llegue la decisión."
    )


class ListarIn(ToolInput):
    pass


async def ver_aprobaciones_pendientes(ctx: ToolContext, _: ListarIn) -> str:
    items = await approvals.pending(ctx.session, ctx.tenant_id)
    if not items:
        return "No hay aprobaciones pendientes."
    return "\n".join(
        f"- ref. {approvals.short_id(a.id)} · {approvals.KINDS.get(a.kind, a.kind)} · {a.summary}"
        + (" (esperando tu versión editada)" if a.status == ApprovalStatus.EDITING else "")
        for a in items
    )


class DecidirIn(ToolInput):
    referencia: str = Field(description="La ref. de 8 caracteres de la solicitud.")
    decision: Literal["aprobar", "rechazar", "aprobar_con_cambios"]
    cambios: str = Field(
        default="", description="Sólo para aprobar_con_cambios: cómo tiene que quedar."
    )


async def decidir_aprobacion(ctx: ToolContext, data: DecidirIn) -> str:
    if ctx.user is None:
        raise ToolError("Sólo alguien del equipo puede decidir.")
    approval = await approvals.find(ctx.session, ctx.tenant_id, data.referencia)
    if approval is None:
        raise ToolError("No encontré una solicitud abierta con esa referencia.")
    if data.decision == "aprobar_con_cambios" and not data.cambios.strip():
        raise ToolError("Falta el texto con los cambios.")
    status = {
        "aprobar": ApprovalStatus.APPROVED,
        "rechazar": ApprovalStatus.REJECTED,
        "aprobar_con_cambios": ApprovalStatus.EDITED,
    }[data.decision]
    try:
        await approvals.decide(
            ctx.session,
            approval,
            user=ctx.user,
            permissions=ctx.permissions,
            decision=status,
            edited_text=data.cambios.strip(),
            queue=ctx.queue,
        )
    except approvals.ApprovalError as exc:
        raise ToolError(str(exc)) from exc
    follow = " Se le avisa al cliente automáticamente." if approval.conversation_id else ""
    return f"Listo: {approval.summary} → {status}.{follow}"


TOOLS = [
    Tool(
        name="solicitar_aprobacion",
        description=(
            "Pide el OK del dueño antes de comprometer algo sensible: un precio que no está "
            "cargado, un descuento, un gasto, una publicación o un envío masivo. Usala cada "
            "vez que te pidan algo de eso; nunca lo acuerdes por tu cuenta. Después de "
            "usarla, avisá que lo estás consultando."
        ),
        input_model=SolicitarIn,
        handler=solicitar_aprobacion,
        audiences=frozenset({"interno", "cliente"}),
    ),
    Tool(
        name="ver_aprobaciones_pendientes",
        description="Lista las solicitudes que esperan una decisión del dueño.",
        input_model=ListarIn,
        handler=ver_aprobaciones_pendientes,
        audiences=frozenset({"interno"}),
        permission=Perm.APROBACIONES_DECIDIR,
        feature="asistente.personal",
    ),
    Tool(
        name="decidir_aprobacion",
        description=(
            "Aprueba, rechaza o aprueba con cambios una solicitud pendiente. Usala sólo cuando "
            "quien te escribe lo pide explícitamente para una referencia concreta; si hay "
            "dudas sobre cuál, primero listá las pendientes y preguntá."
        ),
        input_model=DecidirIn,
        handler=decidir_aprobacion,
        audiences=frozenset({"interno"}),
        permission=Perm.APROBACIONES_DECIDIR,
        feature="asistente.personal",
    ),
]
