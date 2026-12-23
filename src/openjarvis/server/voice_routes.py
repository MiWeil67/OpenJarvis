"""Hands-free voice: a WebSocket that waits for "Hey Jarvis", then an order.

The browser streams 16 kHz mono 16-bit PCM. Detection, end-of-speech and
buffering all run on this machine; only the captured order goes to the
configured speech-to-text backend, and nothing is written to disk here.

Client text messages: ``{"type": "listen"}`` captures an order at once,
``{"type": "finish"}`` ends the capture, ``{"type": "reset"}`` returns to
waiting. Server messages: ``ready``, ``wake``, ``captured``,
``command`` (with ``text``), ``silence`` and ``error`` (with ``reason``).
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import threading
import wave
from typing import Any, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from openjarvis.speech import wake_word

logger = logging.getLogger(__name__)

voice_router = APIRouter(tags=["speech"])

_MAX_MESSAGE_BYTES = 64_000  # two seconds; the page sends 80 ms at a time
_MAX_HINT_CHARS = 200
# Without a hint, the small Whisper model hears "éteins" as "est un".
_FRENCH_VERBS = ["éteins", "allume", "mets", "coche"]
_models: Optional[wake_word.WakeWordModels] = None
_models_lock = threading.Lock()


def _load_models() -> wake_word.WakeWordModels:
    global _models
    with _models_lock:
        if _models is None:
            # Fail now rather than on the first word if the VAD is missing.
            from faster_whisper.vad import get_vad_model

            get_vad_model()
            _models = wake_word.WakeWordModels(wake_word.ensure_models())
        return _models


def _make_listener(threshold: float) -> wake_word.VoiceListener:
    stream = wake_word.WakeWordStream(_load_models())
    return wake_word.VoiceListener(stream, threshold=threshold)


def _wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(wake_word.SAMPLE_RATE)
        handle.writeframes(pcm)
    return buffer.getvalue()


def _hints(state: Any, backend: Any, language: str) -> str:
    """Words to expect: names Whisper would otherwise spell by ear.

    Room and reminder names come from what the Jarvis screen last read, and
    are only given to local recognition: they must not leave this machine.
    """
    words = ["Jarvis"]
    if language.lower().startswith("fr"):
        words += _FRENCH_VERBS
    if getattr(backend, "backend_id", "") == "faster-whisper":
        sections = getattr(state, "home_cache", {})
        for name, key, field in (
            ("reminders", "items", "title"),
            ("lights", "rooms", "name"),
        ):
            data = sections.get(name, {}).get("data") or {}
            words += [str(item[field]) for item in data.get(key, [])]
    hints = ""
    for word in words:
        longer = f"{hints}, {word}" if hints else word
        if len(longer) <= _MAX_HINT_CHARS:
            hints = longer
    return hints


def _transcribe(backend: Any, pcm: bytes, language: str, hints: str) -> str:
    extra = {"hotwords": hints} if getattr(backend, "supports_hotwords", False) else {}
    result = backend.transcribe(
        _wav(pcm), format="wav", language=language or None, **extra
    )
    return wake_word.strip_wake_word(result.text)


async def _send_events(
    websocket: WebSocket, backend: Any, language: str, events: list
) -> None:
    for event in events:
        if event.kind != "command":
            await websocket.send_json({"type": event.kind})
            continue
        await websocket.send_json({"type": "captured"})
        try:
            hints = _hints(websocket.app.state, backend, language)
            text = await asyncio.to_thread(
                _transcribe, backend, event.audio, language, hints
            )
        except Exception:
            logger.exception("Voice order transcription failed")
            await websocket.send_json(
                {"type": "error", "reason": "Speech transcription failed"}
            )
            continue
        await websocket.send_json(
            {"type": "command", "text": text} if text else {"type": "silence"}
        )


@voice_router.websocket("/v1/speech/wake")
async def wake_word_stream(websocket: WebSocket):
    """Listen for the wake word on a live microphone stream."""
    from openjarvis.server.auth_middleware import authenticate_websocket

    state = websocket.app.state
    authorized, subprotocol = authenticate_websocket(
        websocket, getattr(state, "api_key", "")
    )
    if not authorized:
        await websocket.close(code=1008)
        return
    await websocket.accept(subprotocol=subprotocol)

    speech = getattr(getattr(state, "config", None), "speech", None)
    language = getattr(speech, "language", "")
    threshold = getattr(speech, "wake_threshold", wake_word.DEFAULT_THRESHOLD)
    backend = getattr(state, "speech_backend", None)
    try:
        if backend is None:
            reason = "Speech backend not configured"
            await websocket.send_json({"type": "error", "reason": reason})
            await websocket.close()
            return
        try:
            listener = await asyncio.to_thread(_make_listener, threshold)
        except Exception as exc:
            logger.warning("Wake word unavailable", exc_info=True)
            reason = (
                "The wake word needs faster-whisper (uv sync --extra desktop)"
                if isinstance(exc, ImportError)
                else "The wake word model could not be downloaded or loaded"
            )
            await websocket.send_json({"type": "error", "reason": reason})
            await websocket.close()
            return
        await websocket.send_json({"type": "ready"})

        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            pcm = message.get("bytes")
            if pcm is not None:
                if len(pcm) > _MAX_MESSAGE_BYTES:
                    await websocket.close(code=1009)
                    return
                events = await asyncio.to_thread(listener.feed, pcm)
            else:
                events = _control(listener, message.get("text") or "")
            await _send_events(websocket, backend, language, events)
    except WebSocketDisconnect:
        return


def _control(listener: wake_word.VoiceListener, raw: str) -> list:
    try:
        kind = json.loads(raw).get("type")
    except (ValueError, AttributeError):
        return []
    if kind == "listen":
        listener.reset()
        listener.listen()
    elif kind == "finish":
        return listener.finish()
    elif kind == "reset":
        listener.reset()
    return []


__all__ = ["voice_router"]
