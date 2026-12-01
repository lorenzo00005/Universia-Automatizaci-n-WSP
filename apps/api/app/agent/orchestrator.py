"""Orquestador del agente: arma el contexto, corre el loop de herramientas y aplica guardrails.

Un turno:
1. Si es alguien del equipo respondiendo una aprobación (botón o texto editado), se resuelve
   sin LLM.
2. Sin API key o sin presupuesto del mes: respuesta fija (y a los clientes se los deriva a
   una persona).
3. Mensajes de clientes: Haiku clasifica la intención; si pide una persona, se deriva directo.
4. Sonnet responde con herramientas filtradas por audiencia, permisos y plan. Cada llamada se
   mide (tokens y costo) y cada herramienta queda en la auditoría.
"""

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import llm, prompts, stt, tools
from app.agent.pricing import cost_usd
from app.agent.tools.base import Audience, ToolContext
from app.agent.tools.conversaciones import hand_off
from app.channels.media import MediaError, load_media
from app.core.config import get_settings
from app.core.queue import JobQueue
from app.domains.approvals.service import handle_team_message, request_approval
from app.domains.audit.service import record
from app.domains.entitlements.service import Entitlements, period_start
from app.domains.messaging.service import record_usage
from app.domains.permissions.catalog import Perm
from app.domains.permissions.service import effective_permissions, get_membership
from app.models import AuditEvent, Channel, Contact, Conversation, Message, Tenant, UsageEvent, User
from app.models.channels import ChannelPurpose
from app.models.tenancy import TenantStatus

log = structlog.get_logger()

LLM_METRIC = "llm.tokens"

MSG_NO_KEY = (
    "Todavía no tengo cargada la clave de Anthropic, así que no puedo pensar respuestas. "
    "Cargá ANTHROPIC_API_KEY en el .env y reiniciá la API y el worker."
)
MSG_CLIENT_WAIT = "¡Gracias por escribirnos! En breve te responde alguien del equipo por acá."
MSG_CLIENT_HUMAN = "¡Claro! Ya le aviso a alguien del equipo para que te responda por acá."
MSG_CLIENT_ERROR = "Perdón, tuve un problema para responderte. Ya le aviso a alguien del equipo."
MSG_TEAM_ERROR = "Perdón, tuve un problema para procesar eso. ¿Me lo repetís en un ratito?"
MSG_TEAM_REFUSAL = "Con eso no te puedo ayudar."
MSG_BUDGET_TEAM = (
    "Se alcanzó el tope mensual de uso del asistente (US$ {budget:.2f}). Hasta que se renueve "
    "o lo suban desde el panel, los clientes los atiende el equipo."
)

PLACEHOLDERS = {
    "audio": "[Mandó un audio que no pude escuchar: pedile que lo escriba.]",
    "image": "[Mandó una imagen.]",
    "document": "[Mandó un archivo.]",
    "video": "[Mandó un video. No puedo verlo: pedile que te cuente qué es.]",
    "location": "[Mandó una ubicación.]",
    "unsupported": "[Mandó un tipo de mensaje que no puedo leer.]",
}


IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}


async def media_blocks(ctx: ToolContext, message: Message) -> list[dict[str, Any]]:
    """Prepara el archivo del mensaje para el modelo: imagen o PDF como bloque, audio como
    texto transcripto (se guarda en el mensaje para el historial)."""
    if message.kind not in ("image", "document", "audio"):
        return []
    try:
        loaded = await load_media(ctx.session, ctx.channel, message)
    except MediaError:
        loaded = None
    if loaded is None:
        return []
    data, mime = loaded
    mime = mime.split(";")[0].strip()
    if len(data) > get_settings().max_media_mb * 1024 * 1024:
        return [{"type": "text", "text": "[El archivo es demasiado grande para leerlo.]"}]
    if message.kind == "audio":
        transcriber = stt.get_transcriber()
        if transcriber is None:
            return []
        text, seconds = await transcriber.transcribe(data, mime)
        if text:
            message.body = f"🎤 {text}"
            message.payload = {**message.payload, "transcripcion": True}
            await record_usage(
                ctx.session,
                ctx.tenant_id,
                "stt.segundos",
                quantity=Decimal(str(round(seconds, 1))),
                ref_id=message.id,
            )
        return []
    encoded = base64.standard_b64encode(data).decode("ascii")
    if message.kind == "image" and mime in IMAGE_TYPES:
        return [
            {"type": "image", "source": {"type": "base64", "media_type": mime, "data": encoded}}
        ]
    if mime == "application/pdf":
        return [
            {
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": encoded},
            }
        ]
    return [{"type": "text", "text": f"[Mandó un archivo {mime} que no puedo abrir.]"}]


@dataclass
class TurnResult:
    reply: str | None
    outcome: str
    handed_off: bool = False
    approval_ids: list[uuid.UUID] | None = None


async def month_spend(session: AsyncSession, tenant: Tenant, now: datetime) -> Decimal:
    start = period_start("month", now, tenant.timezone)
    total = (
        await session.execute(
            select(func.coalesce(func.sum(UsageEvent.cost_usd), Decimal(0))).where(
                UsageEvent.tenant_id == tenant.id,
                UsageEvent.metric == LLM_METRIC,
                UsageEvent.occurred_at >= start,
            )
        )
    ).scalar_one()
    return Decimal(total)


async def _meter(
    ctx: ToolContext, resp: llm.LLMResponse, purpose: str, ref_id: uuid.UUID | None
) -> None:
    u = resp.usage
    await record_usage(
        ctx.session,
        ctx.tenant_id,
        LLM_METRIC,
        quantity=Decimal(u.input_tokens + u.output_tokens + u.cache_read_tokens),
        cost_usd=cost_usd(resp.model, u),
        ref_id=ref_id,
        meta={
            "modelo": resp.model,
            "uso": purpose,
            "entrada": u.input_tokens,
            "salida": u.output_tokens,
            "cache_lectura": u.cache_read_tokens,
            "cache_escritura": u.cache_write_tokens,
        },
    )


def _as_text(msg: Message) -> str:
    if msg.body:
        return msg.body
    return PLACEHOLDERS.get(msg.kind, "[Mensaje sin texto]")


async def build_history(session: AsyncSession, conv: Conversation) -> list[dict[str, Any]]:
    """Últimos mensajes como texto, alternando user/assistant y empezando por user."""
    limit = get_settings().agent_history_messages
    rows = list(
        (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == conv.id)
                .order_by(Message.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    rows.reverse()
    history: list[dict[str, Any]] = []
    for msg in rows:
        role = "user" if msg.direction == "in" else "assistant"
        text = _as_text(msg)
        if msg.direction == "out" and msg.sender == "user":
            text = f"(Lo respondió una persona del equipo) {text}"
        if history and history[-1]["role"] == role:
            history[-1]["content"] += "\n" + text
        else:
            history.append({"role": role, "content": text})
    while history and history[0]["role"] != "user":
        history.pop(0)
    return history


async def _router(ctx: ToolContext, provider: llm.LLMProvider, message: Message) -> dict[str, Any]:
    """Clasifica el mensaje del cliente con Haiku. Si falla, sigue sin clasificar."""
    try:
        resp = await provider.complete(
            llm.LLMRequest(
                model=get_settings().router_model,
                system=[{"type": "text", "text": prompts.ROUTER_SYSTEM}],
                messages=[{"role": "user", "content": _as_text(message)[:2000]}],
                max_tokens=1024,
                effort="low",
                output_schema=prompts.ROUTER_SCHEMA,
            )
        )
    except llm.LLMError as exc:
        log.warning("router_failed", error=str(exc))
        return {}
    await _meter(ctx, resp, "ruteo", message.id)
    if resp.stop_reason == "refusal":
        return {}
    try:
        data = json.loads(resp.text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def _context(
    session: AsyncSession, conv: Conversation, queue: JobQueue
) -> ToolContext | None:
    tenant = await session.get(Tenant, conv.tenant_id)
    channel = await session.get(Channel, conv.channel_id)
    if tenant is None or channel is None:
        return None
    audience: Audience = "interno" if channel.purpose == ChannelPurpose.INTERNAL else "cliente"
    user = await session.get(User, conv.user_id) if conv.user_id else None
    contact = await session.get(Contact, conv.contact_id) if conv.contact_id else None
    permissions: frozenset[str] = frozenset()
    if user is not None:
        membership = await get_membership(session, tenant.id, user.id)
        if membership is None:
            return None
        permissions = frozenset(await effective_permissions(session, membership))
    return ToolContext(
        session=session,
        tenant=tenant,
        channel=channel,
        conversation=conv,
        audience=audience,
        queue=queue,
        user=user,
        contact=contact,
        permissions=permissions,
        plan=await Entitlements(session).plan_for(tenant.id),
    )


def _who(ctx: ToolContext) -> str:
    if ctx.user is not None:
        return f"{ctx.user.name or 'alguien del equipo'} (equipo)"
    if ctx.contact is not None:
        return f"cliente {ctx.contact.name or 'sin nombre'}, tel. {ctx.contact.phone}"
    return "desconocido"


async def _budget_exhausted(ctx: ToolContext, now: datetime) -> bool:
    budget = Decimal(str(ctx.tenant.monthly_llm_budget_usd))
    if await month_spend(ctx.session, ctx.tenant, now) < budget:
        return False
    start = period_start("month", now, ctx.tenant.timezone)
    already = (
        await ctx.session.execute(
            select(AuditEvent.id)
            .where(
                AuditEvent.tenant_id == ctx.tenant_id,
                AuditEvent.action == "presupuesto.agotado",
                AuditEvent.created_at >= start,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if already is None:
        await record(
            ctx.session,
            tenant_id=ctx.tenant_id,
            actor_type="system",
            action="presupuesto.agotado",
            input={"presupuesto_usd": str(budget)},
        )
    return True


async def run_turn(
    session: AsyncSession,
    conv: Conversation,
    *,
    message: Message | None,
    queue: JobQueue,
    system_note: str = "",
    provider: llm.LLMProvider | None = None,
    now: datetime | None = None,
) -> TurnResult:
    now = now or datetime.now(UTC)
    ctx = await _context(session, conv, queue)
    if ctx is None:
        return TurnResult(None, "sin_contexto")
    ctx.message = message
    client = ctx.audience == "cliente"

    # 1. Decisiones sobre aprobaciones: deterministas, sin LLM.
    if not client and message is not None and ctx.user is not None:
        team = await handle_team_message(
            session,
            tenant_id=ctx.tenant_id,
            user=ctx.user,
            permissions=ctx.permissions,
            message=message,
            queue=queue,
        )
        if team is not None:
            return TurnResult(team.text, "aprobacion")

    # 2. Sin API key o sin presupuesto.
    if provider is None and not llm.is_configured():
        if client:
            await hand_off(ctx, "El asistente todavía no está configurado (falta la API key).")
            return TurnResult(MSG_CLIENT_WAIT, "sin_llm", handed_off=True)
        return TurnResult(MSG_NO_KEY, "sin_llm")
    if await _budget_exhausted(ctx, now):
        if client:
            await hand_off(ctx, "Se alcanzó el presupuesto mensual del asistente.")
            return TurnResult(MSG_CLIENT_WAIT, "sin_presupuesto", handed_off=True)
        return TurnResult(
            MSG_BUDGET_TEAM.format(budget=ctx.tenant.monthly_llm_budget_usd), "sin_presupuesto"
        )
    provider = provider or llm.get_provider()
    ref_id = message.id if message else None

    # Archivos: el audio se transcribe antes del ruteo; fotos y PDFs van al agente.
    blocks = await media_blocks(ctx, message) if message is not None else []

    # 3. Ruteo rápido de mensajes de clientes.
    if client and message is not None and message.body:
        triage = await _router(ctx, provider, message)
        if triage:
            message.payload = {**message.payload, "intencion": triage.get("intencion")}
        if triage.get("pide_humano"):
            await hand_off(ctx, "Pidió hablar con una persona.")
            return TurnResult(MSG_CLIENT_HUMAN, "derivada", handed_off=True)

    # 4. Loop del agente.
    allowed = await tools.available(ctx)
    definitions = [t.definition() for t in allowed]
    messages = await build_history(session, conv)
    if blocks and messages and messages[-1]["role"] == "user":
        messages[-1]["content"] = [*blocks, {"type": "text", "text": messages[-1]["content"]}]
    if (
        not client
        and ctx.tenant.status == TenantStatus.ONBOARDING
        and Perm.EQUIPO_GESTIONAR in ctx.permissions
    ):
        system_note = f"{prompts.ONBOARDING} {system_note}".strip()
    note = prompts.context_note(ctx.tenant, now, _who(ctx), system_note)
    if messages and messages[-1]["role"] == "user":
        messages.append({"role": "system", "content": note})
    else:
        # Un mensaje de sistema tiene que ir después de uno del usuario.
        messages.append({"role": "user", "content": f"[Aviso interno del sistema] {note}"})
    system = prompts.system_blocks(ctx.tenant, ctx.audience)
    settings = get_settings()

    reply: str | None = None
    outcome = "respondida"
    for _ in range(settings.agent_max_tool_rounds):
        try:
            resp = await provider.complete(
                llm.LLMRequest(
                    model=settings.agent_model,
                    system=system,
                    messages=messages,
                    tools=definitions,
                    max_tokens=4096,
                    effort="medium",
                    server_fallback=True,
                )
            )
        except llm.LLMError as exc:
            log.error("agent_llm_error", error=str(exc), tenant_id=str(ctx.tenant_id))
            if client:
                await hand_off(ctx, "El asistente tuvo un error técnico.")
                return TurnResult(MSG_CLIENT_ERROR, "error", handed_off=True)
            return TurnResult(MSG_TEAM_ERROR, "error")
        await _meter(ctx, resp, "agente", ref_id)

        if resp.stop_reason == "refusal":
            if client:
                await hand_off(ctx, "El asistente no pudo responder este mensaje.")
                return TurnResult(MSG_CLIENT_WAIT, "rechazo", handed_off=True)
            return TurnResult(MSG_TEAM_REFUSAL, "rechazo")

        uses = resp.tool_uses
        if resp.stop_reason == "tool_use" and uses:
            messages.append({"role": "assistant", "content": resp.content})
            results: list[dict[str, Any]] = []
            for use in uses:
                output, is_error = await tools.execute(ctx, allowed, use["name"], use["input"])
                await record(
                    session,
                    tenant_id=ctx.tenant_id,
                    actor_type="agent",
                    actor_user_id=ctx.user.id if ctx.user else None,
                    action="herramienta.error" if is_error else "herramienta.ok",
                    tool=use["name"],
                    input=use["input"],
                    output={"resultado": output[:1000]},
                )
                result: dict[str, Any] = {
                    "type": "tool_result",
                    "tool_use_id": use["id"],
                    "content": output,
                }
                if is_error:
                    result["is_error"] = True
                results.append(result)
            messages.append({"role": "user", "content": results})
            continue

        reply = resp.text or None
        break
    else:
        log.warning("agent_max_rounds", conversation_id=str(conv.id))
        outcome = "sin_cierre"
        if client:
            await hand_off(ctx, "El asistente no logró resolver la consulta.")
            reply = MSG_CLIENT_ERROR
        else:
            reply = MSG_TEAM_ERROR

    if reply is not None:
        reply = reply[:4000]
    if ctx.handed_off and outcome == "respondida":
        outcome = "derivada"
    if (
        client
        and reply
        and outcome == "respondida"
        and ctx.tenant.training_mode
        and message is not None
    ):
        # Modo entrenamiento: el dueño revisa cada respuesta antes de que salga.
        approval = await request_approval(
            session,
            tenant_id=ctx.tenant_id,
            channel_kind=ctx.channel.kind,
            kind="respuesta",
            summary=f"Le respondería a {_who(ctx)}:\n«{reply}»",
            detail=f"Mensaje del cliente: «{_as_text(message)[:500]}»",
            tool="modo_entrenamiento",
            tool_input={"texto": reply},
            conversation_id=conv.id,
        )
        ctx.approval_ids.append(approval.id)
        return TurnResult(None, "en_revision", approval_ids=ctx.approval_ids)
    return TurnResult(reply, outcome, handed_off=ctx.handed_off, approval_ids=ctx.approval_ids)
