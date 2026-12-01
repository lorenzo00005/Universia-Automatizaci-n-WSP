from app.channels.base import ChannelAdapter
from app.channels.simulator import SimulatorAdapter
from app.channels.whatsapp import WhatsAppCloudAdapter

_ADAPTERS: dict[str, ChannelAdapter] = {
    "whatsapp": WhatsAppCloudAdapter(),
    "simulator": SimulatorAdapter(),
}


def get_adapter(kind: str) -> ChannelAdapter:
    try:
        return _ADAPTERS[kind]
    except KeyError as exc:
        raise ValueError(f"Canal sin adaptador: {kind}") from exc


def set_adapter(kind: str, adapter: ChannelAdapter) -> None:
    """Para tests: reemplaza un adaptador."""
    _ADAPTERS[kind] = adapter
