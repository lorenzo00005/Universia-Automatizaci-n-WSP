"""Payloads de ejemplo con la forma que manda Meta al webhook."""

import hashlib
import hmac
import json
import time
import uuid
from typing import Any


def wrap(pnid: str, messages: list[dict[str, Any]], *, name: str = "Cliente") -> dict[str, Any]:
    contacts = [{"wa_id": m["from"], "profile": {"name": name}} for m in messages]
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_ID",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "5491100000000",
                                "phone_number_id": pnid,
                            },
                            "contacts": contacts,
                            "messages": messages,
                        },
                    }
                ],
            }
        ],
    }


def text_msg(phone: str, body: str, msg_id: str | None = None) -> dict[str, Any]:
    return {
        "from": phone.lstrip("+"),
        "id": msg_id or f"wamid.{uuid.uuid4().hex}",
        "timestamp": str(int(time.time())),
        "type": "text",
        "text": {"body": body},
    }


def statuses(pnid: str, msg_id: str, status: str) -> dict[str, Any]:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_ID",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": pnid},
                            "statuses": [
                                {"id": msg_id, "status": status, "timestamp": str(int(time.time()))}
                            ],
                        },
                    }
                ],
            }
        ],
    }


def signed(
    payload: dict[str, Any], secret: str = "secreto-de-prueba"
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Hub-Signature-256": f"sha256={sig}", "Content-Type": "application/json"}
