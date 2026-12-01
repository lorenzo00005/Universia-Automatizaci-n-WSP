"""Aprobaciones del dueño: precios, descuentos, gastos, publicaciones y envíos masivos.

Circuito:
1. El agente pide una aprobación (`request_approval`). Se guarda y se avisa por la línea
   interna a quienes pueden decidir, con botones Aprobar / Editar / Rechazar.
2. El dueño toca un botón (o lo dice con palabras y el agente usa `decidir_aprobacion`).
   "Editar" deja la aprobación esperando su próximo mensaje, que se toma como la versión
   corregida.
3. Al decidir, si la aprobación vino de una conversación con un cliente, se encola
   `resume_after_approval` para que el agente le responda al cliente con la decisión.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.base import Button
from app.core.config import get_settings
from app.core.queue import JobQueue
from app.domains.audit.service import record
from app.domains.messaging.team import notify_team
from app.domains.permissions.catalog import Perm
from app.models import Approval, Message, User
from app.models.agent import ApprovalStatus

KINDS: dict[str, str] = {
    "precio": "Precio",
    "descuento": "Descuento",
    "gasto": "Gasto",
    "publicacion": "Publicación",
    "envio_masivo": "Envío masivo",
    "respuesta": "Respuesta a un cliente (modo entrenamiento)",
    "otro": "Otro",
}

BUTTON_RE = re.compile(r"^aprob:([0-9a-f-]{36}):(ok|editar|no)$")
DECISIONS = {"ok": ApprovalStatus.APPROVED, "no": ApprovalStatus.REJECTED}
OPEN_STATUSES = (ApprovalStatus.PENDING, ApprovalStatus.EDITING)


class ApprovalError(Exception):
    """La aprobación no se puede decidir (ya decidida, vencida, sin permiso)."""


def buttons_for(approval_id: uuid.UUID) -> list[Button]:
    return [
        Button(id=f"aprob:{approval_id}:ok", title="Aprobar"),
        Button(id=f"aprob:{approval_id}:editar", title="Editar"),
        Button(id=f"aprob:{approval_id}:no", title="Rechazar"),
    ]


def short_id(approval_id: uuid.UUID) -> str:
    return str(approval_id)[:8]


async def request_approval(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    channel_kind: str,
    kind: str,
    summary: str,
    detail: str = "",
    tool: str = "solicitar_aprobacion",
    tool_input: dict[str, Any] | None = None,
    conversation_id: uuid.UUID | None = None,
    requested_by_user_id: uuid.UUID | None = None,
    requester_label: str = "",
) -> Approval:
    approval = Approval(
        tenant_id=tenant_id,
        kind=kind,
        summary=summary,
        tool=tool,
        tool_input={**(tool_input or {}), "detalle": detail, "canal": channel_kind},
        status=ApprovalStatus.PENDING,
        conversation_id=conversation_id,
        requested_by_user_id=requested_by_user_id,
        expires_at=datetime.now(UTC) + timedelta(hours=get_settings().approval_ttl_hours),
    )
    session.add(approval)
    await session.flush()
    await record(
        session,
        tenant_id=tenant_id,
        actor_type="agent",
        action="aprobacion.solicitada",
        tool=tool,
        input={"approval_id": str(approval.id), "kind": kind, "summary": summary},
    )
    lines = [f"🔔 *Necesito tu OK* ({KINDS.get(kind, kind)})", summary]
    if detail:
        lines.append(detail)
    if requester_label:
        lines.append(f"Lo pidió: {requester_label}")
    lines.append(f"Ref. {short_id(approval.id)}")
    await notify_team(
        session,
        tenant_id,
        kind=channel_kind,
        permission=Perm.APROBACIONES_DECIDIR,
        text="\n".join(lines),
        buttons=buttons_for(approval.id),
    )
    return approval


async def find(session: AsyncSession, tenant_id: uuid.UUID, ref: str) -> Approval | None:
    """Busca por id completo o por los primeros 8 caracteres (lo que ve el dueño)."""
    ref = ref.strip().lower()
    query = select(Approval).where(Approval.tenant_id == tenant_id)
    try:
        query = query.where(Approval.id == uuid.UUID(ref))
    except ValueError:
        if not re.fullmatch(r"[0-9a-f]{4,8}", ref):
            return None
        query = query.where(Approval.status.in_(OPEN_STATUSES)).order_by(Approval.created_at.desc())
        candidates = (await session.execute(query)).scalars().all()
        matches = [a for a in candidates if str(a.id).startswith(ref)]
        return matches[0] if len(matches) == 1 else None
    return (await session.execute(query)).scalar_one_or_none()


async def pending(session: AsyncSession, tenant_id: uuid.UUID) -> list[Approval]:
    return list(
        (
            await session.execute(
                select(Approval)
                .where(Approval.tenant_id == tenant_id, Approval.status.in_(OPEN_STATUSES))
                .order_by(Approval.created_at)
            )
        )
        .scalars()
        .all()
    )


def _check_open(approval: Approval, now: datetime) -> None:
    if approval.status not in OPEN_STATUSES:
        raise ApprovalError("Esa solicitud ya estaba resuelta.")
    if approval.expires_at and approval.expires_at < now:
        approval.status = ApprovalStatus.EXPIRED
        raise ApprovalError("Esa solicitud ya venció.")


async def decide(
    session: AsyncSession,
    approval: Approval,
    *,
    user: User,
    permissions: frozenset[str] | set[str],
    decision: str,
    edited_text: str = "",
    queue: JobQueue,
) -> Approval:
    """decision: approved | rejected | edited | editing."""
    if Perm.APROBACIONES_DECIDIR not in permissions:
        raise ApprovalError("No tenés permiso para decidir aprobaciones.")
    now = datetime.now(UTC)
    _check_open(approval, now)
    if decision == ApprovalStatus.EDITING:
        approval.status = ApprovalStatus.EDITING
        approval.decided_by_user_id = user.id
        return approval
    if decision == ApprovalStatus.EDITED:
        approval.tool_input = {**approval.tool_input, "edicion": edited_text}
    approval.status = decision
    approval.decided_by_user_id = user.id
    approval.decided_at = now
    await record(
        session,
        tenant_id=approval.tenant_id,
        actor_type="user",
        actor_user_id=user.id,
        action=f"aprobacion.{decision}",
        tool=approval.tool,
        input={"approval_id": str(approval.id), "edicion": edited_text or None},
    )
    if approval.conversation_id is not None:
        await session.flush()
        await queue.enqueue(
            "resume_after_approval",
            tenant_id=str(approval.tenant_id),
            approval_id=str(approval.id),
        )
    return approval


def outcome_text(approval: Approval) -> str:
    edit = str(approval.tool_input.get("edicion") or "")
    if approval.status == ApprovalStatus.APPROVED:
        return f"El dueño APROBÓ la solicitud: «{approval.summary}»."
    if approval.status == ApprovalStatus.EDITED:
        return (
            f"El dueño aprobó la solicitud «{approval.summary}» PERO CON CAMBIOS. "
            f"Lo que dijo: «{edit}». Respetá su versión."
        )
    if approval.status == ApprovalStatus.REJECTED:
        return f"El dueño RECHAZÓ la solicitud: «{approval.summary}»."
    return f"La solicitud «{approval.summary}» quedó en estado {approval.status}."


@dataclass
class TeamReply:
    text: str
    approval: Approval | None = None


async def handle_team_message(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    user: User,
    permissions: frozenset[str],
    message: Message,
    queue: JobQueue,
) -> TeamReply | None:
    """Si el mensaje del equipo es una decisión sobre una aprobación, la resuelve.

    Devuelve None si el mensaje no tiene que ver con aprobaciones (sigue el agente).
    """
    reply_id = str(message.payload.get("reply_id") or "")
    match = BUTTON_RE.match(reply_id)
    if match:
        approval = await find(session, tenant_id, match.group(1))
        if approval is None:
            return TeamReply("No encontré esa solicitud.")
        action = match.group(2)
        try:
            if action == "editar":
                await decide(
                    session,
                    approval,
                    user=user,
                    permissions=permissions,
                    decision=ApprovalStatus.EDITING,
                    queue=queue,
                )
                return TeamReply(
                    "Dale. Escribime cómo querés que quede "
                    "(por ejemplo: «sí, pero 10 % en vez de 15 %»).",
                    approval,
                )
            await decide(
                session,
                approval,
                user=user,
                permissions=permissions,
                decision=DECISIONS[action],
                queue=queue,
            )
        except ApprovalError as exc:
            return TeamReply(str(exc), approval)
        done = "Aprobado ✅" if action == "ok" else "Rechazado ❌"
        follow = " Le aviso al cliente." if approval.conversation_id else ""
        return TeamReply(f"{done}: {approval.summary}.{follow}", approval)

    # ¿Hay una aprobación esperando el texto corregido de este usuario?
    editing = (
        await session.execute(
            select(Approval)
            .where(
                Approval.tenant_id == tenant_id,
                Approval.status == ApprovalStatus.EDITING,
                Approval.decided_by_user_id == user.id,
            )
            .order_by(Approval.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if editing is not None and message.body.strip():
        try:
            await decide(
                session,
                editing,
                user=user,
                permissions=permissions,
                decision=ApprovalStatus.EDITED,
                edited_text=message.body.strip(),
                queue=queue,
            )
        except ApprovalError as exc:
            return TeamReply(str(exc), editing)
        follow = " Le aviso al cliente con tu versión." if editing.conversation_id else ""
        return TeamReply(f"Listo, aprobado con tus cambios ✏️.{follow}", editing)
    return None
