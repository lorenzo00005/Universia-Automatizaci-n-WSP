"""Handoff humano, ventana de 24 h, visibilidad por rol y plantillas."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.channels.base import OutboundMessage
from app.channels.registry import get_adapter, set_adapter
from app.core.db import scoped_session
from app.domains.messaging.jobs import process_message
from app.domains.messaging.service import OutsideServiceWindowError, send
from app.models import Conversation, Message
from tests import fake_llm as fake
from tests.conftest import FakeQueue
from tests.fake_llm import ScriptedLLM
from tests.helpers import add_member, login, make_business_channel, make_tenant, make_user
from tests.whatsapp_payloads import signed, text_msg, wrap


class RecordingAdapter:
    kind = "whatsapp"

    def __init__(self) -> None:
        self.sent: list[OutboundMessage] = []

    async def send(self, *, external_id: str, token: str | None, msg: OutboundMessage) -> str:
        self.sent.append(msg)
        return f"wamid.out{len(self.sent)}"


@pytest.fixture
def wa() -> Any:
    original = get_adapter("whatsapp")
    adapter = RecordingAdapter()
    set_adapter("whatsapp", adapter)
    yield adapter
    set_adapter("whatsapp", original)


async def _incoming(client: AsyncClient, pnid: str, phone: str, text: str) -> None:
    body, headers = signed(wrap(pnid, [text_msg(phone, text)]))
    assert (
        await client.post("/webhooks/whatsapp", content=body, headers=headers)
    ).status_code == 200


async def test_bot_replies_then_owner_takes_over(
    client: AsyncClient, queue: FakeQueue, wa: RecordingAdapter, llm: ScriptedLLM
) -> None:
    llm.script(fake.route("saludo"), fake.text("¡Hola! ¿En qué te ayudo?"))
    tenant = await make_tenant()
    channel = await make_business_channel(tenant.id)
    owner = await make_user()
    await add_member(tenant.id, owner.id, "owner")
    await login(client, queue, owner)

    await _incoming(client, channel.external_id, "+5491155550001", "hola")
    _, kwargs = queue.jobs[-1]
    assert await process_message({"queue": queue}, **kwargs) == "replied"
    assert wa.sent[-1].to == "+5491155550001"

    convs = (await client.get(f"/tenants/{tenant.id}/conversations")).json()
    conv_id = convs[0]["id"]
    assert convs[0]["status"] == "bot"

    r = await client.post(f"/tenants/{tenant.id}/conversations/{conv_id}/takeover")
    assert r.json() == {"status": "human"}

    # Con la charla tomada, el bot no se encola ni responde.
    jobs_before = len(queue.jobs)
    await _incoming(client, channel.external_id, "+5491155550001", "¿hay alguien?")
    assert len(queue.jobs) == jobs_before

    r = await client.post(
        f"/tenants/{tenant.id}/conversations/{conv_id}/messages", json={"text": "Hola, soy Ana"}
    )
    assert r.status_code == 201
    assert wa.sent[-1].text == "Hola, soy Ana"

    await client.post(f"/tenants/{tenant.id}/conversations/{conv_id}/release")
    await _incoming(client, channel.external_id, "+5491155550001", "gracias")
    assert len(queue.jobs) == jobs_before + 1

    msgs = (await client.get(f"/tenants/{tenant.id}/conversations/{conv_id}/messages")).json()
    assert [m["direction"] for m in msgs][:3] == ["in", "out", "in"]


async def test_human_reply_requires_takeover(client: AsyncClient, queue: FakeQueue) -> None:
    tenant = await make_tenant()
    channel = await make_business_channel(tenant.id)
    owner = await make_user()
    await add_member(tenant.id, owner.id, "owner")
    await login(client, queue, owner)
    await _incoming(client, channel.external_id, "+5491155550002", "hola")
    conv_id = (await client.get(f"/tenants/{tenant.id}/conversations")).json()[0]["id"]
    r = await client.post(
        f"/tenants/{tenant.id}/conversations/{conv_id}/messages", json={"text": "hola"}
    )
    assert r.status_code == 409


async def test_24h_window_only_allows_templates(wa: RecordingAdapter) -> None:
    tenant = await make_tenant()
    channel = await make_business_channel(tenant.id)
    async with scoped_session(tenant_id=tenant.id) as s:
        conv = Conversation(
            tenant_id=tenant.id,
            channel_id=channel.id,
            service_window_ends_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        s.add(conv)
        await s.flush()
        with pytest.raises(OutsideServiceWindowError):
            await send(s, conv, OutboundMessage(to="+5491100000000", text="hola"))
        msg = await send(
            s, conv, OutboundMessage(to="+5491100000000", template_name="recordatorio_turno")
        )
        assert msg.kind == "template"
    assert wa.sent[-1].template_name == "recordatorio_turno"


async def test_employee_without_permission_cannot_take_over(
    client: AsyncClient, queue: FakeQueue
) -> None:
    tenant = await make_tenant()
    channel = await make_business_channel(tenant.id)
    seller = await make_user()
    await add_member(tenant.id, seller.id, "employee", denied_permissions=["conversaciones.tomar"])
    await _incoming(client, channel.external_id, "+5491155550003", "hola")
    await login(client, queue, seller)

    # No ve charlas de clientes ni puede tomarlas.
    assert (await client.get(f"/tenants/{tenant.id}/conversations")).json() == []
    async with scoped_session(tenant_id=tenant.id) as s:
        conv_id = (await s.execute(select(Conversation.id))).scalar_one()
    r = await client.post(f"/tenants/{tenant.id}/conversations/{conv_id}/takeover")
    assert r.status_code == 403


async def test_templates_crud(client: AsyncClient, queue: FakeQueue) -> None:
    tenant = await make_tenant()
    owner = await make_user()
    await add_member(tenant.id, owner.id, "owner")
    await login(client, queue, owner)
    body = {
        "name": "recordatorio_turno",
        "category": "utility",
        "body": "Hola {{1}}, te recordamos tu turno de mañana a las {{2}}.",
    }
    r = await client.post(f"/tenants/{tenant.id}/templates", json=body)
    assert r.status_code == 201
    assert r.json()["status"] == "draft"
    assert (await client.post(f"/tenants/{tenant.id}/templates", json=body)).status_code == 409
    listed = (await client.get(f"/tenants/{tenant.id}/templates")).json()
    assert [t["name"] for t in listed] == ["recordatorio_turno"]


async def test_outgoing_messages_are_metered(wa: RecordingAdapter) -> None:
    from app.models import UsageEvent

    tenant = await make_tenant()
    channel = await make_business_channel(tenant.id)
    async with scoped_session(tenant_id=tenant.id) as s:
        conv = Conversation(
            tenant_id=tenant.id,
            channel_id=channel.id,
            service_window_ends_at=datetime.now(UTC) + timedelta(hours=1),
        )
        s.add(conv)
        await s.flush()
        await send(s, conv, OutboundMessage(to="+5491100000000", text="hola"))
    async with scoped_session(tenant_id=tenant.id) as s:
        metrics = (await s.execute(select(UsageEvent.metric))).scalars().all()
        stored = (await s.execute(select(Message.direction))).scalars().all()
    assert metrics == ["mensajes.salientes"]
    assert stored == ["out"]
