"""CRM liviano: clientes, notas y etapa del lead."""

from typing import Literal

from pydantic import Field
from sqlalchemy import func, or_, select

from app.agent.tools.base import Tool, ToolContext, ToolError, ToolInput
from app.domains.audit.service import record
from app.domains.permissions.catalog import Perm
from app.models import Appointment, Contact
from app.models.operations import AppointmentStatus

Stage = Literal["nuevo", "contactado", "respondio", "cerrado", "perdido"]


class BuscarIn(ToolInput):
    texto: str = Field(description="Nombre o parte del teléfono del cliente.")


async def buscar_cliente(ctx: ToolContext, data: BuscarIn) -> str:
    term = data.texto.strip()
    if len(term) < 2:
        raise ToolError("Escribí al menos dos letras o números.")
    digits = "".join(c for c in term if c.isdigit())
    conds = [Contact.name.ilike(f"%{term}%")]
    if len(digits) >= 4:
        conds.append(Contact.phone.like(f"%{digits}%"))
    contacts = (
        (
            await ctx.session.execute(
                select(Contact)
                .where(Contact.tenant_id == ctx.tenant_id, or_(*conds))
                .order_by(Contact.updated_at.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )
    if not contacts:
        return "No encontré clientes con eso."
    lines = []
    for c in contacts:
        visits = (
            await ctx.session.execute(
                select(func.count()).where(
                    Appointment.contact_id == c.id,
                    Appointment.status != AppointmentStatus.CANCELED,
                )
            )
        ).scalar_one()
        extra = f" · etapa {c.stage}" if c.stage else ""
        notes = f" · notas: {c.notes}" if c.notes else ""
        lines.append(f"- {c.name or 'Sin nombre'} {c.phone or ''}{extra} · turnos: {visits}{notes}")
    return "\n".join(lines)


class ActualizarIn(ToolInput):
    telefono: str = Field(description="Teléfono del cliente.")
    nombre: str = Field(default="", description="Nombre nuevo (opcional).")
    nota: str = Field(default="", description="Nota a agregar (se suma a las anteriores).")
    etapa: Stage | None = Field(default=None, description="Etapa del lead (opcional).")


async def actualizar_cliente(ctx: ToolContext, data: ActualizarIn) -> str:
    phone = "+" + "".join(c for c in data.telefono if c.isdigit())
    contact = (
        await ctx.session.execute(
            select(Contact).where(Contact.tenant_id == ctx.tenant_id, Contact.phone == phone)
        )
    ).scalar_one_or_none()
    if contact is None:
        contact = Contact(tenant_id=ctx.tenant_id, phone=phone)
        ctx.session.add(contact)
    if data.nombre:
        contact.name = data.nombre.strip()[:200]
    if data.nota:
        contact.notes = (contact.notes + "\n" if contact.notes else "") + data.nota.strip()
    if data.etapa:
        contact.stage = data.etapa
        contact.is_lead = data.etapa not in ("cerrado",)
    await ctx.session.flush()
    await record(
        ctx.session,
        tenant_id=ctx.tenant_id,
        actor_type="user",
        actor_user_id=ctx.user.id if ctx.user else None,
        action="crm.actualizar",
        tool="actualizar_cliente",
        input=data.model_dump(),
    )
    return f"Actualicé a {contact.name or phone}."


class MisDatosIn(ToolInput):
    nombre: str = Field(default="", description="Nombre que dio el cliente.")
    email: str = Field(default="", description="Email, si lo dio.")
    nota: str = Field(default="", description="Dato útil para el negocio (preferencias, etc.).")


async def guardar_datos_cliente(ctx: ToolContext, data: MisDatosIn) -> str:
    if ctx.contact is None:
        raise ToolError("No hay cliente en esta conversación.")
    if data.nombre:
        ctx.contact.name = data.nombre.strip()[:200]
    if data.email and "@" in data.email:
        ctx.contact.email = data.email.strip()[:320]
    if data.nota:
        ctx.contact.notes = (ctx.contact.notes + "\n" if ctx.contact.notes else "") + data.nota
    return "Datos guardados."


TOOLS = [
    Tool(
        name="buscar_cliente",
        description="Busca clientes por nombre o teléfono y muestra notas, etapa y turnos.",
        input_model=BuscarIn,
        handler=buscar_cliente,
        audiences=frozenset({"interno"}),
        permission=Perm.CRM_VER,
        feature="asistente.personal",
    ),
    Tool(
        name="actualizar_cliente",
        description=(
            "Cambia el nombre, agrega una nota o mueve la etapa de un cliente o lead. Usala "
            "cuando el equipo te cuente algo de un cliente que valga la pena recordar."
        ),
        input_model=ActualizarIn,
        handler=actualizar_cliente,
        audiences=frozenset({"interno"}),
        permission=Perm.CRM_GESTIONAR,
        feature="asistente.personal",
    ),
    Tool(
        name="guardar_datos_cliente",
        description=(
            "Guarda el nombre, el email o un dato útil del cliente que está escribiendo "
            "(por ejemplo, cuando se presenta o cuenta una preferencia)."
        ),
        input_model=MisDatosIn,
        handler=guardar_datos_cliente,
        audiences=frozenset({"cliente"}),
        feature="whatsapp.atencion",
    ),
]
