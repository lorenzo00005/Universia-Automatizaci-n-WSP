"""Transcripción de audios con Whisper local (faster-whisper).

Corre en el worker, en CPU. El modelo se baja la primera vez (queda en ~/.cache). Si la
dependencia no está instalada o STT_MODEL está vacío, no se transcribe.
"""

import asyncio
import tempfile
from typing import Any, Protocol

import structlog

from app.core.config import get_settings

log = structlog.get_logger()


class Transcriber(Protocol):
    async def transcribe(self, data: bytes, mime: str) -> tuple[str, float]:
        """Texto y duración en segundos."""
        ...


class WhisperTranscriber:
    def __init__(self, model_size: str) -> None:
        self.model_size = model_size
        self._model: Any = None

    def _run(self, data: bytes) -> tuple[str, float]:
        from faster_whisper import WhisperModel

        if self._model is None:
            log.info("whisper_loading", model=self.model_size)
            self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
        with tempfile.NamedTemporaryFile(suffix=".audio") as tmp:
            tmp.write(data)
            tmp.flush()
            segments, info = self._model.transcribe(tmp.name, language="es", vad_filter=True)
            text = " ".join(seg.text.strip() for seg in segments).strip()
        return text, float(info.duration)

    async def transcribe(self, data: bytes, mime: str) -> tuple[str, float]:
        return await asyncio.to_thread(self._run, data)


_transcriber: Transcriber | None = None
_resolved = False


def get_transcriber() -> Transcriber | None:
    global _transcriber, _resolved
    if not _resolved:
        _resolved = True
        size = get_settings().stt_model
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            size = ""
        _transcriber = WhisperTranscriber(size) if size else None
    return _transcriber


def set_transcriber(transcriber: Transcriber | None) -> None:
    """Para tests."""
    global _transcriber, _resolved
    _transcriber, _resolved = transcriber, True
