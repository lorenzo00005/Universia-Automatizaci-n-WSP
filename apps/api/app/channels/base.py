"""Contrato común de los canales de mensajería.

Cada canal (WhatsApp, simulador y, más adelante, Instagram, email o webchat) traduce sus
mensajes a `InboundMessage` y sabe enviar un `OutboundMessage`. El resto del sistema
(orquestador, agente, aprobaciones) no sabe de qué canal viene el mensaje.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

InboundKind = Literal[
    "text", "audio", "image", "document", "video", "location", "interactive", "unsupported"
]


@dataclass
class InboundMessage:
    channel_kind: str
    channel_external_id: str  # phone_number_id en WhatsApp
    external_id: str  # message_id del proveedor (idempotencia)
    from_phone: str
    kind: InboundKind
    timestamp: datetime
    text: str = ""
    from_name: str = ""
    media_id: str | None = None
    media_mime: str | None = None
    media_url: str | None = None  # clave en el storage si ya está guardado (simulador)
    reply_id: str | None = None  # id del botón o fila elegida
    location: dict[str, Any] | None = None
    referral: dict[str, Any] | None = None  # click-to-WhatsApp desde un anuncio
    sender_user_id: uuid.UUID | None = None  # sólo simulador: usuario logueado
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class Button:
    id: str
    title: str  # WhatsApp: máx. 20 caracteres


@dataclass
class OutboundMessage:
    to: str
    text: str = ""
    buttons: list[Button] = field(default_factory=list)  # máx. 3
    list_button: str | None = None  # texto del botón que abre la lista
    list_rows: list[Button] = field(default_factory=list)  # máx. 10
    template_name: str | None = None
    template_language: str = "es_AR"
    template_params: list[str] = field(default_factory=list)

    @property
    def kind(self) -> str:
        if self.template_name:
            return "template"
        if self.buttons:
            return "buttons"
        if self.list_rows:
            return "list"
        return "text"


class ChannelAdapter(Protocol):
    kind: str

    async def send(self, *, external_id: str, token: str | None, msg: OutboundMessage) -> str:
        """Envía y devuelve el id del mensaje en el proveedor."""
        ...
