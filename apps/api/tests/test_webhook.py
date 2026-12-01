"""Webhook de WhatsApp de punta a punta (sin red: Meta simulado)."""

from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.db import scoped_session
from app.models import Contact, Conversation, Message
from tests.conftest import FakeQueue
from tests.helpers import (
    add_member,
    make_business_channel,
    make_tenant,
    make_user,
    set_phone,
    unique_phone,
)
from tests.whatsapp_payloads import signed, statuses, text_msg, wrap


async def test_verify_handshake(client: AsyncClient) -> None:
    params = {"hub.mode": "subscribe", "hub.verify_token": "verificar-123", "hub.challenge": "42"}
    r = await client.get("/webhooks/whatsapp", params=params)
    assert r.status_code == 200
    assert r.text == "42"
    params["hub.verify_token"] = "otro"
    assert (await client.get("/webhooks/whatsapp", params=params)).status_code == 403


async def test_rejects_bad_signature(client: AsyncClient, queue: FakeQueue) -> None:
    body, headers = signed(wrap("x", [text_msg("+5491100000000", "hola")]), secret="mala")
    r = await client.post("/webhooks/whatsapp", content=body, headers=headers)
    assert r.status_code == 401
    assert queue.jobs == []


async def test_business_message_creates_contact_and_is_idempotent(
    client: AsyncClient, queue: FakeQueue
) -> None:
    tenant = await make_tenant()
    channel = await make_business_channel(tenant.id)
    phone = unique_phone()
    payload = wrap(channel.external_id, [text_msg(phone, "¿Abren el sábado?", "wamid.DUP1")])
    body, headers = signed(payload)

    for _ in range(2):  # Meta reintenta: el segundo no tiene que duplicar nada
        r = await client.post("/webhooks/whatsapp", content=body, headers=headers)
        assert r.status_code == 200

    async with scoped_session(tenant_id=tenant.id) as s:
        contact = (await s.execute(select(Contact).where(Contact.phone == phone))).scalar_one()
        assert contact.name == "Cliente"
        count = (await s.execute(select(func.count()).select_from(Message))).scalar_one()
        conv = (await s.execute(select(Conversation))).scalar_one()
    assert count == 1
    assert conv.service_window_ends_at is not None
    assert [j for j, _ in queue.jobs] == ["process_message"]


async def test_unknown_number_is_ignored(client: AsyncClient, queue: FakeQueue) -> None:
    body, headers = signed(wrap("pnid-que-no-existe", [text_msg("+5491100000000", "hola")]))
    r = await client.post("/webhooks/whatsapp", content=body, headers=headers)
    assert r.status_code == 200
    assert queue.jobs == []


async def test_internal_line_identifies_member_by_phone(
    client: AsyncClient, queue: FakeQueue
) -> None:
    tenant = await make_tenant()
    owner = await make_user(name="Dueña")
    await add_member(tenant.id, owner.id, "owner")
    await set_phone(owner, unique_phone())

    body, headers = signed(wrap("pnid-interno", [text_msg(owner.phone or "", "agendame algo")]))
    assert (
        await client.post("/webhooks/whatsapp", content=body, headers=headers)
    ).status_code == 200

    async with scoped_session(tenant_id=tenant.id) as s:
        conv = (await s.execute(select(Conversation))).scalar_one()
    assert conv.user_id == owner.id
    assert conv.contact_id is None
    assert len(queue.jobs) == 1

    # Un teléfono que no es del equipo no entra a la línea interna.
    body, headers = signed(wrap("pnid-interno", [text_msg(unique_phone(), "hola")]))
    assert (
        await client.post("/webhooks/whatsapp", content=body, headers=headers)
    ).status_code == 200
    assert len(queue.jobs) == 1


async def test_status_updates_outgoing_message(client: AsyncClient) -> None:
    tenant = await make_tenant()
    channel = await make_business_channel(tenant.id)
    async with scoped_session(tenant_id=tenant.id) as s:
        conv = Conversation(tenant_id=tenant.id, channel_id=channel.id)
        s.add(conv)
        await s.flush()
        s.add(
            Message(
                tenant_id=tenant.id,
                conversation_id=conv.id,
                external_id="wamid.OUT1",
                direction="out",
                sender="assistant",
                body="hola",
                status="sent",
            )
        )
    body, headers = signed(statuses(channel.external_id, "wamid.OUT1", "read"))
    assert (
        await client.post("/webhooks/whatsapp", content=body, headers=headers)
    ).status_code == 200
    async with scoped_session(tenant_id=tenant.id) as s:
        msg = (
            await s.execute(select(Message).where(Message.external_id == "wamid.OUT1"))
        ).scalar_one()
    assert msg.status == "read"
