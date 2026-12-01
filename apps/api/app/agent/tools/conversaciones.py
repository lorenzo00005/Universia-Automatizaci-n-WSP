"""Derivar a una persona, ver conversaciones derivadas y escribirle a un cliente."""

from pydantic import Field
from sqlalchemy import select

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.channels.base import OutboundMessage
from app.domains.audit.service import record
from app.domains.messaging.service import OutsideServiceWindowError, send
from app.domains.messaging.team import notify_team
from app.domains.permissions.catalog import Perm
from app.models import Channel, Contact, Conversation, Message
from app.models.channels import ChannelPurpose
from app.models.conversations import ConversationStatus


async def hand_off(ctx: ToolContext, reason: str) -> None:
    """Pasa la conversación a una persona y avisa al equipo. Idempotente por turno."""
    if ctx.handed_off:
        return
    ctx.conversation.status = ConversationStatus.HUMAN
    ctx.conversation.handled_by_user_id = None
    ctx.handed_off = True
    who = ""
    if ctx.contact is not None:
        phone = ctx.contact.phone or ""
        who = f"{ctx.contact.name} ({phone})" if ctx.contact.name else phone
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="agent",
        action="conversacion.derivada",
        input={"conversation_id": str(ctx.conversation.id), "motivo": reason},
    )
    await notify_team(
        ctx.session,
        ctx.tenant_id,
        kind=ctx.channel.kind,
        permission=Perm.CONVERSACIONES_TOMAR,
        text=(
            f"🙋 {who or 'Un cliente'} necesita que le responda una persona.\n"
            f"Motivo: {reason}\n"
            "Respondele desde el panel (Conversaciones) o pedime que le escriba algo."
        ),
    )


class DerivarIn(ToolInput):
    motivo: str = Field(description="Por qué hace falta una persona, en una línea.")


async def derivar_a_humano(ctx: ToolContext, data: DerivarIn) -> str:
    await hand_off(ctx, data.motivo.strip() or "Lo pidió el cliente.")
    return (
        "Listo, avisé al equipo y dejé de atender esta conversación. Decile al cliente que "
        "en breve le responde una persona por este mismo chat."
    )


class PendientesIn(ToolInput):
    pass


async def ver_conversaciones_derivadas(ctx: ToolContext, _: PendientesIn) -> str:
    rows = (
        await ctx.session.execute(
            select(Conversation, Contact)
            .join(Contact, Contact.id == Conversation.contact_id)
            .where(
                Conversation.tenant_id == ctx.tenant_id,
                Conversation.status == ConversationStatus.HUMAN,
            )
            .order_by(Conversation.last_message_at.desc().nulls_last())
            .limit(10)
        )
    ).all()
    if not rows:
        return "No hay conversaciones derivadas a una persona."
    lines = []
    for conv, contact in rows:
        last = (
            await ctx.session.execute(
                select(Message.body)
                .where(Message.conversation_id == conv.id, Message.direction == "in")
                .order_by(Message.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        taken = " (ya la tomó alguien)" if conv.handled_by_user_id else ""
        lines.append(f"- {contact.name or 'Sin nombre'} {contact.phone}{taken}: «{last or ''}»")
    return "\n".join(lines)


class EscribirIn(ToolInput):
    telefono: str = Field(description="Teléfono del cliente, como figura en la conversación.")
    texto: str = Field(description="Mensaje exacto a enviar, tal como lo pidió el equipo.")


async def escribir_a_cliente(ctx: ToolContext, data: EscribirIn) -> str:
    phone = "+" + "".join(c for c in data.telefono if c.isdigit())
    row = (
        await ctx.session.execute(
            select(Conversation)
            .join(Contact, Contact.id == Conversation.contact_id)
            .join(Channel, Channel.id == Conversation.channel_id)
            .where(
                Conversation.tenant_id == ctx.tenant_id,
                Contact.phone == phone,
                Channel.purpose == ChannelPurpose.BUSINESS,
                Conversation.status != ConversationStatus.CLOSED,
            )
            .order_by(Conversation.last_message_at.desc().nulls_last())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        raise ToolError("No encontré una conversación abierta con ese teléfono.")
    try:
        await send(
            ctx.session,
            row,
            OutboundMessage(to=phone, text=data.texto.strip()),
            sender="user",
            sent_by_user_id=ctx.user.id if ctx.user else None,
        )
    except OutsideServiceWindowError as exc:
        raise ToolError(
            "Pasaron más de 24 h desde el último mensaje del cliente: WhatsApp sólo deja "
            "mandar plantillas aprobadas. Se puede hacer desde el panel."
        ) from exc
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="conversacion.mensaje_equipo",
        tool="escribir_a_cliente",
        input={"telefono": phone, "texto": data.texto},
    )
    return "Mensaje enviado."


TOOLS = [
    Tool(
        name="derivar_a_humano",
        description=(
            "Pasa la conversación a una persona del equipo y deja de responder vos. Usala si "
            "el cliente pide hablar con una persona, está enojado o hace un reclamo, o si no "
            "podés resolver lo que necesita con la información disponible."
        ),
        input_model=DerivarIn,
        handler=derivar_a_humano,
        audiences=frozenset({"cliente"}),
        feature="whatsapp.atencion",
    ),
    Tool(
        name="ver_conversaciones_derivadas",
        description=(
            "Lista los clientes que esperan respuesta de una persona (conversaciones "
            "derivadas). Usala cuando pregunten quién está esperando o qué quedó pendiente."
        ),
        input_model=PendientesIn,
        handler=ver_conversaciones_derivadas,
        audiences=frozenset({"interno"}),
        permission=Perm.CONVERSACIONES_TOMAR,
        feature="asistente.personal",
    ),
    Tool(
        name="escribir_a_cliente",
        description=(
            "Envía un mensaje a un cliente por la línea del negocio, en nombre del equipo. "
            "Usala sólo cuando alguien del equipo te pide explícitamente que le escribas a un "
            "cliente concreto; mandá el texto tal como lo pidió (podés corregir la ortografía)."
        ),
        input_model=EscribirIn,
        handler=escribir_a_cliente,
        audiences=frozenset({"interno"}),
        permission=Perm.CONVERSACIONES_TOMAR,
        feature="asistente.personal",
    ),
]
