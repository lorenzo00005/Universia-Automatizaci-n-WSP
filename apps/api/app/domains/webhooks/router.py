"""Webhook único de WhatsApp Cloud API. Responde rápido y deja lo lento al worker."""

import json

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse

from app.channels.base import InboundMessage
from app.channels.whatsapp import parse_webhook, verify_signature
from app.core.config import get_settings
from app.core.db import scoped_session
from app.core.queue import JobQueue, get_queue
from app.domains.messaging.service import (
    UnknownSenderError,
    apply_status,
    get_or_create_channel,
    ingest,
    resolve_internal_tenant,
    route_business_channel,
)
from app.models import Channel
from app.models.channels import ChannelPurpose

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
log = structlog.get_logger()


@router.get("/whatsapp", response_class=PlainTextResponse)
async def verify(
    mode: str = Query(alias="hub.mode"),
    token: str = Query(alias="hub.verify_token"),
    challenge: str = Query(alias="hub.challenge"),
) -> str:
    settings = get_settings()
    if mode == "subscribe" and settings.meta_verify_token and token == settings.meta_verify_token:
        return challenge
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Token de verificación inválido.")


async def handle_inbound(inbound: InboundMessage, queue: JobQueue) -> None:
    settings = get_settings()
    pnid = inbound.channel_external_id
    internal = bool(settings.whatsapp_internal_phone_number_id) and (
        pnid == settings.whatsapp_internal_phone_number_id
    )
    async with scoped_session() as session:
        if internal:
            resolved = await resolve_internal_tenant(session, inbound.from_phone)
            if resolved is None:
                log.info("internal_unknown_sender", phone=inbound.from_phone)
                return
            user, tenant_id = resolved
            inbound.sender_user_id = user.id
            channel_id = None
        else:
            route = await route_business_channel(session, "whatsapp", pnid)
            if route is None:
                log.info("unrouted_message", phone_number_id=pnid)
                return
            tenant_id, channel_id = route.tenant_id, route.channel_id

    async with scoped_session(tenant_id=tenant_id) as session:
        if channel_id is None:
            channel = await get_or_create_channel(
                session, tenant_id, "whatsapp", ChannelPurpose.INTERNAL, pnid
            )
        else:
            found = await session.get(Channel, channel_id)
            if found is None:
                return
            channel = found
        try:
            result = await ingest(session, channel, inbound, queue)
        except UnknownSenderError:
            log.info("unknown_sender", tenant_id=str(tenant_id))
            return
    log.info(
        "message_ingested",
        tenant_id=str(tenant_id),
        duplicate=result.duplicate,
        enqueued=result.enqueued,
    )


async def handle_status(status_update: dict[str, object]) -> None:
    async with scoped_session() as session:
        route = await route_business_channel(
            session, "whatsapp", str(status_update.get("phone_number_id", ""))
        )
    if route is None:
        return
    async with scoped_session(tenant_id=route.tenant_id) as session:
        await apply_status(session, status_update)


@router.post("/whatsapp")
async def receive(request: Request, queue: JobQueue = Depends(get_queue)) -> dict[str, bool]:
    body = await request.body()
    if not verify_signature(
        get_settings().meta_app_secret, body, request.headers.get("X-Hub-Signature-256")
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Firma inválida.")
    messages, statuses = parse_webhook(json.loads(body))
    for inbound in messages:
        await handle_inbound(inbound, queue)
    for status_update in statuses:
        await handle_status(status_update)
    return {"ok": True}
