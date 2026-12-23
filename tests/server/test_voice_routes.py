"""Tests for the hands-free voice WebSocket."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

fastapi = pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from openjarvis.server import voice_routes  # noqa: E402
from openjarvis.speech.wake_word import ListenEvent  # noqa: E402

URL = "/v1/speech/wake"
HINTS = "Jarvis, éteins, allume, mets, coche"


class FakeListener:
    def feed(self, pcm):
        return [ListenEvent("wake"), ListenEvent("command", pcm)]

    def finish(self):
        return [ListenEvent("silence")]

    def reset(self):
        pass

    def listen(self):
        pass


@pytest.fixture
def app(monkeypatch):
    seen = {}

    def make(threshold):
        seen["threshold"] = threshold
        return FakeListener()

    monkeypatch.setattr(voice_routes, "_make_listener", make)
    app = fastapi.FastAPI()
    app.state.seen = seen
    app.state.config = SimpleNamespace(
        speech=SimpleNamespace(language="fr", wake_threshold=0.3)
    )
    app.state.speech_backend = MagicMock(supports_hotwords=True)
    app.state.speech_backend.transcribe.return_value = SimpleNamespace(
        text="Hey Jarvis, éteins le bureau."
    )
    app.include_router(voice_routes.voice_router)
    return app


def test_order_is_transcribed_without_the_name(app):
    with TestClient(app).websocket_connect(URL) as ws:
        assert ws.receive_json() == {"type": "ready"}
        ws.send_bytes(b"\0\0" * 1280)
        assert [ws.receive_json() for _ in range(3)] == [
            {"type": "wake"},
            {"type": "captured"},
            {"type": "command", "text": "Éteins le bureau."},
        ]
    args, kwargs = app.state.speech_backend.transcribe.call_args
    assert args[0].startswith(b"RIFF")
    assert kwargs == {"format": "wav", "language": "fr", "hotwords": HINTS}
    assert app.state.seen["threshold"] == 0.3


def test_only_the_name_is_silence(app):
    app.state.speech_backend.transcribe.return_value.text = "Jarvis."
    with TestClient(app).websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_bytes(b"\0\0")
        assert [ws.receive_json()["type"] for _ in range(3)][-1] == "silence"


def test_failed_transcription_keeps_listening(app):
    app.state.speech_backend.transcribe.side_effect = RuntimeError("secret detail")
    with TestClient(app).websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_bytes(b"\0\0")
        error = [ws.receive_json() for _ in range(3)][-1]
        assert error == {"type": "error", "reason": "Speech transcription failed"}
        ws.send_text("not json")
        ws.send_text("[]")
        ws.send_text('{"type": "finish"}')
        assert ws.receive_json() == {"type": "silence"}


def test_reports_missing_backend(app):
    app.state.speech_backend = None
    with TestClient(app).websocket_connect(URL) as ws:
        assert ws.receive_json()["type"] == "error"


def test_reports_unavailable_model(app, monkeypatch):
    monkeypatch.setattr(
        voice_routes, "_make_listener", MagicMock(side_effect=OSError("offline"))
    )
    with TestClient(app).websocket_connect(URL) as ws:
        event = ws.receive_json()
        assert event["type"] == "error"
        assert "offline" not in event["reason"]


def test_requires_the_api_key(app):
    app.state.api_key = "secret"
    with pytest.raises(WebSocketDisconnect):
        with TestClient(app).websocket_connect(URL):
            pass


def test_oversized_message_closes(app):
    with TestClient(app).websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_bytes(b"\0" * 64_001)
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


HOME = {
    "reminders": {"data": {"available": True, "items": [{"title": "Pôle emploi"}]}},
    "lights": {"data": {"available": True, "rooms": [{"name": "Salon"}]}},
}


def test_home_names_are_hinted_to_local_recognition_only():
    state = SimpleNamespace(home_cache=HOME)
    local = SimpleNamespace(backend_id="faster-whisper")
    cloud = SimpleNamespace(backend_id="openai")
    assert voice_routes._hints(state, local, "fr") == f"{HINTS}, Pôle emploi, Salon"
    assert voice_routes._hints(state, cloud, "fr") == HINTS
    assert voice_routes._hints(SimpleNamespace(), local, "") == "Jarvis"


def test_hints_stay_short_and_survive_an_unavailable_section():
    items = [{"title": "x" * 300}, {"title": "Court"}]
    state = SimpleNamespace(
        home_cache={
            "reminders": {"data": {"items": items}},
            "lights": {"data": {"available": False, "reason": "off"}},
        }
    )
    local = SimpleNamespace(backend_id="faster-whisper")
    assert voice_routes._hints(state, local, "fr") == f"{HINTS}, Court"
