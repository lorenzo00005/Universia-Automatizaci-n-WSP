"""Fotos de comprobantes, PDFs y audios por el simulador."""

import base64
from collections.abc import Iterator

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.agent import stt
from app.core.db import scoped_session
from app.domains.messaging.jobs import process_message
from app.models import FinanceEntry, Message, UsageEvent
from tests import fake_llm as fake
from tests.conftest import FakeQueue
from tests.fake_llm import ScriptedLLM
from tests.test_agent import _setup

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


class FakeTranscriber:
    async def transcribe(self, data: bytes, mime: str) -> tuple[str, float]:
        return "quiero sacar un turno para el viernes", 3.5


@pytest.fixture
def whisper() -> Iterator[FakeTranscriber]:
    fake_stt = FakeTranscriber()
    stt.set_transcriber(fake_stt)
    yield fake_stt
    stt.set_transcriber(None)


async def _upload(
    client: AsyncClient,
    queue: FakeQueue,
    tenant_id: object,
    data: bytes,
    mime: str,
    *,
    mode: str = "interno",
    text: str = "",
) -> str:
    r = await client.post(
        f"/tenants/{tenant_id}/simulator/media",
        data={"mode": mode, "text": text, "phone": "5491166660000", "name": "Juan"},
        files={"file": ("archivo", data, mime)},
    )
    assert r.status_code == 201, r.text
    await process_message({"queue": queue}, **queue.jobs[-1][1])
    return str(r.json()["message_id"])


async def test_receipt_photo_becomes_an_expense(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _setup(client, queue)
    llm.script(
        fake.tool(
            "registrar_movimiento",
            {"tipo": "gasto", "monto": "8300", "categoria": "insumos", "contraparte": "Kiosco"},
        ),
        fake.text("Registré el gasto de $8.300 en Kiosco."),
    )
    await _upload(client, queue, tenant.id, PNG, "image/png", text="anotá esto")

    content = llm.agent_requests[0].messages[-2]["content"]
    assert content[0]["type"] == "image"
    assert content[0]["source"]["media_type"] == "image/png"
    assert base64.b64decode(content[0]["source"]["data"]) == PNG
    assert content[-1]["text"].startswith("anotá esto")
    async with scoped_session(tenant_id=tenant.id) as s:
        entry = (await s.execute(select(FinanceEntry))).scalar_one()
    assert entry.source == "comprobante" and entry.message_id is not None


async def test_pdf_goes_as_document(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    tenant, _ = await _setup(client, queue)
    llm.script(fake.text("Es una factura de luz."))
    await _upload(client, queue, tenant.id, PDF, "application/pdf")
    block = llm.agent_requests[0].messages[-2]["content"][0]
    assert block["type"] == "document"
    assert block["source"]["media_type"] == "application/pdf"


async def test_audio_is_transcribed(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM, whisper: FakeTranscriber
) -> None:
    tenant, _ = await _setup(client, queue)
    llm.script(fake.route("turno"), fake.text("¡Dale! ¿A qué hora te queda bien?"))
    message_id = await _upload(client, queue, tenant.id, b"OggS-audio", "audio/ogg", mode="cliente")

    router_req = llm.requests[0]
    assert router_req.messages[0]["content"] == "🎤 quiero sacar un turno para el viernes"
    async with scoped_session(tenant_id=tenant.id) as s:
        msg = await s.get(Message, message_id)
        usage = (
            await s.execute(select(UsageEvent).where(UsageEvent.metric == "stt.segundos"))
        ).scalar_one()
    assert msg is not None and msg.body.startswith("🎤 quiero sacar")
    assert float(usage.quantity) == 3.5


async def test_audio_without_transcriber_asks_to_write(
    client: AsyncClient, queue: FakeQueue, llm: ScriptedLLM
) -> None:
    stt.set_transcriber(None)
    tenant, _ = await _setup(client, queue)
    llm.script(fake.text("¿Me lo escribís?"))
    await _upload(client, queue, tenant.id, b"OggS-audio", "audio/ogg")
    assert "no pude escuchar" in str(llm.agent_requests[0].messages[-2]["content"])
