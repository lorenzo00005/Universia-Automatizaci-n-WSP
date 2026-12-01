"""Puesta en marcha por WhatsApp y modo entrenamiento."""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import select

from app.core.db import scoped_session
from app.domains.messaging.jobs import resume_after_approval
from app.models import Approval, Tenant
from tests import fake_llm as fake
from tests.conftest import FakeQueue
from tests.fake_llm import ScriptedLLM
from tests.helpers import add_member, login, make_tenant, make_user
from tests.test_agent import _internal_conv, _messages, _say


async def _tenant(client: AsyncClient, queue: FakeQueue, **kw: Any) -> tuple[Tenant, Any]:
    tenant = await make_tenant(**kw)
    owner = await make_user(name="Lola")
    await add_member(tenant.id, owner.id, "owner")
    await login(client, queue, owner)
    return tenant, owner


async def test_training_mode_holds_replies_until_owner_approves(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, owner = await _tenant(client, queue, training=True)
    llm.script(fake.route("consulta"), fake.text("Abrimos a las 9."))
    conv_id, outcome = await _say(client, queue, tenant, "¿a qué hora abren?")
    assert outcome == "no_reply"
    assert [m.direction for m in await _messages(tenant.id, conv_id)] == ["in"]

    async with scoped_session(tenant_id=tenant.id) as s:
        approval = (await s.execute(select(Approval))).scalar_one()
    assert approval.kind == "respuesta" and approval.tool_input["texto"] == "Abrimos a las 9."
    notice = (await _messages(tenant.id, await _internal_conv(tenant.id, owner.id)))[-1]
    assert "«Abrimos a las 9.»" in notice.body

    # La dueña la corrige: sale su versión, sin volver a llamar al modelo.
    await _say(
        client, queue, tenant, "Editar", mode="interno", reply_id=f"aprob:{approval.id}:editar"
    )
    await _say(client, queue, tenant, "Abrimos a las 9 en punto 😊", mode="interno")
    calls = len(llm.requests)
    _, kwargs = queue.jobs[-1]
    assert await resume_after_approval({"queue": queue}, **kwargs) == "replied"
    assert len(llm.requests) == calls
    assert (await _messages(tenant.id, conv_id))[-1].body == "Abrimos a las 9 en punto 😊"


async def test_training_mode_rejected_reply_is_not_sent(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _tenant(client, queue, training=True)
    llm.script(fake.route(), fake.text("Te hago 50 % off."))
    conv_id, _ = await _say(client, queue, tenant, "¿hay promo?")
    async with scoped_session(tenant_id=tenant.id) as s:
        approval = (await s.execute(select(Approval))).scalar_one()
    await _say(
        client, queue, tenant, "Rechazar", mode="interno", reply_id=f"aprob:{approval.id}:no"
    )
    _, kwargs = queue.jobs[-1]
    assert await resume_after_approval({"queue": queue}, **kwargs) == "descartada"
    assert [m.direction for m in await _messages(tenant.id, conv_id)] == ["in"]


async def test_owner_sets_up_the_business_by_whatsapp(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _tenant(client, queue, tenant_status="onboarding")
    llm.script(
        fake.tool("terminar_configuracion", {}),
        fake.tool("actualizar_info_negocio", {"campo": "horarios", "valor": "Lun a Vie 9 a 18"}),
        fake.tool(
            "actualizar_info_negocio", {"campo": "servicios_y_precios", "valor": "Consulta $5000"}
        ),
        fake.tool("terminar_configuracion", {}),
        fake.text("¡Listo! Ya estoy configurado."),
    )
    await _say(client, queue, tenant, "hola, empecemos", mode="interno")

    first = llm.agent_requests[0]
    assert "se está configurando" in first.messages[-1]["content"]
    assert "terminar_configuracion" in {t["name"] for t in first.tools}
    # Sin horarios ni precios no deja terminar.
    early = llm.agent_requests[1].messages[-1]["content"][0]
    assert early["is_error"] is True and "horarios" in early["content"]

    async with scoped_session(operator=True) as s:
        db = await s.get(Tenant, tenant.id)
        assert db is not None and db.status == "active"
        assert db.profile["servicios_y_precios"] == "Consulta $5000"
