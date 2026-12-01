"""Avisos al equipo del negocio por la línea interna (aprobaciones, derivaciones, alertas)."""

import uuid

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.base import Button, OutboundMessage
from app.core.config import get_settings
from app.domains.messaging.service import (
    OutsideServiceWindowError,
    get_or_create_channel,
    open_conversation,
    send,
)
from app.domains.permissions.service import effective_permissions
from app.models import Channel, Membership, User
from app.models.channels import ChannelPurpose

log = structlog.get_logger()

# Plantilla aprobada en Meta para escribirle al equipo fuera de la ventana de 24 h.
TEAM_TEMPLATE = "aviso_equipo"


def internal_external_id(kind: str) -> str | None:
    """Id de la línea interna para un tipo de canal (simulador o WhatsApp real)."""
    if kind == "simulator":
        return f"sim-{ChannelPurpose.INTERNAL}"
    return get_settings().whatsapp_internal_phone_number_id or None


async def internal_channel(
    session: AsyncSession, tenant_id: uuid.UUID, kind: str
) -> Channel | None:
    external_id = internal_external_id(kind)
    if external_id is None:
        return None
    return await get_or_create_channel(
        session, tenant_id, kind, ChannelPurpose.INTERNAL, external_id
    )


async def members_with(
    session: AsyncSession, tenant_id: uuid.UUID, permission: str, *, require_phone: bool = True
) -> list[User]:
    """Miembros del negocio con un permiso efectivo (y teléfono, para WhatsApp real)."""
    query = (
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == tenant_id, User.is_active.is_(True))
        .order_by(Membership.created_at)
    )
    if require_phone:
        query = query.where(User.phone.is_not(None))
    rows = (await session.execute(query)).all()
    return [
        user
        for membership, user in rows
        if permission in await effective_permissions(session, membership)
    ]


async def notify_team(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    kind: str,
    permission: str,
    text: str,
    buttons: list[Button] | None = None,
) -> int:
    """Manda un aviso a cada miembro con el permiso. Devuelve a cuántos les llegó."""
    channel = await internal_channel(session, tenant_id, kind)
    if channel is None:
        log.warning("team_notify_no_internal_line", tenant_id=str(tenant_id))
        return 0
    sent = 0
    members = await members_with(session, tenant_id, permission, require_phone=kind != "simulator")
    for user in members:
        conv = await open_conversation(session, channel, contact_id=None, user_id=user.id)
        msg = OutboundMessage(to=user.phone or "", text=text, buttons=list(buttons or []))
        try:
            await send(session, conv, msg, sender="system")
        except OutsideServiceWindowError:
            await send(
                session,
                conv,
                OutboundMessage(
                    to=user.phone or "", template_name=TEAM_TEMPLATE, template_params=[text[:900]]
                ),
                sender="system",
            )
        sent += 1
    return sent
