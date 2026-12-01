"""Descarga y guardado de archivos de mensajes (fotos, PDFs, audios)."""

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.storage import get_storage, media_key
from app.models import Channel, Message

log = structlog.get_logger()


class MediaError(Exception):
    """No se pudo bajar o leer el archivo."""


async def _download_whatsapp(media_id: str, token: str) -> tuple[bytes, str]:
    settings = get_settings()
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=30) as client:
        meta = await client.get(
            f"{settings.meta_graph_url}/{settings.meta_graph_version}/{media_id}", headers=headers
        )
        meta.raise_for_status()
        info = meta.json()
        data = await client.get(info["url"], headers=headers)
        data.raise_for_status()
        return data.content, str(info.get("mime_type") or "application/octet-stream")


async def load_media(
    session: AsyncSession, channel: Channel, message: Message
) -> tuple[bytes, str] | None:
    """Bytes y tipo MIME del archivo de un mensaje. Lo guarda en el storage la primera vez."""
    mime = str(message.payload.get("media_mime") or "application/octet-stream")
    storage = get_storage()
    if message.media_url:
        return await storage.get(message.media_url), mime
    media_id = message.payload.get("media_id")
    if not media_id or channel.kind != "whatsapp" or not channel.access_token:
        return None
    try:
        data, mime = await _download_whatsapp(str(media_id), channel.access_token)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("media_download_failed", error=str(exc))
        raise MediaError("No se pudo bajar el archivo de WhatsApp.") from exc
    key = media_key(message.tenant_id, mime)
    await storage.put(key, data, mime)
    message.media_url = key
    message.payload = {**message.payload, "media_mime": mime}
    return data, mime
