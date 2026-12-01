"""Agenda del negocio: turnos para clientes y eventos del equipo."""

from datetime import datetime, timedelta

from pydantic import Field
from sqlalchemy import select

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.domains.audit.service import record
from app.domains.messaging.team import notify_team
from app.domains.permissions.catalog import Perm
from app.models import Appointment, Contact
from app.models.operations import AppointmentStatus

MAX_DAYS = 31


async def _overlapping(ctx: ToolContext, start: datetime, end: datetime) -> list[Appointment]:
    return list(
        (
            await ctx.session.execute(
                select(Appointment)
                .where(
                    Appointment.tenant_id == ctx.tenant_id,
                    Appointment.status == AppointmentStatus.CONFIRMED,
                    Appointment.starts_at < end,
                    Appointment.ends_at > start,
                )
                .order_by(Appointment.starts_at)
            )
        )
        .scalars()
        .all()
    )


def _ref(appt: Appointment) -> str:
    return str(appt.id)[:8]


async def _find(ctx: ToolContext, ref: str) -> Appointment:
    ref = ref.strip().lower()
    rows = (
        (
            await ctx.session.execute(
                select(Appointment).where(
                    Appointment.tenant_id == ctx.tenant_id,
                    Appointment.status == AppointmentStatus.CONFIRMED,
                )
            )
        )
        .scalars()
        .all()
    )
    matches = [a for a in rows if str(a.id).startswith(ref)] if len(ref) >= 4 else []
    if len(matches) != 1:
        raise ToolError("No encontré un turno con esa referencia.")
    return matches[0]


class AgendaIn(ToolInput):
    desde: str = Field(description="Fecha inicial, AAAA-MM-DD.")
    hasta: str = Field(default="", description="Fecha final, AAAA-MM-DD (opcional).")


async def ver_agenda(ctx: ToolContext, data: AgendaIn) -> str:
    start_day = ctx.local_date(data.desde)
    end_day = ctx.local_date(data.hasta) if data.hasta else start_day
    if (end_day - start_day).days > MAX_DAYS:
        raise ToolError(f"Pedí como mucho {MAX_DAYS} días por vez.")
    start = datetime.combine(start_day, datetime.min.time(), ctx.tz)
    end = datetime.combine(end_day + timedelta(days=1), datetime.min.time(), ctx.tz)
    rows = (
        await ctx.session.execute(
            select(Appointment, Contact)
            .outerjoin(Contact, Contact.id == Appointment.contact_id)
            .where(
                Appointment.tenant_id == ctx.tenant_id,
                Appointment.status == AppointmentStatus.CONFIRMED,
                Appointment.starts_at >= start,
                Appointment.starts_at < end,
            )
            .order_by(Appointment.starts_at)
        )
    ).all()
    if not rows:
        return "No hay nada agendado en esas fechas."
    lines = []
    for appt, contact in rows:
        who = f" · {contact.name or contact.phone}" if contact else ""
        lines.append(
            f"- {ctx.fmt(appt.starts_at)}–{appt.ends_at.astimezone(ctx.tz):%H:%M} "
            f"{appt.title}{who} (ref. {_ref(appt)})"
        )
    return "\n".join(lines)


class DisponibilidadIn(ToolInput):
    fecha: str = Field(description="Día a consultar, AAAA-MM-DD.")


async def ver_disponibilidad(ctx: ToolContext, data: DisponibilidadIn) -> str:
    day = ctx.local_date(data.fecha)
    start = datetime.combine(day, datetime.min.time(), ctx.tz)
    busy = await _overlapping(ctx, start, start + timedelta(days=1))
    hours = (ctx.tenant.profile or {}).get("horarios") or "sin cargar"
    taken = ", ".join(
        f"{a.starts_at.astimezone(ctx.tz):%H:%M}–{a.ends_at.astimezone(ctx.tz):%H:%M}" for a in busy
    )
    return (
        f"Horarios del negocio: {hours}. Ocupado ese día: {taken or 'nada'}. "
        "Ofrecé horarios dentro del horario del negocio que no se pisen con lo ocupado."
    )


class AgendarIn(ToolInput):
    titulo: str = Field(description="Qué es. Ej.: «Corte de pelo», «Reunión con proveedor».")
    inicio: str = Field(description="Fecha y hora de inicio, AAAA-MM-DDTHH:MM (hora local).")
    duracion_min: int = Field(default=60, description="Duración en minutos.")
    telefono_cliente: str = Field(
        default="", description="Sólo para el equipo: teléfono del cliente del turno."
    )
    notas: str = Field(default="")


async def agendar(ctx: ToolContext, data: AgendarIn) -> str:
    start = ctx.local_dt(data.inicio)
    if not 5 <= data.duracion_min <= 12 * 60:
        raise ToolError("La duración tiene que estar entre 5 minutos y 12 horas.")
    end = start + timedelta(minutes=data.duracion_min)
    if ctx.audience == "cliente" and start < datetime.now(ctx.tz):
        raise ToolError("Ese horario ya pasó.")
    clash = await _overlapping(ctx, start, end)
    if clash:
        times = ", ".join(f"{ctx.fmt(a.starts_at)}" for a in clash)
        raise ToolError(f"Ese horario se pisa con otro turno ({times}). Ofrecé otro.")

    contact = ctx.contact
    if ctx.audience == "interno" and data.telefono_cliente:
        phone = "+" + "".join(c for c in data.telefono_cliente if c.isdigit())
        contact = (
            await ctx.session.execute(
                select(Contact).where(Contact.tenant_id == ctx.tenant_id, Contact.phone == phone)
            )
        ).scalar_one_or_none()
        if contact is None:
            contact = Contact(tenant_id=ctx.tenant_id, phone=phone)
            ctx.session.add(contact)
            await ctx.session.flush()

    appt = Appointment(
        tenant_id=ctx.tenant_id,
        title=data.titulo.strip()[:200],
        starts_at=start,
        ends_at=end,
        contact_id=contact.id if contact else None,
        notes=data.notas,
        created_by_user_id=ctx.user.id if ctx.user else None,
    )
    ctx.session.add(appt)
    await ctx.session.flush()
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="agent",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="agenda.turno_creado",
        input={"appointment_id": str(appt.id), "inicio": start.isoformat()},
    )
    if ctx.audience == "cliente":
        who = (contact.name or contact.phone) if contact else "Un cliente"
        await notify_team(
            ctx.session,
            ctx.tenant_id,
            kind=ctx.channel.kind,
            permission=Perm.AGENDA_VER,
            text=f"📅 Nuevo turno: {appt.title} · {ctx.fmt(start)} · {who}",
        )
    return f"Agendado: {appt.title}, {ctx.fmt(start)} (ref. {_ref(appt)})."


class CancelarIn(ToolInput):
    referencia: str = Field(description="Ref. del turno (8 caracteres).")


async def cancelar_turno(ctx: ToolContext, data: CancelarIn) -> str:
    appt = await _find(ctx, data.referencia)
    if ctx.audience == "cliente" and (ctx.contact is None or appt.contact_id != ctx.contact.id):
        raise ToolError("Ese turno no es de este cliente.")
    appt.status = AppointmentStatus.CANCELED
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="agent",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="agenda.turno_cancelado",
        input={"appointment_id": str(appt.id)},
    )
    if ctx.audience == "cliente":
        await notify_team(
            ctx.session,
            ctx.tenant_id,
            kind=ctx.channel.kind,
            permission=Perm.AGENDA_VER,
            text=f"❌ Turno cancelado por el cliente: {appt.title} · {ctx.fmt(appt.starts_at)}",
        )
    return f"Cancelado: {appt.title}, {ctx.fmt(appt.starts_at)}."


class MisTurnosIn(ToolInput):
    pass


async def mis_turnos(ctx: ToolContext, _: MisTurnosIn) -> str:
    if ctx.contact is None:
        return "No hay turnos."
    rows = (
        (
            await ctx.session.execute(
                select(Appointment)
                .where(
                    Appointment.tenant_id == ctx.tenant_id,
                    Appointment.contact_id == ctx.contact.id,
                    Appointment.status == AppointmentStatus.CONFIRMED,
                    Appointment.starts_at >= datetime.now(ctx.tz),
                )
                .order_by(Appointment.starts_at)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return "No tiene turnos próximos."
    return "\n".join(f"- {a.title}: {ctx.fmt(a.starts_at)} (ref. {_ref(a)})" for a in rows)


TOOLS = [
    Tool(
        name="ver_agenda",
        description="Muestra lo agendado entre dos fechas. Usala para «qué tengo hoy/mañana».",
        input_model=AgendaIn,
        handler=ver_agenda,
        audiences=frozenset({"interno"}),
        permission=Perm.AGENDA_VER,
        feature="asistente.personal",
    ),
    Tool(
        name="ver_disponibilidad",
        description=(
            "Muestra los horarios ocupados de un día y el horario del negocio, sin datos de "
            "otros clientes. Usala antes de ofrecer o confirmar un turno."
        ),
        input_model=DisponibilidadIn,
        handler=ver_disponibilidad,
        audiences=frozenset({"cliente", "interno"}),
        team_permission=Perm.AGENDA_VER,
        feature="whatsapp.atencion",
    ),
    Tool(
        name="agendar_turno",
        description=(
            "Agenda un turno o evento. Con clientes: confirmá día, hora y servicio antes de "
            "usarla. Si el horario está ocupado, devuelve error: ofrecé otro."
        ),
        input_model=AgendarIn,
        handler=agendar,
        audiences=frozenset({"cliente", "interno"}),
        team_permission=Perm.AGENDA_GESTIONAR,
        feature="whatsapp.atencion",
    ),
    Tool(
        name="cancelar_turno",
        description="Cancela un turno por su referencia. Confirmá antes de cancelar.",
        input_model=CancelarIn,
        handler=cancelar_turno,
        audiences=frozenset({"cliente", "interno"}),
        team_permission=Perm.AGENDA_GESTIONAR,
        feature="whatsapp.atencion",
    ),
    Tool(
        name="mis_turnos",
        description="Lista los próximos turnos del cliente que está escribiendo.",
        input_model=MisTurnosIn,
        handler=mis_turnos,
        audiences=frozenset({"cliente"}),
        feature="whatsapp.atencion",
    ),
]
