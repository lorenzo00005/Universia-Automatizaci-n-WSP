"""Genera la respuesta a un mensaje entrante.

En este PR es una respuesta fija para probar el circuito completo. En el próximo PR la
reemplaza el agente con Claude (tool use, guardrails y aprobaciones).
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.base import OutboundMessage
from app.models import Channel, Conversation, Message
from app.models.channels import ChannelPurpose

PLACEHOLDER_INTERNAL = (
    "¡Hola! Recibí tu mensaje. Todavía me estoy terminando de configurar: "
    "en unos días ya voy a poder ayudarte con la agenda, los gastos y los clientes."
)
PLACEHOLDER_BUSINESS = "¡Hola! Gracias por escribirnos. En breve te respondemos por acá."


async def respond(
    session: AsyncSession, conv: Conversation, message: Message
) -> OutboundMessage | None:
    channel = await session.get(Channel, conv.channel_id)
    internal = channel is not None and channel.purpose == ChannelPurpose.INTERNAL
    return OutboundMessage(to="", text=PLACEHOLDER_INTERNAL if internal else PLACEHOLDER_BUSINESS)
