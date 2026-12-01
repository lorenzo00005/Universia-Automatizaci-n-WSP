"""Jobs del worker para mensajería."""

import uuid
from typing import Any

import structlog

from app.core.db import scoped_session
from app.domains.messaging import responder
from app.domains.messaging.service import OutsideServiceWindowError, send
from app.models import Conversation, Message
from app.models.conversations import ConversationStatus

log = structlog.get_logger()


async def process_message(ctx: dict[str, Any], tenant_id: str, message_id: str) -> str:
    """Procesa un mensaje entrante y responde si la conversación la atiende el bot."""
    async with scoped_session(tenant_id=uuid.UUID(tenant_id)) as session:
        message = await session.get(Message, uuid.UUID(message_id))
        if message is None:
            return "missing"
        conv = await session.get(Conversation, message.conversation_id)
        if conv is None or conv.status != ConversationStatus.BOT:
            return "skipped"
        reply = await responder.respond(session, conv, message)
        if reply is None:
            return "no_reply"
        try:
            await send(session, conv, reply)
        except OutsideServiceWindowError:
            log.warning("outside_service_window", conversation_id=str(conv.id))
            return "outside_window"
    return "replied"
