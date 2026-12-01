"""Herramientas del agente: agenda, finanzas, CRM, conocimiento, recordatorios y tareas."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import scoped_session
from app.domains.scheduler.service import next_run, run_due_jobs
from app.models import Appointment, Contact, FinanceEntry, ScheduledJob
from tests import fake_llm as fake
from tests.conftest import FakeQueue
from tests.fake_llm import ScriptedLLM
from tests.helpers import add_member, login, make_user
from tests.test_agent import _internal_conv, _messages, _say, _setup

TZ = ZoneInfo("America/Argentina/Buenos_Aires")


def _last_result(llm: ScriptedLLM, index: int = 0) -> dict[str, Any]:
    result: dict[str, Any] = llm.agent_requests[-1].messages[-1]["content"][index]
    return result


def _tomorrow(hour: int) -> str:
    day = datetime.now(TZ).date() + timedelta(days=1)
    return f"{day.isoformat()}T{hour:02d}:00"


async def test_customer_books_and_double_booking_is_refused(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, owner = await _setup(client, queue)
    slot = _tomorrow(15)
    llm.script(
        fake.route("turno"),
        fake.tool("ver_disponibilidad", {"fecha": slot[:10]}),
        fake.tool("agendar_turno", {"titulo": "Corte", "inicio": slot, "duracion_min": 45}),
        fake.text("¡Listo! Te esperamos mañana a las 15."),
    )
    await _say(client, queue, tenant, "quiero un turno mañana a las 15")
    assert "Agendado: Corte" in _last_result(llm)["content"]
    async with scoped_session(tenant_id=tenant.id) as s:
        appt = (await s.execute(select(Appointment))).scalar_one()
        contact = await s.get(Contact, appt.contact_id)
    assert contact is not None and contact.phone == "+5491166660000"
    assert appt.ends_at - appt.starts_at == timedelta(minutes=45)
    owner_msgs = await _messages(tenant.id, await _internal_conv(tenant.id, owner.id))
    assert owner_msgs[-1].body.startswith("📅 Nuevo turno: Corte")

    llm.script(
        fake.route("turno"),
        fake.tool("agendar_turno", {"titulo": "Corte", "inicio": _tomorrow(15)}),
        fake.text("Ese horario está ocupado, ¿te sirve a las 17?"),
    )
    await _say(client, queue, tenant, "turno mañana 15", phone="5491166660009")
    result = _last_result(llm)
    assert result["is_error"] is True and "se pisa" in result["content"]

    # La disponibilidad no muestra datos de otros clientes.
    llm.script(
        fake.route("turno"),
        fake.tool("ver_disponibilidad", {"fecha": slot[:10]}),
        fake.text("Tenemos lugar a la mañana."),
    )
    await _say(client, queue, tenant, "¿qué tenés mañana?", phone="5491166660010")
    availability = _last_result(llm)["content"]
    assert "15:00–15:45" in availability and "6666" not in availability


async def test_owner_records_expenses_and_gets_a_summary(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _setup(client, queue)
    today = datetime.now(TZ).date().isoformat()
    llm.script(
        fake.tool(
            "registrar_movimiento",
            {"tipo": "gasto", "monto": "12500.50", "categoria": "insumos", "contraparte": "Prov"},
        ),
        fake.text("Anotado."),
    )
    await _say(client, queue, tenant, "gasté 12500,50 en insumos", mode="interno")
    llm.script(
        fake.tool(
            "registrar_movimiento", {"tipo": "ingreso", "monto": "40000", "categoria": "ventas"}
        ),
        fake.text("Anotado."),
    )
    await _say(client, queue, tenant, "cobré 40000", mode="interno")
    llm.script(
        fake.tool("resumen_finanzas", {"desde": today, "hasta": today}),
        fake.text("Vas bien."),
    )
    await _say(client, queue, tenant, "¿cómo vengo hoy?", mode="interno")
    summary = _last_result(llm)["content"]
    assert "ingresos ARS 40.000,00" in summary
    assert "gastos ARS 12.500,50" in summary
    assert "resultado ARS 27.499,50" in summary
    async with scoped_session(tenant_id=tenant.id) as s:
        entries = (await s.execute(select(FinanceEntry))).scalars().all()
    assert {e.source for e in entries} == {"texto"}


async def test_employee_has_no_finance_tools(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _setup(client, queue)
    employee = await make_user()
    await add_member(tenant.id, employee.id, "employee")
    await login(client, queue, employee)
    llm.script(fake.text("Hola"))
    await _say(client, queue, tenant, "hola", mode="interno")
    names = {t["name"] for t in llm.agent_requests[-1].tools}
    assert not {"registrar_movimiento", "resumen_finanzas", "guardar_tarea"} & names
    assert {"ver_agenda", "agendar_turno", "buscar_cliente", "crear_recordatorio"} <= names


async def test_knowledge_taught_by_owner_answers_customers(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _setup(client, queue)
    llm.script(
        fake.tool(
            "agregar_conocimiento",
            {
                "titulo": "Política de cancelación",
                "contenido": "Los turnos se pueden cancelar sin cargo hasta 24 horas antes.",
            },
        ),
        fake.text("Guardado."),
    )
    await _say(client, queue, tenant, "agregá la política de cancelación", mode="interno")
    llm.script(
        fake.route("consulta"),
        fake.tool("buscar_conocimiento", {"consulta": "cancelar turno"}),
        fake.text("Podés cancelar sin cargo hasta 24 h antes."),
    )
    await _say(client, queue, tenant, "¿puedo cancelar mi turno?")
    assert "24 horas antes" in _last_result(llm)["content"]


async def test_crm_notes(client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM) -> None:
    tenant, _ = await _setup(client, queue)
    llm.script(
        fake.tool(
            "actualizar_cliente",
            {"telefono": "+54 9 11 5555-1234", "nombre": "Marta", "nota": "Prefiere los martes"},
        ),
        fake.tool("buscar_cliente", {"texto": "mar"}),
        fake.text("Listo."),
    )
    await _say(client, queue, tenant, "Marta prefiere los martes", mode="interno")
    found = _last_result(llm)["content"]
    assert "Marta +5491155551234" in found and "Prefiere los martes" in found


async def test_reminders_and_learned_tasks_run_on_schedule(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, owner = await _setup(client, queue)
    soon = (datetime.now(TZ) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
    llm.script(
        fake.tool("crear_recordatorio", {"texto": "pagar la luz", "cuando": soon}),
        fake.tool(
            "guardar_tarea",
            {
                "nombre": "Agenda de mañana",
                "instrucciones": "Mirá la agenda de mañana y mandame la lista.",
                "primera_vez": soon,
                "frecuencia": "diaria",
            },
        ),
        fake.text("Listo."),
    )
    await _say(client, queue, tenant, "recordame pagar la luz y todos los días...", mode="interno")

    llm.script(fake.text("Mañana tenés 3 turnos."))
    counts = await run_due_jobs(queue)
    assert counts.get("ok") == 1 and counts.get("respondida") == 1
    assert "Tarea programada «Agenda de mañana»" in str(llm.agent_requests[-1].messages[-1])

    bodies = [m.body for m in await _messages(tenant.id, await _internal_conv(tenant.id, owner.id))]
    assert "⏰ Recordatorio: pagar la luz" in bodies
    assert bodies[-1] == "Mañana tenés 3 turnos."

    async with scoped_session(tenant_id=tenant.id) as s:
        jobs = {j.kind: j for j in (await s.execute(select(ScheduledJob))).scalars()}
    assert jobs["reminder"].is_active is False
    assert jobs["recipe"].is_active is True
    assert jobs["recipe"].next_run_at is not None
    assert jobs["recipe"].next_run_at > datetime.now(UTC)

    # Una segunda pasada no repite nada.
    assert await run_due_jobs(queue) == {}


def test_next_run() -> None:
    base = datetime(2026, 1, 31, 9, 0, tzinfo=UTC)
    now = datetime(2026, 2, 1, tzinfo=UTC)
    assert next_run(base, "una_vez", now) is None
    assert next_run(base, "diaria", now) == datetime(2026, 2, 1, 9, 0, tzinfo=UTC)
    assert next_run(base, "semanal", now) == datetime(2026, 2, 7, 9, 0, tzinfo=UTC)
    assert next_run(base, "mensual", now) == datetime(2026, 2, 28, 9, 0, tzinfo=UTC)
