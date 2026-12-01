"""Jobs del worker para mensajería: responder mensajes y retomar tras una aprobación."""

import uuid
from typing import Any

import structlog

from app.agent.orchestrator import TurnResult, run_turn
from app.channels.base import OutboundMessage
from app.core.db import scoped_session
from app.core.queue import JobQueue, get_queue
from app.domains.approvals.service import outcome_text
from app.domains.messaging.service import OutsideServiceWindowError, send
from app.models import Approval, Conversation, Message
from app.models.conversations import ConversationStatus

log = structlog.get_logger()


def _queue(ctx: dict[str, Any]) -> JobQueue:
    queue = ctx.get("queue")
    return queue if queue is not None else get_queue()


async def _deliver(session: Any, conv: Conversation, result: TurnResult) -> str:
    if not result.reply:
        return "no_reply"
    try:
        await send(session, conv, OutboundMessage(to="", text=result.reply))
    except OutsideServiceWindowError:
        log.warning("outside_service_window", conversation_id=str(conv.id))
        return "outside_window"
    return "replied"


async def process_message(ctx: dict[str, Any], tenant_id: str, message_id: str) -> str:
    """Procesa un mensaje entrante y responde si la conversación la atiende el bot."""
    async with scoped_session(tenant_id=uuid.UUID(tenant_id)) as session:
        message = await session.get(Message, uuid.UUID(message_id))
        if message is None:
            return "missing"
        conv = await session.get(Conversation, message.conversation_id)
        if conv is None or conv.status != ConversationStatus.BOT:
            return "skipped"
        result = await run_turn(session, conv, message=message, queue=_queue(ctx))
        message.status = "processed"
        return await _deliver(session, conv, result)


async def resume_after_approval(ctx: dict[str, Any], tenant_id: str, approval_id: str) -> str:
    """El dueño decidió: el agente le cuenta la decisión a quien lo pidió."""
    async with scoped_session(tenant_id=uuid.UUID(tenant_id)) as session:
        approval = await session.get(Approval, uuid.UUID(approval_id))
        if approval is None or approval.conversation_id is None:
            return "missing"
        conv = await session.get(Conversation, approval.conversation_id)
        if conv is None or conv.status != ConversationStatus.BOT:
            return "skipped"
        result = await run_turn(
            session,
            conv,
            message=None,
            queue=_queue(ctx),
            system_note=(
                f"{outcome_text(approval)} Escribile ahora a esta persona para contarle cómo "
                "sigue, de forma natural y sin mencionar procesos internos."
            ),
        )
        return await _deliver(session, conv, result)
