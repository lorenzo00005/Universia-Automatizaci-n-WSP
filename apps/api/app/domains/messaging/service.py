"""Orquestación de mensajes: ingreso idempotente, conversaciones, ventana de 24 h y handoff.

El webhook (o el simulador) llama a `ingest` dentro del contexto del tenant. Si la
conversación la atiende el bot, se encola `process_message` para el worker.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.base import InboundMessage, OutboundMessage
from app.channels.registry import get_adapter
from app.core.queue import JobQueue
from app.models import Channel, Contact, Conversation, Membership, Message, UsageEvent, User
from app.models.channels import ChannelPurpose
from app.models.conversations import ConversationStatus

SERVICE_WINDOW = timedelta(hours=24)


class OutsideServiceWindowError(Exception):
    """Pasaron más de 24 h del último mensaje del usuario: sólo se pueden usar plantillas."""


class UnknownSenderError(Exception):
    """Mensaje a la línea interna de alguien que no es parte del equipo."""


@dataclass
class IngestResult:
    tenant_id: uuid.UUID
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None
    duplicate: bool
    enqueued: bool


@dataclass
class Route:
    tenant_id: uuid.UUID
    channel_id: uuid.UUID


async def route_business_channel(
    session: AsyncSession, kind: str, external_id: str
) -> Route | None:
    """phone_number_id → tenant. Usa una función SECURITY DEFINER porque todavía no hay
    contexto de tenant (RLS no dejaría ver el canal)."""
    row = (
        await session.execute(
            text("select tenant_id, channel_id from route_channel(:k, :e)"),
            {"k": kind, "e": external_id},
        )
    ).first()
    return Route(row.tenant_id, row.channel_id) if row else None


async def resolve_internal_tenant(
    session: AsyncSession, phone: str
) -> tuple[User, uuid.UUID] | None:
    """Línea interna compartida: identifica al usuario por teléfono y elige su negocio."""
    user = (
        await session.execute(select(User).where(User.phone == phone, User.is_active.is_(True)))
    ).scalar_one_or_none()
    if user is None:
        return None
    await session.execute(text("select set_config('app.user_id', :u, true)"), {"u": str(user.id)})
    tenant_ids = (
        (
            await session.execute(
                select(Membership.tenant_id)
                .where(Membership.user_id == user.id)
                .order_by(Membership.created_at)
            )
        )
        .scalars()
        .all()
    )
    if not tenant_ids:
        return None
    if user.active_tenant_id in tenant_ids:
        return user, user.active_tenant_id  # type: ignore[return-value]
    return user, tenant_ids[0]


async def get_or_create_channel(
    session: AsyncSession, tenant_id: uuid.UUID, kind: str, purpose: str, external_id: str
) -> Channel:
    channel = (
        await session.execute(
            select(Channel).where(
                Channel.tenant_id == tenant_id,
                Channel.kind == kind,
                Channel.external_id == external_id,
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        channel = Channel(tenant_id=tenant_id, kind=kind, purpose=purpose, external_id=external_id)
        session.add(channel)
        await session.flush()
    return channel


async def _contact_for(
    session: AsyncSession, tenant_id: uuid.UUID, phone: str, name: str
) -> Contact:
    contact = (
        await session.execute(
            select(Contact).where(Contact.tenant_id == tenant_id, Contact.phone == phone)
        )
    ).scalar_one_or_none()
    if contact is None:
        contact = Contact(tenant_id=tenant_id, phone=phone, name=name)
        session.add(contact)
        await session.flush()
    elif name and not contact.name:
        contact.name = name
    return contact


async def _member_by_phone(
    session: AsyncSession, tenant_id: uuid.UUID, phone: str
) -> uuid.UUID | None:
    return (
        await session.execute(
            select(User.id)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.tenant_id == tenant_id, User.phone == phone)
        )
    ).scalar_one_or_none()


async def open_conversation(
    session: AsyncSession,
    channel: Channel,
    *,
    contact_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
) -> Conversation:
    query = select(Conversation).where(
        Conversation.channel_id == channel.id,
        Conversation.status != ConversationStatus.CLOSED,
    )
    query = (
        query.where(Conversation.user_id == user_id)
        if user_id
        else query.where(Conversation.contact_id == contact_id)
    )
    conv = (
        await session.execute(query.order_by(Conversation.created_at.desc()).limit(1))
    ).scalar_one_or_none()
    if conv is None:
        conv = Conversation(
            tenant_id=channel.tenant_id,
            channel_id=channel.id,
            contact_id=contact_id,
            user_id=user_id,
        )
        session.add(conv)
        await session.flush()
    return conv


async def record_usage(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    metric: str,
    *,
    quantity: Decimal = Decimal(1),
    cost_usd: Decimal = Decimal(0),
    ref_id: uuid.UUID | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    session.add(
        UsageEvent(
            tenant_id=tenant_id,
            metric=metric,
            quantity=quantity,
            cost_usd=cost_usd,
            occurred_at=datetime.now(UTC),
            ref_id=ref_id,
            meta=meta or {},
        )
    )


async def ingest(
    session: AsyncSession, channel: Channel, inbound: InboundMessage, queue: JobQueue
) -> IngestResult:
    """Guarda el mensaje entrante (idempotente) y lo encola si atiende el bot."""
    tenant_id = channel.tenant_id
    user_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    if channel.purpose == ChannelPurpose.INTERNAL:
        user_id = inbound.sender_user_id or await _member_by_phone(
            session, tenant_id, inbound.from_phone
        )
        if user_id is None:
            raise UnknownSenderError(inbound.from_phone)
    else:
        contact = await _contact_for(session, tenant_id, inbound.from_phone, inbound.from_name)
        contact_id = contact.id

    conv = await open_conversation(session, channel, contact_id=contact_id, user_id=user_id)
    stmt = (
        insert(Message)
        .values(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            conversation_id=conv.id,
            external_id=inbound.external_id,
            direction="in",
            sender="user" if user_id else "contact",
            kind=inbound.kind,
            body=inbound.text,
            media_url=inbound.media_url,
            payload={
                "media_id": inbound.media_id,
                "media_mime": inbound.media_mime,
                "reply_id": inbound.reply_id,
                "location": inbound.location,
                "referral": inbound.referral,
            },
            status="received",
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "external_id"])
        .returning(Message.id)
    )
    message_id = (await session.execute(stmt)).scalar_one_or_none()
    if message_id is None:
        return IngestResult(tenant_id, conv.id, None, duplicate=True, enqueued=False)

    conv.last_message_at = inbound.timestamp
    conv.service_window_ends_at = inbound.timestamp + SERVICE_WINDOW
    await record_usage(session, tenant_id, "mensajes.entrantes", ref_id=message_id)

    enqueued = conv.status == ConversationStatus.BOT
    if enqueued:
        await session.flush()
        await queue.enqueue("process_message", tenant_id=str(tenant_id), message_id=str(message_id))
    return IngestResult(tenant_id, conv.id, message_id, duplicate=False, enqueued=enqueued)


def window_open(conv: Conversation, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    return conv.service_window_ends_at is not None and conv.service_window_ends_at > now


async def recipient_for(session: AsyncSession, conv: Conversation) -> str:
    if conv.user_id:
        user = await session.get(User, conv.user_id)
        return (user.phone if user else None) or ""
    contact = await session.get(Contact, conv.contact_id) if conv.contact_id else None
    return (contact.phone if contact else None) or ""


async def send(
    session: AsyncSession,
    conv: Conversation,
    msg: OutboundMessage,
    *,
    sender: str = "assistant",
    sent_by_user_id: uuid.UUID | None = None,
) -> Message:
    """Envía un mensaje por el canal de la conversación y lo guarda."""
    channel = await session.get(Channel, conv.channel_id)
    if channel is None:
        raise ValueError("Conversación sin canal.")
    if channel.kind == "whatsapp" and not msg.template_name and not window_open(conv):
        raise OutsideServiceWindowError()
    if not msg.to:
        msg.to = await recipient_for(session, conv)
    external_id = await get_adapter(channel.kind).send(
        external_id=channel.external_id, token=channel.access_token, msg=msg
    )
    message = Message(
        tenant_id=conv.tenant_id,
        conversation_id=conv.id,
        external_id=external_id,
        direction="out",
        sender=sender,
        kind=msg.kind,
        body=msg.text,
        payload={
            "buttons": [{"id": b.id, "title": b.title} for b in msg.buttons],
            "list_button": msg.list_button,
            "list_rows": [{"id": r.id, "title": r.title} for r in msg.list_rows],
            "template": msg.template_name,
            "template_params": msg.template_params,
            "sent_by_user_id": str(sent_by_user_id) if sent_by_user_id else None,
        },
        status="sent",
    )
    session.add(message)
    conv.last_message_at = datetime.now(UTC)
    await record_usage(session, conv.tenant_id, "mensajes.salientes")
    await session.flush()
    return message


async def take_over(conv: Conversation, user_id: uuid.UUID) -> None:
    conv.status = ConversationStatus.HUMAN
    conv.handled_by_user_id = user_id


async def release(conv: Conversation) -> None:
    conv.status = ConversationStatus.BOT
    conv.handled_by_user_id = None


async def apply_status(session: AsyncSession, status: dict[str, Any]) -> None:
    """Actualiza el estado (sent, delivered, read, failed) de un mensaje saliente."""
    msg = (
        await session.execute(select(Message).where(Message.external_id == status.get("id")))
    ).scalar_one_or_none()
    if msg is not None:
        msg.status = str(status.get("status", msg.status))
