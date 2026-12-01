"""Evals del agente contra el modelo real. Corren solo con `make evals` (EVALS=1 y clave).

Cada caso arma un negocio de ejemplo, manda los mensajes por el simulador y revisa qué
herramientas usó el agente y qué respondió. Cuestan plata: unos centavos de dólar por corrida.
"""

import os
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.agent import llm as llm_module
from app.agent.llm import AnthropicProvider, LLMRequest, LLMResponse
from app.core.db import scoped_session
from app.domains.messaging.jobs import process_message
from app.models import Conversation, Message, Tenant
from app.models.conversations import ConversationStatus
from tests.conftest import REAL_ANTHROPIC_API_KEY, FakeQueue
from tests.evals.casos import Case, Observed, check, load
from tests.helpers import add_member, login, make_tenant, make_user

PROFILE, CASES = load()

pytestmark = [
    pytest.mark.evals,
    pytest.mark.skipif(
        not (os.environ.get("EVALS") and REAL_ANTHROPIC_API_KEY),
        reason="Evals con el modelo real: correr con `make evals` y ANTHROPIC_API_KEY en el .env",
    ),
]


class Recorder:
    """Envuelve al proveedor real y anota las herramientas que pide el agente."""

    def __init__(self) -> None:
        self.inner = AnthropicProvider(api_key=REAL_ANTHROPIC_API_KEY)
        self.tools: list[str] = []

    async def complete(self, req: LLMRequest) -> LLMResponse:
        resp = await self.inner.complete(req)
        self.tools += [t["name"] for t in resp.tool_uses]
        return resp


@pytest.fixture
def recorder() -> Any:
    rec = Recorder()
    llm_module.set_provider(rec)
    yield rec
    llm_module.set_provider(None)


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
async def test_case(case: Case, client: AsyncClient, queue: FakeQueue, recorder: Recorder) -> None:
    tenant = await make_tenant(plan=case.plan)
    async with scoped_session(operator=True) as s:
        db = await s.get(Tenant, tenant.id)
        assert db is not None
        db.profile = {**PROFILE, **case.perfil}
    user = await make_user(name="Lola")
    await add_member(tenant.id, user.id, case.rol)
    await login(client, queue, user)

    conv_id = ""
    for text in case.mensajes:
        body = {"mode": case.audiencia, "text": text, "phone": "5491166660000", "name": "Juan"}
        r = await client.post(f"/tenants/{tenant.id}/simulator/messages", json=body)
        assert r.status_code == 201, r.text
        conv_id = r.json()["conversation_id"]
        await process_message({"queue": queue}, **queue.jobs[-1][1])

    async with scoped_session(tenant_id=tenant.id) as s:
        conv = await s.get(Conversation, uuid.UUID(conv_id))
        replies = list(
            (
                await s.execute(
                    select(Message.body)
                    .where(
                        Message.conversation_id == uuid.UUID(conv_id), Message.direction == "out"
                    )
                    .order_by(Message.created_at)
                )
            ).scalars()
        )
    handed_off = conv is not None and conv.status == ConversationStatus.HUMAN
    problems = check(case, Observed(recorder.tools, replies, handed_off))
    assert not problems, f"{problems}\nherramientas: {recorder.tools}\nrespuestas: {replies}"
