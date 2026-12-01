"""Programador: corre recordatorios y tareas aprendidas cuando les toca.

El worker llama a `run_due_jobs` cada minuto. Cada job se adelanta a su próxima fecha antes
de ejecutarse, así un error o un reinicio no lo repite en loop.
"""

import calendar
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select

from app.core.db import scoped_session
from app.core.queue import JobQueue
from app.models import Recipe, ScheduledJob, User

log = structlog.get_logger()

FREQUENCIES = {
    "una_vez": "una sola vez",
    "diaria": "todos los días",
    "semanal": "todas las semanas",
    "mensual": "todos los meses",
}


def next_run(current: datetime, frequency: str | None, now: datetime) -> datetime | None:
    """Próxima ejecución posterior a `now` (None si era de una sola vez)."""
    if frequency in (None, "", "una_vez"):
        return None
    nxt = current
    while nxt <= now:
        if frequency == "diaria":
            nxt += timedelta(days=1)
        elif frequency == "semanal":
            nxt += timedelta(days=7)
        elif frequency == "mensual":
            year, month = (nxt.year + 1, 1) if nxt.month == 12 else (nxt.year, nxt.month + 1)
            day = min(nxt.day, calendar.monthrange(year, month)[1])
            nxt = nxt.replace(year=year, month=month, day=day)
        else:
            return None
    return nxt


async def run_job(job_id: uuid.UUID, tenant_id: uuid.UUID, queue: JobQueue) -> str:
    # Import local: el orquestador importa herramientas que importan este módulo.
    from app.agent.orchestrator import run_turn
    from app.domains.messaging.team import member_conversation, send_to_member

    now = datetime.now(UTC)
    async with scoped_session(tenant_id=tenant_id) as session:
        job = await session.get(ScheduledJob, job_id)
        if job is None or not job.is_active or job.next_run_at is None or job.next_run_at > now:
            return "skipped"
        current = job.next_run_at
        job.last_run_at = now
        job.next_run_at = next_run(current, job.cron, now)
        if job.next_run_at is None:
            job.is_active = False
        payload: dict[str, Any] = dict(job.payload)
        user = await session.get(User, uuid.UUID(str(payload.get("user_id"))))
        conv = (
            await member_conversation(session, tenant_id, str(payload.get("canal")), user.id)
            if user
            else None
        )
        if user is None or conv is None:
            job.last_status = "sin_destino"
            return "sin_destino"
        if job.kind == "reminder":
            await send_to_member(session, conv, user, f"⏰ Recordatorio: {payload.get('texto')}")
            job.last_status = "ok"
            return "ok"
        recipe = await session.get(Recipe, job.recipe_id) if job.recipe_id else None
        if recipe is None or not recipe.is_active:
            job.is_active = False
            job.last_status = "sin_receta"
            return "sin_receta"
        result = await run_turn(
            session,
            conv,
            message=None,
            queue=queue,
            system_note=(
                f"Tarea programada «{recipe.name}». Hacela ahora con tus herramientas, sin "
                f"preguntar, y mandá el resultado. Instrucciones: {recipe.description}"
            ),
        )
        if result.reply:
            await send_to_member(session, conv, user, result.reply)
        job.last_status = result.outcome
        return result.outcome


async def due_jobs(
    now: datetime | None = None, limit: int = 50
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    now = now or datetime.now(UTC)
    async with scoped_session(operator=True) as session:
        rows = (
            await session.execute(
                select(ScheduledJob.id, ScheduledJob.tenant_id)
                .where(ScheduledJob.is_active.is_(True), ScheduledJob.next_run_at <= now)
                .order_by(ScheduledJob.next_run_at)
                .limit(limit)
            )
        ).all()
    return [(r[0], r[1]) for r in rows]


async def run_due_jobs(queue: JobQueue) -> dict[str, int]:
    counts: dict[str, int] = {}
    for job_id, tenant_id in await due_jobs():
        try:
            status = await run_job(job_id, tenant_id, queue)
        except Exception:  # un job roto no frena a los demás
            log.exception("scheduled_job_failed", job_id=str(job_id))
            status = "error"
        counts[status] = counts.get(status, 0) + 1
    return counts
