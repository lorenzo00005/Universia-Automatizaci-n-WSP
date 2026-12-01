"""Simulador: el circuito completo sin Meta, desde la API y desde la consola."""

from httpx import AsyncClient

from app.agent.orchestrator import MSG_CLIENT_WAIT, MSG_NO_KEY
from app.domains.messaging.jobs import process_message
from app.simulator_cli import run
from tests.conftest import FakeQueue
from tests.helpers import add_member, login, make_tenant, make_user


async def test_simulate_internal_and_customer(client: AsyncClient, queue: FakeQueue) -> None:
    tenant = await make_tenant()
    owner = await make_user(name="Lola")
    await add_member(tenant.id, owner.id, "owner")
    await login(client, queue, owner)

    r = await client.post(
        f"/tenants/{tenant.id}/simulator/messages", json={"mode": "interno", "text": "hola"}
    )
    assert r.status_code == 201
    internal_conv = r.json()["conversation_id"]
    await process_message({"queue": queue}, **queue.jobs[-1][1])

    r = await client.post(
        f"/tenants/{tenant.id}/simulator/messages",
        json={"mode": "cliente", "text": "¿abren hoy?", "phone": "5491166660000", "name": "Juan"},
    )
    customer_conv = r.json()["conversation_id"]
    await process_message({"queue": queue}, **queue.jobs[-1][1])
    assert customer_conv != internal_conv

    msgs = (await client.get(f"/tenants/{tenant.id}/conversations/{internal_conv}/messages")).json()
    assert [(m["direction"], m["body"]) for m in msgs][:2] == [
        ("in", "hola"),
        ("out", MSG_NO_KEY),
    ]
    # El aviso de la derivación del cliente le llega a la dueña por la línea interna.
    assert msgs[2]["body"].startswith("🙋 Juan (+5491166660000) necesita")
    convs = {c["id"]: c for c in (await client.get(f"/tenants/{tenant.id}/conversations")).json()}
    assert convs[customer_conv]["title"] == "Juan"
    assert convs[customer_conv]["purpose"] == "business"
    # Sin API key, el cliente queda derivado a una persona.
    assert convs[customer_conv]["status"] == "human"
    assert convs[internal_conv]["purpose"] == "internal"


async def test_employee_only_sees_own_internal_chat(client: AsyncClient, queue: FakeQueue) -> None:
    tenant = await make_tenant()
    owner = await make_user()
    employee = await make_user()
    await add_member(tenant.id, owner.id, "owner")
    await add_member(tenant.id, employee.id, "employee")

    await login(client, queue, owner)
    await client.post(
        f"/tenants/{tenant.id}/simulator/messages", json={"mode": "interno", "text": "finanzas"}
    )
    await login(client, queue, employee)
    await client.post(
        f"/tenants/{tenant.id}/simulator/messages", json={"mode": "interno", "text": "agenda"}
    )
    convs = (await client.get(f"/tenants/{tenant.id}/conversations")).json()
    assert len(convs) == 1


async def test_cli_runs_inline(capsys) -> None:  # type: ignore[no-untyped-def]
    tenant = await make_tenant()
    await run(tenant.slug, "cliente", "hola", "+5491177770000", None)
    assert MSG_CLIENT_WAIT in capsys.readouterr().out
