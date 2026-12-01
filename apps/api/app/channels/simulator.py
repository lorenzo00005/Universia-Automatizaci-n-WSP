"""Canal simulado: sirve para probar todo sin Meta. Lo enviado sólo queda en la base."""

import uuid

from app.channels.base import OutboundMessage


class SimulatorAdapter:
    kind = "simulator"

    async def send(self, *, external_id: str, token: str | None, msg: OutboundMessage) -> str:
        return f"sim-out-{uuid.uuid4().hex}"
