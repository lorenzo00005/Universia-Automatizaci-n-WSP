"""Conversaciones del negocio: listado, mensajes, handoff humano y plantillas."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import Select, or_, select

from app.channels.base import OutboundMessage
from app.core.deps import SessionDep, TenantAccess, require_permission
from app.domains.audit.service import record
from app.domains.messaging.service import (
    OutsideServiceWindowError,
    release,
    send,
    take_over,
)
from app.domains.permissions.catalog import Perm
from app.models import Channel, Contact, Conversation, Message, MessageTemplate, User
from app.models.channels import ChannelPurpose
from app.models.conversations import ConversationStatus

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["conversaciones"])

Member = Annotated[TenantAccess, Depends(require_permission())]
Handler = Annotated[TenantAccess, Depends(require_permission(Perm.CONVERSACIONES_TOMAR))]
TemplateAdmin = Annotated[TenantAccess, Depends(require_permission(Perm.PLANTILLAS_GESTIONAR))]


class ConversationOut(BaseModel):
    id: uuid.UUID
    purpose: str
    channel_kind: str
    status: str
    title: str
    phone: str | None
    last_message_at: datetime | None
    window_open_until: datetime | None
    user_id: uuid.UUID | None = None  # en la línea interna: con quién es la charla


class MessageOut(BaseModel):
    id: uuid.UUID
    direction: str
    sender: str
    kind: str
    body: str
    payload: dict[str, object]
    status: str
    created_at: datetime


class HumanReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4096)


class TemplateIn(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9_]{1,120}$")
    language: str = "es_AR"
    category: str = Field(pattern=r"^(utility|marketing|authentication)$")
    body: str = Field(min_length=1, max_length=1024)


class TemplateOut(BaseModel):
    id: uuid.UUID
    name: str
    language: str
    category: str
    status: str
    body: str


ConvQuery = Select[Conversation, Channel]


def _visible(query: ConvQuery, access: TenantAccess) -> ConvQuery:
    """Un empleado ve sus propias charlas con el asistente y, si puede atender, las de
    clientes. Dueño y admin (auditoría) ven todo."""
    if Perm.AUDITORIA_VER in access.permissions:
        return query
    conditions = [Conversation.user_id == access.user.id]
    if Perm.CONVERSACIONES_TOMAR in access.permissions:
        conditions.append(Channel.purpose == ChannelPurpose.BUSINESS)
    return query.where(or_(*conditions))


async def _get_visible(
    session: SessionDep, access: TenantAccess, conversation_id: uuid.UUID
) -> tuple[Conversation, Channel]:
    query = _visible(
        select(Conversation, Channel)
        .join(Channel, Channel.id == Conversation.channel_id)
        .where(Conversation.id == conversation_id),
        access,
    )
    row = (await session.execute(query)).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No encontramos esa conversación.")
    return row[0], row[1]


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(access: Member, session: SessionDep) -> list[ConversationOut]:
    query = _visible(
        select(Conversation, Channel)
        .join(Channel, Channel.id == Conversation.channel_id)
        .order_by(Conversation.last_message_at.desc().nulls_last())
        .limit(100),
        access,
    )
    out: list[ConversationOut] = []
    for conv, channel in (await session.execute(query)).all():
        title, phone = "", None
        contact = await session.get(Contact, conv.contact_id) if conv.contact_id else None
        user = await session.get(User, conv.user_id) if conv.user_id else None
        if contact is not None:
            title, phone = contact.name or contact.phone or "Cliente", contact.phone
        elif user is not None:
            title, phone = user.name or user.email or "Equipo", user.phone
        out.append(
            ConversationOut(
                id=conv.id,
                user_id=conv.user_id,
                purpose=channel.purpose,
                channel_kind=channel.kind,
                status=conv.status,
                title=title,
                phone=phone,
                last_message_at=conv.last_message_at,
                window_open_until=conv.service_window_ends_at,
            )
        )
    return out


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(
    conversation_id: uuid.UUID, access: Member, session: SessionDep
) -> list[MessageOut]:
    conv, _ = await _get_visible(session, access, conversation_id)
    rows = (
        await session.execute(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at, Message.direction)
            .limit(500)
        )
    ).scalars()
    return [
        MessageOut(
            id=m.id,
            direction=m.direction,
            sender=m.sender,
            kind=m.kind,
            body=m.body,
            payload=m.payload,
            status=m.status,
            created_at=m.created_at,
        )
        for m in rows
    ]


async def _business_conv(
    session: SessionDep, access: TenantAccess, conversation_id: uuid.UUID
) -> Conversation:
    conv, channel = await _get_visible(session, access, conversation_id)
    if channel.purpose != ChannelPurpose.BUSINESS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Sólo se pueden tomar charlas con clientes."
        )
    return conv


@router.post("/conversations/{conversation_id}/takeover")
async def takeover(
    conversation_id: uuid.UUID, access: Handler, session: SessionDep
) -> dict[str, str]:
    conv = await _business_conv(session, access, conversation_id)
    await take_over(conv, access.user.id)
    await record(
        session,
        tenant_id=access.tenant_id,
        actor_type="user",
        actor_user_id=access.user.id,
        action="conversation.takeover",
        input={"conversation_id": str(conv.id)},
    )
    return {"status": conv.status}


@router.post("/conversations/{conversation_id}/release")
async def release_conversation(
    conversation_id: uuid.UUID, access: Handler, session: SessionDep
) -> dict[str, str]:
    conv = await _business_conv(session, access, conversation_id)
    await release(conv)
    await record(
        session,
        tenant_id=access.tenant_id,
        actor_type="user",
        actor_user_id=access.user.id,
        action="conversation.release",
        input={"conversation_id": str(conv.id)},
    )
    return {"status": conv.status}


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageOut,
    status_code=status.HTTP_201_CREATED,
)
async def human_reply(
    conversation_id: uuid.UUID, body: HumanReplyIn, access: Handler, session: SessionDep
) -> MessageOut:
    conv = await _business_conv(session, access, conversation_id)
    if conv.status != ConversationStatus.HUMAN:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Primero tomá la conversación para responder vos."
        )
    try:
        msg = await send(
            session,
            conv,
            OutboundMessage(to="", text=body.text),
            sender="user",
            sent_by_user_id=access.user.id,
        )
    except OutsideServiceWindowError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Pasaron más de 24 h desde el último mensaje del cliente: sólo se puede "
            "escribir con una plantilla aprobada.",
        ) from exc
    return MessageOut(
        id=msg.id,
        direction=msg.direction,
        sender=msg.sender,
        kind=msg.kind,
        body=msg.body,
        payload=msg.payload,
        status=msg.status,
        created_at=msg.created_at,
    )


def _template_out(t: MessageTemplate) -> TemplateOut:
    body = ""
    for comp in t.components:
        if comp.get("type") == "BODY":
            body = str(comp.get("text", ""))
    return TemplateOut(
        id=t.id, name=t.name, language=t.language, category=t.category, status=t.status, body=body
    )


@router.get("/templates", response_model=list[TemplateOut])
async def list_templates(access: TemplateAdmin, session: SessionDep) -> list[TemplateOut]:
    rows = (await session.execute(select(MessageTemplate).order_by(MessageTemplate.name))).scalars()
    return [_template_out(t) for t in rows]


@router.post("/templates", response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
async def create_template(
    body: TemplateIn, access: TemplateAdmin, session: SessionDep
) -> TemplateOut:
    exists = await session.execute(
        select(MessageTemplate.id).where(
            MessageTemplate.name == body.name, MessageTemplate.language == body.language
        )
    )
    if exists.first():
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una plantilla con ese nombre.")
    template = MessageTemplate(
        tenant_id=access.tenant_id,
        name=body.name,
        language=body.language,
        category=body.category,
        status="draft",  # se envía a Meta para aprobación cuando el canal real esté conectado
        components=[{"type": "BODY", "text": body.body}],
    )
    session.add(template)
    await session.flush()
    return _template_out(template)
