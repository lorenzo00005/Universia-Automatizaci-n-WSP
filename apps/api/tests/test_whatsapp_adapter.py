"""Parseo, firma y armado de mensajes de WhatsApp Cloud API (sin red)."""

import json

import httpx
import pytest

from app.channels.base import Button, OutboundMessage
from app.channels.whatsapp import (
    WhatsAppCloudAdapter,
    build_payload,
    parse_webhook,
    verify_signature,
)
from tests.whatsapp_payloads import signed, text_msg, wrap


def test_signature() -> None:
    body, headers = signed({"hola": 1})
    assert verify_signature("secreto-de-prueba", body, headers["X-Hub-Signature-256"])
    assert not verify_signature("otro", body, headers["X-Hub-Signature-256"])
    assert not verify_signature("secreto-de-prueba", body + b" ", headers["X-Hub-Signature-256"])
    assert not verify_signature("secreto-de-prueba", body, None)
    assert not verify_signature("", body, headers["X-Hub-Signature-256"])


@pytest.mark.parametrize(
    ("raw", "kind", "text", "extra"),
    [
        ({"type": "text", "text": {"body": "hola"}}, "text", "hola", {}),
        (
            {"type": "audio", "audio": {"id": "m1", "mime_type": "audio/ogg"}},
            "audio",
            "",
            {"media_id": "m1", "media_mime": "audio/ogg"},
        ),
        (
            {
                "type": "image",
                "image": {"id": "m2", "mime_type": "image/jpeg", "caption": "ticket"},
            },
            "image",
            "ticket",
            {"media_id": "m2"},
        ),
        (
            {"type": "document", "document": {"id": "m3", "mime_type": "application/pdf"}},
            "document",
            "",
            {"media_id": "m3"},
        ),
        (
            {
                "type": "location",
                "location": {"latitude": -34.6, "longitude": -58.4, "name": "Local"},
            },
            "location",
            "Local",
            {},
        ),
        (
            {
                "type": "interactive",
                "interactive": {
                    "type": "button_reply",
                    "button_reply": {"id": "aprobar:1", "title": "Aprobar"},
                },
            },
            "interactive",
            "Aprobar",
            {"reply_id": "aprobar:1"},
        ),
        (
            {
                "type": "interactive",
                "interactive": {
                    "type": "list_reply",
                    "list_reply": {"id": "turno:10", "title": "10:00"},
                },
            },
            "interactive",
            "10:00",
            {"reply_id": "turno:10"},
        ),
        (
            {"type": "button", "button": {"payload": "recordatorio:si", "text": "Sí"}},
            "interactive",
            "Sí",
            {"reply_id": "recordatorio:si"},
        ),
        ({"type": "sticker", "sticker": {"id": "s"}}, "unsupported", "", {}),
    ],
)
def test_parse_message_types(raw: dict, kind: str, text: str, extra: dict) -> None:  # type: ignore[type-arg]
    msg = {"from": "5491112345678", "id": "wamid.X", "timestamp": "1700000000", **raw}
    messages, statuses = parse_webhook(wrap("pnid-1", [msg], name="Ana"))
    assert statuses == []
    (m,) = messages
    assert m.kind == kind
    assert m.text == text
    assert m.from_phone == "+5491112345678"
    assert m.from_name == "Ana"
    assert m.channel_external_id == "pnid-1"
    for key, value in extra.items():
        assert getattr(m, key) == value


def test_referral_from_ad_is_kept() -> None:
    msg = text_msg("+5491100000001", "vi el anuncio")
    msg["referral"] = {"source_type": "ad", "source_id": "123"}
    (m,), _ = parse_webhook(wrap("p", [msg]))
    assert m.referral == {"source_type": "ad", "source_id": "123"}


def test_build_text_buttons_list_and_template() -> None:
    assert build_payload(OutboundMessage(to="+549111", text="hola"))["text"]["body"] == "hola"

    buttons = build_payload(
        OutboundMessage(
            to="549111",
            text="¿Aprobás?",
            buttons=[Button(str(i), f"Opción número {i} muy larga") for i in range(5)],
        )
    )
    actions = buttons["interactive"]["action"]["buttons"]
    assert len(actions) == 3  # límite de WhatsApp
    assert all(len(b["reply"]["title"]) <= 20 for b in actions)

    lst = build_payload(
        OutboundMessage(to="1", text="Elegí", list_rows=[Button(str(i), "x") for i in range(12)])
    )
    assert len(lst["interactive"]["action"]["sections"][0]["rows"]) == 10

    tpl = build_payload(
        OutboundMessage(to="1", template_name="recordatorio_turno", template_params=["Ana", "10"])
    )
    assert tpl["type"] == "template"
    assert tpl["template"]["components"][0]["parameters"][1]["text"] == "10"


async def test_send_calls_graph_api() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"messages": [{"id": "wamid.OUT"}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = WhatsAppCloudAdapter(client)
    out_id = await adapter.send(
        external_id="pnid-9", token="tok", msg=OutboundMessage(to="+549111", text="hola")
    )
    assert out_id == "wamid.OUT"
    assert seen["url"].endswith("/pnid-9/messages")  # type: ignore[union-attr]
    assert seen["auth"] == "Bearer tok"
    await client.aclose()
