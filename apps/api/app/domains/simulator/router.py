"""Simulador de WhatsApp: prueba el circuito completo sin Meta.

Modo "interno": escribís vos como miembro del equipo a la línea del asistente.
Modo "cliente": escribís como un cliente a la línea del negocio.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.channels.base import InboundMessage
from app.core.deps import SessionDep, TenantAccess, require_permission
from app.core.queue import JobQueue, get_queue
from app.domains.messaging.service import get_or_create_channel, ingest
from app.domains.permissions.catalog import Perm
from app.models.channels import ChannelPurpose

router = APIRouter(prefix="/tenants/{tenant_id}/simulator", tags=["simulador"])

Member = Annotated[TenantAccess, Depends(require_permission())]


class SimulatedIn(BaseModel):
    mode: Literal["interno", "cliente"]
    text: str = Field(default="", max_length=4096)
    phone: str = Field(default="+5491100000000", pattern=r"^\+?\d{6,15}$")
    name: str = ""
    reply_id: str | None = None


class SimulatedOut(BaseModel):
    conversation_id: uuid.UUID
    message_id: uuid.UUID | None
    enqueued: bool


@router.post("/messages", response_model=SimulatedOut, status_code=status.HTTP_201_CREATED)
async def simulate(
    body: SimulatedIn,
    access: Member,
    session: SessionDep,
    queue: JobQueue = Depends(get_queue),
) -> SimulatedOut:
    if not body.text and not body.reply_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Escribí algo.")
    internal = body.mode == "interno"
    if not internal and Perm.CONVERSACIONES_TOMAR not in access.permissions:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No tenés permiso para esto.")
    purpose = ChannelPurpose.INTERNAL if internal else ChannelPurpose.BUSINESS
    channel = await get_or_create_channel(
        session, access.tenant_id, "simulator", purpose, f"sim-{purpose}"
    )
    phone = "+" + body.phone.lstrip("+")
    inbound = InboundMessage(
        channel_kind="simulator",
        channel_external_id=channel.external_id,
        external_id=f"sim-in-{uuid.uuid4().hex}",
        from_phone=(access.user.phone or phone) if internal else phone,
        from_name=access.user.name if internal else body.name,
        kind="interactive" if body.reply_id else "text",
        text=body.text,
        reply_id=body.reply_id,
        timestamp=datetime.now(UTC),
        sender_user_id=access.user.id if internal else None,
    )
    result = await ingest(session, channel, inbound, queue)
    return SimulatedOut(
        conversation_id=result.conversation_id,
        message_id=result.message_id,
        enqueued=result.enqueued,
    )
