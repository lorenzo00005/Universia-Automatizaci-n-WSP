"""Recordatorios y tareas aprendidas (recetas) que corren solas en un horario."""

from typing import Literal

from pydantic import Field
from sqlalchemy import select

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.domains.audit.service import record
from app.domains.permissions.catalog import Perm
from app.domains.scheduler.service import FREQUENCIES
from app.models import Recipe, ScheduledJob

Frequency = Literal["una_vez", "diaria", "semanal", "mensual"]


class RecordatorioIn(ToolInput):
    texto: str = Field(description="Qué hay que recordar.")
    cuando: str = Field(description="Fecha y hora, AAAA-MM-DDTHH:MM (hora local).")
    frecuencia: Frequency = "una_vez"


async def crear_recordatorio(ctx: ToolContext, data: RecordatorioIn) -> str:
    if ctx.user is None:
        raise ToolError("Sólo para el equipo.")
    when = ctx.local_dt(data.cuando)
    job = ScheduledJob(
        tenant_id=ctx.tenant_id,
        kind="reminder",
        cron=data.frecuencia,
        run_at=when,
        next_run_at=when,
        payload={"user_id": str(ctx.user.id), "texto": data.texto, "canal": ctx.channel.kind},
    )
    ctx.session.add(job)
    await ctx.session.flush()
    repeat = "" if data.frecuencia == "una_vez" else f", {FREQUENCIES[data.frecuencia]}"
    return f"Te lo recuerdo el {ctx.fmt(when)}{repeat} (ref. {str(job.id)[:8]})."


class RecetaIn(ToolInput):
    nombre: str = Field(description="Nombre corto de la tarea. Ej.: «Resumen de ventas».")
    instrucciones: str = Field(
        description=(
            "Qué hacer cada vez, paso a paso y con qué herramientas, y qué mandar al final. "
            "Ej.: «Mirá la agenda de mañana y mandame la lista de turnos con teléfono»."
        )
    )
    primera_vez: str = Field(description="Primera ejecución, AAAA-MM-DDTHH:MM (hora local).")
    frecuencia: Frequency = "diaria"


async def guardar_tarea(ctx: ToolContext, data: RecetaIn) -> str:
    if ctx.user is None:
        raise ToolError("Sólo para el equipo.")
    when = ctx.local_dt(data.primera_vez)
    recipe = Recipe(
        tenant_id=ctx.tenant_id,
        name=data.nombre.strip()[:200],
        description=data.instrucciones.strip(),
        created_by_user_id=ctx.user.id,
    )
    ctx.session.add(recipe)
    await ctx.session.flush()
    job = ScheduledJob(
        tenant_id=ctx.tenant_id,
        recipe_id=recipe.id,
        kind="recipe",
        cron=data.frecuencia,
        run_at=when,
        next_run_at=when,
        payload={"user_id": str(ctx.user.id), "canal": ctx.channel.kind},
    )
    ctx.session.add(job)
    await ctx.session.flush()
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id,
        action="tareas.guardar",
        tool="guardar_tarea",
        input={"recipe_id": str(recipe.id), "nombre": recipe.name, "frecuencia": data.frecuencia},
    )
    return (
        f"Aprendí la tarea «{recipe.name}». La hago {FREQUENCIES[data.frecuencia]}, "
        f"empezando el {ctx.fmt(when)} (ref. {str(job.id)[:8]})."
    )


class ListarIn(ToolInput):
    pass


async def ver_programados(ctx: ToolContext, _: ListarIn) -> str:
    rows = (
        await ctx.session.execute(
            select(ScheduledJob, Recipe)
            .outerjoin(Recipe, Recipe.id == ScheduledJob.recipe_id)
            .where(ScheduledJob.tenant_id == ctx.tenant_id, ScheduledJob.is_active.is_(True))
            .order_by(ScheduledJob.next_run_at)
        )
    ).all()
    if not rows:
        return "No hay recordatorios ni tareas programadas."
    lines = []
    for job, recipe in rows:
        label = f"Tarea «{recipe.name}»" if recipe else f"Recordatorio: {job.payload.get('texto')}"
        when = ctx.fmt(job.next_run_at) if job.next_run_at else "sin fecha"
        lines.append(
            f"- {label} · próxima: {when} · {FREQUENCIES.get(job.cron or '', '')} "
            f"(ref. {str(job.id)[:8]})"
        )
    return "\n".join(lines)


class CancelarIn(ToolInput):
    referencia: str


async def cancelar_programado(ctx: ToolContext, data: CancelarIn) -> str:
    ref = data.referencia.strip().lower()
    jobs = (
        (
            await ctx.session.execute(
                select(ScheduledJob).where(
                    ScheduledJob.tenant_id == ctx.tenant_id, ScheduledJob.is_active.is_(True)
                )
            )
        )
        .scalars()
        .all()
    )
    matches = [j for j in jobs if str(j.id).startswith(ref)] if len(ref) >= 4 else []
    if len(matches) != 1:
        raise ToolError("No encontré nada programado con esa referencia.")
    matches[0].is_active = False
    return "Listo, no lo hago más."


TOOLS = [
    Tool(
        name="crear_recordatorio",
        description="Programa un recordatorio para quien te escribe (una vez o repetido).",
        input_model=RecordatorioIn,
        handler=crear_recordatorio,
        audiences=frozenset({"interno"}),
        feature="asistente.personal",
    ),
    Tool(
        name="guardar_tarea",
        description=(
            "Aprende una tarea recurrente y la hace sola en el horario pedido (por ejemplo, "
            "«todos los días a las 20 mandame el resumen de caja»). Escribí las "
            "instrucciones para que tu yo del futuro las pueda seguir sin contexto."
        ),
        input_model=RecetaIn,
        handler=guardar_tarea,
        audiences=frozenset({"interno"}),
        permission=Perm.TAREAS_GESTIONAR,
        feature="asistente.personal",
    ),
    Tool(
        name="ver_programados",
        description="Lista recordatorios y tareas programadas del negocio.",
        input_model=ListarIn,
        handler=ver_programados,
        audiences=frozenset({"interno"}),
        feature="asistente.personal",
    ),
    Tool(
        name="cancelar_programado",
        description="Cancela un recordatorio o una tarea programada por su referencia.",
        input_model=CancelarIn,
        handler=cancelar_programado,
        audiences=frozenset({"interno"}),
        feature="asistente.personal",
    ),
]
