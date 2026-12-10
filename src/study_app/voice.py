"""Speech to text on this computer, with numbers on how the answer was delivered.

The page records the answer and sends it as 16 kHz mono WAV. Nothing leaves the computer: the
transcription runs locally with whisper.cpp.
"""

from __future__ import annotations

import io
import re
import threading
import wave
from pathlib import Path
from typing import Any

import numpy as np

RATE = 16_000
MODEL = "small.en"
MAX_SECONDS = 10 * 60
WINDOW = RATE // 10  # 0.1 s windows for judging loudness

# Whisper drops fillers unless the prompt has some; the terms help it spell ML jargon.
_PROMPT = (
    "Umm, so, uh, I think, like, you know, I mean... Self-attention, softmax, transformer, "
    "KV cache, LoRA, RLHF, DPO, RAG, BM25, F1, gradient descent, eigenvalues, O(n log n)."
)
_FILLERS = {
    "um": r"\bu+m+\b",
    "uh": r"\bu+h+\b",
    "er": r"\berm*\b",
    "hmm": r"\bhm+\b",
    "like": r",\s*like,",
    "you know": r"\byou know\b",
    "I mean": r"\bi mean\b",
    "basically": r"\bbasically\b",
    "kind of": r"\bkind of\b",
    "sort of": r"\bsort of\b",
}
_lock = threading.Lock()
_model: Any = None


class VoiceError(Exception):
    """The recording couldn't be turned into text. The message says why."""


def status() -> dict[str, Any]:
    """Whether the speech model is on this computer yet (it downloads once, about 470 MB)."""
    from pywhispercpp.constants import MODELS_DIR

    return {"downloaded": (Path(MODELS_DIR) / f"ggml-{MODEL}.bin").is_file()}


def warm_up() -> None:
    """Load the model now, so the first answer doesn't wait for it."""
    with _lock:
        _load()


def transcribe(audio: bytes, hint: str = "") -> dict[str, Any]:
    samples = _read_wav(audio)
    start, end = _speech_span(samples)
    if end <= start:
        raise VoiceError("I didn't hear anything. Check the microphone and try again.")
    pad = RATE // 2
    speech = samples[max(start - pad, 0) : end + pad]
    prompt = f"{_PROMPT} {' '.join(hint.split())[:300]}".strip()
    with _lock:
        segments = _load().transcribe(speech, initial_prompt=prompt, language="en")
    text = " ".join(segment.text.strip() for segment in segments).strip()
    if not text:
        raise VoiceError("I couldn't make out any words. Try again a little closer to the mic.")
    seconds = (end - start) / RATE
    return {"text": text, "seconds": round(seconds, 1), **delivery(text, seconds)}


def delivery(text: str, seconds: float) -> dict[str, Any]:
    """Words a minute and filler words, the numbers interviewers notice."""
    words = len(re.findall(r"[A-Za-z0-9']+", text))
    lower = text.lower()
    counts = {
        name: n for name, pattern in _FILLERS.items() if (n := len(re.findall(pattern, lower)))
    }
    return {
        "words": words,
        "wpm": round(words / (seconds / 60)) if seconds > 1 else 0,
        "fillers": sum(counts.values()),
        "fillerWords": counts,
    }


def _load() -> Any:
    global _model
    if _model is None:
        from pywhispercpp.model import Model

        try:
            _model = Model(
                MODEL, print_progress=False, print_realtime=False, redirect_whispercpp_logs_to=None
            )
        except Exception as exc:
            raise VoiceError(f"The speech model couldn't be loaded: {exc}") from exc
    return _model


def _read_wav(audio: bytes) -> np.ndarray:
    try:
        with wave.open(io.BytesIO(audio)) as recording:
            shape = (recording.getnchannels(), recording.getsampwidth(), recording.getframerate())
            frames = recording.readframes(recording.getnframes())
    except (wave.Error, EOFError) as exc:
        raise VoiceError("The recording didn't arrive as audio. Try again.") from exc
    if shape != (1, 2, RATE):
        raise VoiceError("The recording must be 16 kHz mono. Reload the page and try again.")
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768
    if len(samples) > MAX_SECONDS * RATE:
        raise VoiceError("That recording is over 10 minutes. Answer in shorter parts.")
    return samples


def _speech_span(samples: np.ndarray) -> tuple[int, int]:
    """Where speech starts and ends. Whisper invents text in long quiet, so the rest is cut."""
    count = len(samples) // WINDOW
    if count == 0:
        return 0, 0
    windows = samples[: count * WINDOW].reshape(count, WINDOW)
    loudness = 20 * np.log10(np.sqrt(np.mean(windows**2, axis=1)) + 1e-9)
    # Speech is well above the room's quiet. With no quiet moment at all, anything near the
    # loudest part counts, as long as that part is loud enough to be a voice.
    threshold = max(np.percentile(loudness, 10) + 15, -50)
    peak = loudness.max()
    if peak > -35:
        threshold = min(threshold, peak - 10)
    speech = np.flatnonzero(loudness > threshold)
    if len(speech) == 0:
        return 0, 0
    return int(speech[0] * WINDOW), int((speech[-1] + 1) * WINDOW)
