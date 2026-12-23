"""Tests for wake word capture; the models themselves are not downloaded."""

import hashlib
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from openjarvis.speech import wake_word as ww  # noqa: E402

QUIET, VOICE, WAKE = 0, 1000, 9000


class FakeScorer:
    resets = 0

    def score(self, frame):
        return 0.9 if frame[0] == WAKE else 0.0

    def reset(self):
        self.resets += 1


def _pcm(*parts):
    return b"".join(
        np.full(ww.FRAME_SAMPLES, level, dtype="<i2").tobytes() * count
        for level, count in parts
    )


@pytest.fixture
def listener():
    return ww.VoiceListener(
        FakeScorer(), speech=lambda audio: 1.0 if audio.max() == VOICE else 0.0
    )


def _kinds(events):
    return [event.kind for event in events]


def test_ignores_speech_without_the_wake_word(listener):
    assert listener.feed(_pcm((VOICE, 100), (QUIET, 50))) == []


def test_captures_an_order_said_after_a_pause(listener):
    audio = _pcm((QUIET, 5), (WAKE, 1), (QUIET, 25), (VOICE, 20), (QUIET, 30))
    events = listener.feed(audio)
    assert _kinds(events) == ["wake", "command"]
    assert events[1].audio.count(_pcm((VOICE, 1))) == 20
    assert not listener.capturing


def test_captures_an_order_said_in_one_breath(listener):
    events = listener.feed(_pcm((QUIET, 5), (WAKE, 1), (VOICE, 20), (QUIET, 30)))
    assert _kinds(events) == ["wake", "command"]


def test_tail_of_the_wake_word_is_not_an_order(listener):
    events = listener.feed(_pcm((WAKE, 1), (VOICE, 4), (QUIET, 80)))
    assert _kinds(events) == ["wake", "silence"]


def test_endless_speech_is_cut(listener):
    events = listener.feed(_pcm((WAKE, 1), (VOICE, 190)))
    assert _kinds(events) == ["wake", "command"]


def test_accepts_blocks_of_any_size(listener):
    audio = _pcm((WAKE, 1), (VOICE, 20), (QUIET, 30))
    events = [
        e for i in range(0, len(audio), 998) for e in listener.feed(audio[i : i + 998])
    ]
    assert _kinds(events) == ["wake", "command"]


def test_manual_listen_and_finish(listener):
    listener.listen()
    listener.feed(_pcm((VOICE, 3)))
    assert _kinds(listener.finish()) == ["command"]
    assert listener.finish() == []


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("Hey Jarvis, éteins le bureau.", "Éteins le bureau."),
        ("Et Jarvi éteint le bureau", "Éteint le bureau"),
        ("Hé Djarvis ! quelle heure ?", "Quelle heure ?"),
        ("J'arvis, tu peux cocher ?", "Tu peux cocher ?"),
        ("Et de Jarvis, coche ça", "Coche ça"),
        ("Jarvis.", ""),
        ("J'arrive dans le salon", "J'arrive dans le salon"),
        ("Éteins le bureau", "Éteins le bureau"),
    ],
)
def test_strip_wake_word(heard, expected):
    assert ww.strip_wake_word(heard) == expected


def _serve(monkeypatch, content):
    calls = []

    def get(url, **_):
        calls.append(url)
        return SimpleNamespace(content=content, raise_for_status=lambda: None)

    monkeypatch.setattr("httpx.get", get)
    return calls


def test_models_are_downloaded_once(monkeypatch, tmp_path):
    monkeypatch.setattr(ww, "_MODELS", {"m.onnx": hashlib.sha256(b"model").hexdigest()})
    calls = _serve(monkeypatch, b"model")
    ww.ensure_models(tmp_path)
    ww.ensure_models(tmp_path)
    assert len(calls) == 1
    assert (tmp_path / "m.onnx").read_bytes() == b"model"


def test_model_with_wrong_checksum_is_rejected(monkeypatch, tmp_path):
    _serve(monkeypatch, b"tampered")
    with pytest.raises(RuntimeError, match="checksum"):
        ww.ensure_models(tmp_path)
    assert list(tmp_path.iterdir()) == []
