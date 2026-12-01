"""WhatsApp Business Cloud API (Meta): firma del webhook, parseo y envío."""

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any

import httpx

from app.channels.base import InboundKind, InboundMessage, OutboundMessage
from app.core.config import get_settings

MAX_BUTTONS = 3
MAX_BUTTON_TITLE = 20
MAX_LIST_ROWS = 10


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Valida `X-Hub-Signature-256: sha256=<hmac>` con el app secret de Meta."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def _ts(value: str | None) -> datetime:
    return datetime.fromtimestamp(int(value), UTC) if value else datetime.now(UTC)


def _parse_message(
    phone_number_id: str, msg: dict[str, Any], names: dict[str, str]
) -> InboundMessage:
    mtype = msg.get("type", "unsupported")
    base = InboundMessage(
        channel_kind="whatsapp",
        channel_external_id=phone_number_id,
        external_id=msg["id"],
        from_phone="+" + msg["from"].lstrip("+"),
        from_name=names.get(msg["from"], ""),
        kind="unsupported",
        timestamp=_ts(msg.get("timestamp")),
        referral=msg.get("referral"),
        raw=msg,
    )
    kind: InboundKind
    if mtype == "text":
        kind, base.text = "text", msg["text"].get("body", "")
    elif mtype in ("audio", "image", "document", "video"):
        kind = mtype
        media = msg[mtype]
        base.media_id, base.media_mime = media.get("id"), media.get("mime_type")
        base.text = media.get("caption", "")
    elif mtype == "location":
        kind, base.location = "location", msg["location"]
        base.text = msg["location"].get("name", "") or msg["location"].get("address", "")
    elif mtype == "interactive":
        kind = "interactive"
        inter = msg["interactive"]
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        base.reply_id, base.text = reply.get("id"), reply.get("title", "")
    elif mtype == "button":  # respuesta rápida de una plantilla
        kind = "interactive"
        base.reply_id, base.text = msg["button"].get("payload"), msg["button"].get("text", "")
    else:
        kind = "unsupported"
    base.kind = kind
    return base


def parse_webhook(payload: dict[str, Any]) -> tuple[list[InboundMessage], list[dict[str, Any]]]:
    """Devuelve (mensajes entrantes, actualizaciones de estado) del payload de Meta."""
    messages: list[InboundMessage] = []
    statuses: list[dict[str, Any]] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            pnid = value.get("metadata", {}).get("phone_number_id", "")
            names = {
                c.get("wa_id", ""): c.get("profile", {}).get("name", "")
                for c in value.get("contacts", [])
            }
            for msg in value.get("messages", []):
                messages.append(_parse_message(pnid, msg, names))
            for status in value.get("statuses", []):
                statuses.append({**status, "phone_number_id": pnid})
    return messages, statuses


def build_payload(msg: OutboundMessage) -> dict[str, Any]:
    """Arma el cuerpo de `POST /{phone_number_id}/messages`."""
    base: dict[str, Any] = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": msg.to.lstrip("+"),
    }
    if msg.template_name:
        components = []
        if msg.template_params:
            components.append(
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": p} for p in msg.template_params],
                }
            )
        return {
            **base,
            "type": "template",
            "template": {
                "name": msg.template_name,
                "language": {"code": msg.template_language},
                "components": components,
            },
        }
    if msg.buttons:
        buttons = msg.buttons[:MAX_BUTTONS]
        return {
            **base,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": msg.text},
                "action": {
                    "buttons": [
                        {
                            "type": "reply",
                            "reply": {"id": b.id, "title": b.title[:MAX_BUTTON_TITLE]},
                        }
                        for b in buttons
                    ]
                },
            },
        }
    if msg.list_rows:
        return {
            **base,
            "type": "interactive",
            "interactive": {
                "type": "list",
                "body": {"text": msg.text},
                "action": {
                    "button": (msg.list_button or "Ver opciones")[:MAX_BUTTON_TITLE],
                    "sections": [
                        {
                            "title": "Opciones",
                            "rows": [
                                {"id": r.id, "title": r.title[:24]}
                                for r in msg.list_rows[:MAX_LIST_ROWS]
                            ],
                        }
                    ],
                },
            },
        }
    return {**base, "type": "text", "text": {"body": msg.text, "preview_url": False}}


class WhatsAppCloudAdapter:
    kind = "whatsapp"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

    async def send(self, *, external_id: str, token: str | None, msg: OutboundMessage) -> str:
        if not token:
            raise RuntimeError("El canal de WhatsApp no tiene token configurado.")
        settings = get_settings()
        url = f"{settings.meta_graph_url}/{settings.meta_graph_version}/{external_id}/messages"
        client = self._client or httpx.AsyncClient(timeout=15)
        try:
            resp = await client.post(
                url, json=build_payload(msg), headers={"Authorization": f"Bearer {token}"}
            )
            resp.raise_for_status()
            return str(resp.json()["messages"][0]["id"])
        finally:
            if self._client is None:
                await client.aclose()
