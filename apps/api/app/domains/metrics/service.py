"""Métricas de uso de un negocio: mensajes, derivaciones, aprobaciones, turnos y costos."""

import re
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Appointment,
    Approval,
    AuditEvent,
    Channel,
    Conversation,
    Message,
    UsageEvent,
)
from app.models.channels import ChannelPurpose


class Count(BaseModel):
    label: str
    count: int


class TenantMetrics(BaseModel):
    days: int
    inbound: int
    outbound: int
    conversations: int
    handoffs: int
    approvals_pending: int
    approvals_approved: int
    approvals_rejected: int
    appointments: int
    llm_cost_usd: Decimal
    llm_tokens: int
    audio_minutes: Decimal
    intents: list[Count]
    repeated_questions: list[Count]


def normalize(text: str) -> str:
    text = re.sub(r"[^\w\sáéíóúñü]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


async def tenant_metrics(
    session: AsyncSession, tenant_id: uuid.UUID, days: int = 30
) -> TenantMetrics:
    since = datetime.now(UTC) - timedelta(days=days)

    async def count(query: object) -> int:
        return int((await session.execute(query)).scalar_one())  # type: ignore[call-overload]

    msg = (
        select(func.count())
        .select_from(Message)
        .where(Message.tenant_id == tenant_id, Message.created_at >= since)
    )
    inbound = await count(msg.where(Message.direction == "in"))
    outbound = await count(msg.where(Message.direction == "out"))
    conversations = await count(
        select(func.count())
        .select_from(Conversation)
        .where(Conversation.tenant_id == tenant_id, Conversation.created_at >= since)
    )
    handoffs = await count(
        select(func.count())
        .select_from(AuditEvent)
        .where(
            AuditEvent.tenant_id == tenant_id,
            AuditEvent.action == "conversacion.derivada",
            AuditEvent.created_at >= since,
        )
    )
    approvals = dict(
        (
            await session.execute(
                select(Approval.status, func.count())
                .where(Approval.tenant_id == tenant_id, Approval.created_at >= since)
                .group_by(Approval.status)
            )
        ).all()
    )
    appointments = await count(
        select(func.count())
        .select_from(Appointment)
        .where(Appointment.tenant_id == tenant_id, Appointment.created_at >= since)
    )
    usage = dict(
        (
            await session.execute(
                select(
                    UsageEvent.metric,
                    func.coalesce(func.sum(UsageEvent.cost_usd), 0),
                )
                .where(UsageEvent.tenant_id == tenant_id, UsageEvent.occurred_at >= since)
                .group_by(UsageEvent.metric)
            )
        ).all()
    )
    quantities = dict(
        (
            await session.execute(
                select(UsageEvent.metric, func.coalesce(func.sum(UsageEvent.quantity), 0))
                .where(UsageEvent.tenant_id == tenant_id, UsageEvent.occurred_at >= since)
                .group_by(UsageEvent.metric)
            )
        ).all()
    )

    # Mensajes de clientes: intención (la marca el ruteo) y preguntas que se repiten.
    customer_msgs = (
        await session.execute(
            select(Message.body, Message.payload)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(Channel, Channel.id == Conversation.channel_id)
            .where(
                Message.tenant_id == tenant_id,
                Message.direction == "in",
                Message.created_at >= since,
                Channel.purpose == ChannelPurpose.BUSINESS,
            )
            .limit(5000)
        )
    ).all()
    intents: Counter[str] = Counter()
    questions: Counter[str] = Counter()
    for body, payload in customer_msgs:
        if payload.get("intencion"):
            intents[str(payload["intencion"])] += 1
        norm = normalize(body or "")
        if len(norm) >= 8 and ("?" in (body or "") or len(norm.split()) >= 3):
            questions[norm] += 1

    return TenantMetrics(
        days=days,
        inbound=inbound,
        outbound=outbound,
        conversations=conversations,
        handoffs=handoffs,
        approvals_pending=int(approvals.get("pending", 0)) + int(approvals.get("editing", 0)),
        approvals_approved=int(approvals.get("approved", 0)) + int(approvals.get("edited", 0)),
        approvals_rejected=int(approvals.get("rejected", 0)),
        appointments=appointments,
        llm_cost_usd=Decimal(usage.get("llm.tokens", 0)).quantize(Decimal("0.0001")),
        llm_tokens=int(quantities.get("llm.tokens", 0)),
        audio_minutes=(Decimal(quantities.get("stt.segundos", 0)) / 60).quantize(Decimal("0.1")),
        intents=[Count(label=k, count=v) for k, v in intents.most_common(8)],
        repeated_questions=[
            Count(label=k, count=v) for k, v in questions.most_common(10) if v >= 2
        ],
    )
