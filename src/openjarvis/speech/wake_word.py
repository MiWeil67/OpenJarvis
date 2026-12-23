"""Local "Hey Jarvis" detection and end-of-speech capture.

Runs the pretrained openWakeWord models (https://github.com/dscripka/openWakeWord)
directly on ONNX Runtime, which faster-whisper already installs. The models are
licensed CC BY-NC-SA 4.0, so they are not shipped with OpenJarvis: they are
downloaded once, when someone first turns the wake word on.

Audio is 16 kHz mono 16-bit PCM throughout. It is held in memory only.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280  # 80 ms, the step the models were trained on

# openWakeWord suggests 0.5, but the model learned from English voices: French
# ones mostly scored 0.2-0.5 on "Hey Jarvis", and under 0.05 on 23 minutes of
# ordinary French speech.
DEFAULT_THRESHOLD = 0.2

# How Whisper tends to spell the wake word at the start of an order.
_WAKE_TEXT = re.compile(
    r"^\W*(?:(?:hey|hé|eh|et|ey|hei|eille|ok)\W+)?(?:de\W+)?(?:d?j|ch|g)['’]?h?[ae]rv[iey]\w*\W*",
    re.IGNORECASE,
)

_RELEASE = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1"
_MODELS = {
    "melspectrogram.onnx": (
        "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f"
    ),
    "embedding_model.onnx": (
        "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f"
    ),
    "hey_jarvis_v0.1.onnx": (
        "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb"
    ),
}


def _model_dir() -> Path:
    from openjarvis.core.config import get_config_dir

    return get_config_dir() / "models" / "wake_word"


def ensure_models(directory: Optional[Path] = None) -> Path:
    """Return the model directory, downloading and verifying what is missing."""
    import httpx

    directory = directory or _model_dir()
    directory.mkdir(parents=True, exist_ok=True)
    for name, expected in _MODELS.items():
        path = directory / name
        if path.is_file() and _sha256(path.read_bytes()) == expected:
            continue
        response = httpx.get(f"{_RELEASE}/{name}", follow_redirects=True, timeout=60.0)
        response.raise_for_status()
        if _sha256(response.content) != expected:
            raise RuntimeError(f"Wake word model {name} failed its checksum")
        # Rename into place so an interrupted download is never loaded.
        fd, tmp = tempfile.mkstemp(dir=directory)
        with os.fdopen(fd, "wb") as handle:
            handle.write(response.content)
        os.replace(tmp, path)
    return directory


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strip_wake_word(text: str) -> str:
    """Remove a leading "Hey Jarvis" from a transcription."""
    rest = _WAKE_TEXT.sub("", text.strip(), count=1)
    return rest[:1].upper() + rest[1:]


class WakeWordModels:
    """The three ONNX sessions; stateless, so connections can share them."""

    def __init__(self, directory: Path) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.inter_op_num_threads = 1
        options.intra_op_num_threads = 1

        def load(name: str) -> Any:
            return ort.InferenceSession(
                str(directory / name), options, providers=["CPUExecutionProvider"]
            )

        self.mel, self.embedding, self.wake = (load(name) for name in _MODELS)
        self.wake_input = self.wake.get_inputs()[0].name


class WakeWordStream:
    """Scores a stream of 80 ms frames for "Hey Jarvis"."""

    _MEL_WINDOW = 76
    _EMBEDDINGS = 16
    _MEL_CONTEXT = 480  # samples the first new mel frames overlap with

    def __init__(self, models: WakeWordModels) -> None:
        self._models = models
        self.reset()

    def reset(self) -> None:
        import numpy as np

        self._tail = np.zeros(self._MEL_CONTEXT, dtype=np.float32)
        self._mel = np.ones((self._MEL_WINDOW, 32), dtype=np.float32)
        self._features: deque = deque(maxlen=self._EMBEDDINGS)

    def score(self, frame: Any) -> float:
        """Return the confidence (0-1) that the wake word just ended."""
        import numpy as np

        models = self._models
        audio = np.concatenate((self._tail, frame.astype(np.float32)))
        self._tail = audio[-self._MEL_CONTEXT :]
        mel = np.squeeze(models.mel.run(None, {"input": audio[None]})[0]) / 10 + 2
        self._mel = np.vstack((self._mel, mel))[-self._MEL_WINDOW :]
        window = self._mel[None, :, :, None].astype(np.float32)
        self._features.append(
            models.embedding.run(None, {"input_1": window})[0].reshape(-1)
        )
        if len(self._features) < self._EMBEDDINGS:
            return 0.0  # needs 1.3 s of context after a reset
        features = np.stack(self._features)[None].astype(np.float32)
        return float(models.wake.run(None, {models.wake_input: features})[0].squeeze())


def speech_probability(audio: Any) -> float:
    """Highest speech probability over *audio*, using Whisper's bundled VAD."""
    import numpy as np
    from faster_whisper.vad import get_vad_model

    usable = len(audio) // 512 * 512
    samples = audio[-usable:].astype(np.float32) / 32768.0
    return float(np.max(get_vad_model()(samples)))


@dataclass(slots=True)
class ListenEvent:
    kind: str  # "wake", "command" or "silence"
    audio: bytes = b""


class VoiceListener:
    """Waits for the wake word, then captures until the speaker stops."""

    # Kept from before the detection: transcribing the whole "Hey Jarvis, turn
    # it off" and dropping the name reads better than starting mid-word.
    PREROLL_FRAMES = 18
    # After the wake word, its own last syllable must not count as an order.
    GRACE_FRAMES = 10
    VAD_FRAMES = 5  # 400 ms judged at a time
    END_SILENCE_S = 0.9
    NO_SPEECH_S = 5.0
    MAX_COMMAND_S = 15.0

    def __init__(
        self,
        scorer: Any,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        speech: Callable[[Any], float] = speech_probability,
    ) -> None:
        self._scorer = scorer
        self._threshold = threshold
        self._speech = speech
        self._recent: deque = deque(maxlen=self.PREROLL_FRAMES)
        self._pending = b""
        self._command: Optional[list] = None

    @property
    def capturing(self) -> bool:
        return self._command is not None

    def listen(self, *, keep_recent: bool = False) -> None:
        """Start capturing an order now, as if the wake word had been heard."""
        self._command = list(self._recent) if keep_recent else []
        self._judge_from = self.GRACE_FRAMES if keep_recent else self.VAD_FRAMES
        self._elapsed = 0
        self._silence = 0
        self._spoke = False

    def reset(self) -> None:
        self._command = None
        self._pending = b""
        self._recent.clear()
        self._scorer.reset()

    def finish(self) -> list[ListenEvent]:
        """End the capture now; the speaker says they are done."""
        if self._command is None:
            return []
        frames = self._command
        self.reset()
        if not frames:
            return [ListenEvent("silence")]
        return [ListenEvent("command", b"".join(f.tobytes() for f in frames))]

    def feed(self, pcm: bytes) -> list[ListenEvent]:
        import numpy as np

        self._pending += pcm
        events: list[ListenEvent] = []
        size = FRAME_SAMPLES * 2
        while len(self._pending) >= size:
            frame = np.frombuffer(self._pending[:size], dtype="<i2")
            self._pending = self._pending[size:]
            events += self._frame(frame)
        return events

    def _frame(self, frame: Any) -> list[ListenEvent]:
        import numpy as np

        self._recent.append(frame)
        if self._command is None:
            if self._scorer.score(frame) < self._threshold:
                return []
            self.listen(keep_recent=True)
            return [ListenEvent("wake")]

        self._command.append(frame)
        self._elapsed += 1
        if self._elapsed < self._judge_from:
            return []
        frame_s = FRAME_SAMPLES / SAMPLE_RATE
        if self._speech(np.concatenate(self._command[-self.VAD_FRAMES :])) >= 0.5:
            self._spoke = True
            self._silence = 0
        else:
            self._silence += 1
        elapsed = self._elapsed * frame_s
        if not self._spoke:
            if elapsed < self.NO_SPEECH_S:
                return []
            self.reset()
            return [ListenEvent("silence")]
        # A window stays "speech" for its own length after the last word.
        quiet = self.END_SILENCE_S - (self.VAD_FRAMES - 1) * frame_s
        if self._silence * frame_s >= quiet or elapsed >= self.MAX_COMMAND_S:
            return self.finish()
        return []


__all__ = [
    "DEFAULT_THRESHOLD",
    "FRAME_SAMPLES",
    "SAMPLE_RATE",
    "ListenEvent",
    "VoiceListener",
    "WakeWordModels",
    "WakeWordStream",
    "ensure_models",
    "speech_probability",
    "strip_wake_word",
]
