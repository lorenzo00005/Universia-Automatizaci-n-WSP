"""Simulador: el circuito completo sin Meta, desde la API y desde la consola."""

from httpx import AsyncClient

from app.domains.messaging.jobs import process_message
from app.domains.messaging.responder import PLACEHOLDER_BUSINESS, PLACEHOLDER_INTERNAL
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
    await process_message({}, **queue.jobs[-1][1])

    r = await client.post(
        f"/tenants/{tenant.id}/simulator/messages",
        json={"mode": "cliente", "text": "¿abren hoy?", "phone": "5491166660000", "name": "Juan"},
    )
    customer_conv = r.json()["conversation_id"]
    await process_message({}, **queue.jobs[-1][1])
    assert customer_conv != internal_conv

    msgs = (await client.get(f"/tenants/{tenant.id}/conversations/{internal_conv}/messages")).json()
    assert [(m["direction"], m["body"]) for m in msgs] == [
        ("in", "hola"),
        ("out", PLACEHOLDER_INTERNAL),
    ]
    convs = {c["id"]: c for c in (await client.get(f"/tenants/{tenant.id}/conversations")).json()}
    assert convs[customer_conv]["title"] == "Juan"
    assert convs[customer_conv]["purpose"] == "business"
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
    assert PLACEHOLDER_BUSINESS in capsys.readouterr().out
