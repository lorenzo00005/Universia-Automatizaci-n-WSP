"""Métricas del negocio para el dueño y el panel interno."""

from httpx import AsyncClient

from tests import fake_llm as fake
from tests.conftest import FakeQueue
from tests.fake_llm import ScriptedLLM
from tests.helpers import login, make_user
from tests.test_agent import _say, _setup


async def test_metrics_count_messages_intents_and_repeated_questions(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _setup(client, queue)
    for phone in ("5491100000001", "5491100000002"):
        llm.script(fake.route("consulta"), fake.text("Abrimos a las 9."))
        await _say(client, queue, tenant, "¿A qué hora abren mañana?", phone=phone)
    llm.script(fake.route("pide_humano", pide_humano=True))
    await _say(client, queue, tenant, "quiero hablar con alguien", phone="5491100000003")

    r = await client.get(f"/tenants/{tenant.id}/metrics")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["inbound"] == 3 and data["outbound"] >= 3
    assert data["handoffs"] == 1
    assert {"label": "consulta", "count": 2} in data["intents"]
    assert data["repeated_questions"][0] == {"label": "a qué hora abren mañana", "count": 2}
    assert float(data["llm_cost_usd"]) > 0

    operator = await make_user(operator=True)
    await login(client, queue, operator)
    r = await client.get(f"/admin/tenants/{tenant.id}/metrics")
    assert r.status_code == 200 and r.json()["inbound"] == 3
