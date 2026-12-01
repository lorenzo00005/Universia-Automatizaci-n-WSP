"""Simulador por consola: manda un mensaje y muestra la respuesta, sin worker ni Meta.

Uso (dentro del contenedor o con el venv):
  python -m app.simulator_cli --negocio negocio-demo --modo cliente "¿Hasta qué hora abren?"
  python -m app.simulator_cli --negocio negocio-demo --modo interno \
      --email duenio@example.com "Hola"
"""

import argparse
import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.channels.base import InboundMessage
from app.core.db import scoped_session
from app.domains.messaging.jobs import process_message, resume_after_approval
from app.domains.messaging.service import get_or_create_channel, ingest
from app.models import Message, Tenant, User
from app.models.channels import ChannelPurpose


class InlineQueue:
    """Ejecuta los jobs al final, en el mismo proceso."""

    def __init__(self) -> None:
        self.jobs: list[tuple[str, dict[str, Any]]] = []

    async def enqueue(self, job: str, **kwargs: Any) -> None:
        self.jobs.append((job, kwargs))


async def run(slug: str, mode: str, text: str, phone: str, email: str | None) -> None:
    async with scoped_session(operator=True) as session:
        tenant = (await session.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one()
        user = None
        if mode == "interno":
            user = (await session.execute(select(User).where(User.email == email))).scalar_one()
    queue = InlineQueue()
    purpose = ChannelPurpose.INTERNAL if mode == "interno" else ChannelPurpose.BUSINESS
    async with scoped_session(tenant_id=tenant.id) as session:
        channel = await get_or_create_channel(
            session, tenant.id, "simulator", purpose, f"sim-{purpose}"
        )
        result = await ingest(
            session,
            channel,
            InboundMessage(
                channel_kind="simulator",
                channel_external_id=channel.external_id,
                external_id=f"sim-in-{uuid.uuid4().hex}",
                from_phone=(user.phone or phone) if user else phone,
                kind="text",
                text=text,
                timestamp=datetime.now(UTC),
                sender_user_id=user.id if user else None,
            ),
            queue,
        )
    # Corre los jobs en orden, incluidos los que encolan otros jobs.
    while queue.jobs:
        job, kwargs = queue.jobs.pop(0)
        if job == "process_message":
            await process_message({"queue": queue}, **kwargs)
        elif job == "resume_after_approval":
            await resume_after_approval({"queue": queue}, **kwargs)
    async with scoped_session(tenant_id=tenant.id) as session:
        replies = (
            (
                await session.execute(
                    select(Message)
                    .where(
                        Message.conversation_id == result.conversation_id,
                        Message.direction == "out",
                    )
                    .order_by(Message.created_at.desc())
                    .limit(1)
                )
            )
            .scalars()
            .all()
        )
    for reply in replies:
        print(f"Asistente: {reply.body}")
        buttons: list[dict[str, str]] = reply.payload.get("buttons") or []  # type: ignore[assignment]
        for button in buttons:
            print(f"  [{button['title']}]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulador de WhatsApp por consola")
    parser.add_argument("--negocio", required=True, help="slug del negocio")
    parser.add_argument("--modo", choices=["interno", "cliente"], default="cliente")
    parser.add_argument("--telefono", default="+5491100000000")
    parser.add_argument("--email", help="email del miembro (modo interno)")
    parser.add_argument("texto")
    args = parser.parse_args()
    asyncio.run(run(args.negocio, args.modo, args.texto, args.telefono, args.email))


if __name__ == "__main__":
    main()
