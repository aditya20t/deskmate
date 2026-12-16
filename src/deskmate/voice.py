"""Speech to text on this computer, written down while the learner speaks, with numbers on how
the answer was delivered.

The page sends the microphone's audio as it is recorded: 16 kHz mono, 16-bit samples, a quarter
of a second at a time. Each pause closes a phrase, which whisper.cpp writes down straight away;
the phrase still being spoken is written out again every second or so when there is time, so the
words appear as they are said. Nothing leaves the computer.
"""

from __future__ import annotations

import ctypes
import os
import re
import sys
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from .resident import Resident

RATE = 16_000
MAX_SECONDS = 10 * 60
WINDOW = RATE // 10  # 0.1 s windows for judging loudness
PAUSE = 7  # windows of quiet that end a phrase
SHORTEST = 3  # windows of speech a phrase needs; less is a click or a breath
NOISE = 20  # windows of quiet after which a sound too short to be a phrase is dropped
LONGEST = 150  # windows; a longer phrase is cut at its quietest moment in the last 3 s
PAD = 3  # windows of audio kept around a phrase
PARTIAL = 10  # windows of new speech before the phrase under way is written out again
IDLE = 10 * 60  # seconds without use before the model is let go
FORGET = 2 * 60  # seconds without audio before an unfinished answer is dropped
_MODELS = ("small.en", "base.en")  # the first, unless the computer has less than 8 GB of memory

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
_TAGS = re.compile(r"\[[A-Z_ ]+\]")  # whisper's own notes, such as [BLANK_AUDIO]
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice")
_answers: dict[str, LiveAnswer] = {}
_answers_lock = threading.Lock()


class VoiceError(Exception):
    """The answer couldn't be turned into text. The message says why."""


def model_name() -> str:
    """The speech model this computer runs: small.en, or base.en with under 8 GB of memory."""
    memory = _memory()
    return _MODELS[1] if 0 < memory < 8 * 2**30 else _MODELS[0]


def status() -> dict[str, Any]:
    """Whether the speech model is on this computer yet (it downloads once)."""
    from pywhispercpp.constants import MODELS_DIR

    return {"downloaded": (Path(MODELS_DIR) / f"ggml-{model_name()}.bin").is_file()}


def warm_up() -> None:
    """Load the model now, so the first answer doesn't wait for it."""
    with _whisper.use():
        pass


def start(hint: str = "") -> str:
    """Begin a spoken answer; ``hint``, such as the question, helps with the words in it."""
    now = time.monotonic()
    with _answers_lock:
        for key in [key for key, answer in _answers.items() if now - answer.touched > FORGET]:
            del _answers[key]
        key = uuid.uuid4().hex
        _answers[key] = LiveAnswer(hint)
    return key


def answer(key: str) -> LiveAnswer:
    with _answers_lock:
        found = _answers.get(key)
    if found is None:
        raise VoiceError("That recording has ended. Press the mic to answer again.")
    return found


def drop(key: str) -> None:
    with _answers_lock:
        _answers.pop(key, None)


def finish(key: str) -> dict[str, Any]:
    try:
        return answer(key).finish()
    finally:
        drop(key)


class LiveAnswer:
    """One spoken answer, written down a phrase at a time while it arrives."""

    def __init__(self, hint: str = "") -> None:
        self.hint = " ".join(hint.split())[:300]
        self.touched = time.monotonic()
        self._audio = np.empty(30 * RATE, dtype=np.float32)
        self._size = 0
        self._loudness: list[float] = []  # in dB, one per window
        self._start: int | None = None  # the window where the open phrase's speech began
        self._last = 0  # the open phrase's last loud window
        self._phrases: list[Future[str]] = []
        self._drafts: list[str] = []  # what each phrase looked like while it was spoken
        self._spans: list[tuple[int, int]] = []  # each phrase's first and last loud window
        self._partial: Future[str] | None = None
        self._partial_at = 0  # the window the last partial went up to
        self._shown = ""  # the phrase under way as last written out, until the next is ready
        self._used = 0  # samples already in a phrase, which the next one mustn't hear again
        self._lock = threading.Lock()

    def add(self, pcm: bytes) -> dict[str, Any]:
        """Take the next piece of audio, and return what has been written down so far."""
        if len(pcm) % 2:
            raise VoiceError("The recording arrived broken. Reload the page and try again.")
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        with self._lock:
            self.touched = time.monotonic()
            if self._size + len(samples) > MAX_SECONDS * RATE:
                raise VoiceError("That answer is over 10 minutes. Answer in shorter parts.")
            self._append(samples)
            self._scan()
            self._write_partial()
            return self._state()

    def state(self) -> dict[str, Any]:
        with self._lock:
            return self._state()

    def finish(self) -> dict[str, Any]:
        """Write down the rest, and return the whole answer with how it was delivered."""
        with self._lock:
            if self._start is not None and (self._phrases or self._spoken() >= 1):
                self._close(self._last)
            phrases = list(self._phrases)
            spans = list(self._spans)
        if not phrases:
            raise VoiceError("I didn't hear anything. Check the microphone and try again.")
        text = " ".join(part for future in phrases if (part := future.result()))
        if not text:
            raise VoiceError("I couldn't make out any words. Try again a little closer to the mic.")
        seconds = (spans[-1][1] + 1 - spans[0][0]) * WINDOW / RATE
        return {"text": text, "seconds": round(seconds, 1), **delivery(text, seconds)}

    def _append(self, samples: np.ndarray) -> None:
        if self._size + len(samples) > len(self._audio):
            grown = np.empty(max(2 * len(self._audio), self._size + len(samples)), np.float32)
            grown[: self._size] = self._audio[: self._size]
            self._audio = grown
        self._audio[self._size : self._size + len(samples)] = samples
        self._size += len(samples)

    def _scan(self) -> None:
        """Judge each new window as speech or quiet, and close the phrases that ended."""
        first = len(self._loudness)
        for index in range(first, self._size // WINDOW):
            window = self._audio[index * WINDOW : (index + 1) * WINDOW]
            self._loudness.append(20 * float(np.log10(np.sqrt(np.mean(window**2)) + 1e-9)))
        threshold = _threshold(np.array(self._loudness))
        for index in range(first, len(self._loudness)):
            if self._loudness[index] > threshold:
                if self._start is None:
                    self._start = index
                self._last = index
            elif self._start is not None:
                quiet = index - self._last
                if quiet >= PAUSE and self._spoken() >= SHORTEST:
                    self._close(self._last)
                elif quiet >= NOISE:
                    self._start = None  # a click or a cough, not words
            if self._start is not None and index - self._start >= LONGEST:
                recent = self._loudness[index - 30 : index]
                cut = index - 30 + int(np.argmin(recent))
                self._close(cut, pad=False)  # the next phrase goes on from right here
                self._start, self._last = cut + 1, max(self._last, cut + 1)

    def _spoken(self) -> int:
        return 0 if self._start is None else self._last - self._start + 1

    def _close(self, end: int, pad: bool = True) -> None:
        """Write down the open phrase, up to window ``end``, with a little quiet after it unless
        the next phrase follows straight on."""
        assert self._start is not None
        audio = self._slice(self._start, end + 1, pad)
        self._used = min((end + 1 + (PAD if pad else 0)) * WINDOW, self._size)
        self._phrases.append(_worker.submit(_write, audio, self._context()))
        self._drafts.append(self._draft())
        self._spans.append((self._start, end))
        self._start, self._partial, self._partial_at, self._shown = None, None, 0, ""

    def _write_partial(self) -> None:
        """Write out the phrase under way again, when the model has nothing else to do."""
        now = len(self._loudness)
        if self._start is None or now - max(self._partial_at, self._start) < PARTIAL:
            return
        if self._spoken() < SHORTEST or now - 1 - self._last >= PAUSE:
            return  # nothing worth writing out: a click, or the pause before the phrase ends
        if any(not future.done() for future in self._phrases):
            return
        if self._partial is not None and not self._partial.done():
            return
        self._partial = _worker.submit(_write, self._slice(self._start, now), self._context())
        self._partial_at = now

    def _draft(self) -> str:
        """The phrase under way as last written out."""
        if self._partial is not None and self._partial.done():
            self._shown = _text(self._partial)
        return self._shown

    def _slice(self, first: int, end: int, pad: bool = True) -> np.ndarray:
        start = max((first - PAD) * WINDOW, self._used, 0)
        stop = min((end + (PAD if pad else 0)) * WINDOW, self._size)
        return self._audio[start:stop].copy()

    def _context(self) -> str:
        """The prompt for the next phrase: fillers, jargon, the question and what came before."""
        before = " ".join(_text(future) for future in self._phrases if future.done())
        return " ".join(part for part in (_PROMPT, self.hint, before[-100:]) if part)

    def _state(self) -> dict[str, Any]:
        done = [
            _text(future) if future.done() else draft
            for future, draft in zip(self._phrases, self._drafts, strict=True)
        ]
        problem = next((_problem(future) for future in self._phrases if future.done()), "")
        partial = self._draft() if self._start is not None else ""
        heard = bool(self._phrases) or self._start is not None
        last = self._spans[-1][1] if self._spans else -1
        if self._start is not None:
            last = self._last
        quiet = (len(self._loudness) - 1 - last) * WINDOW / RATE if heard else 0.0
        return {
            "text": " ".join(part for part in [*done, partial] if part),
            "heard": heard,
            "speaking": self._start is not None and len(self._loudness) - 1 - self._last < PAUSE,
            "quiet": round(max(quiet, 0.0), 1),
            "problem": problem,
        }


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


def _threshold(loudness: np.ndarray) -> float:
    """The loudness above which a window is speech: well above the room's quiet. Before any
    quiet moment, the soft parts of speech are as quiet as it gets, so anything within 20 dB of
    the loudest part counts, as long as that part is loud enough to be a voice."""
    threshold = max(float(np.percentile(loudness, 10)) + 15, -50)
    peak = float(loudness.max())
    return min(threshold, peak - 20) if peak > -30 else threshold


def _write(audio: np.ndarray, prompt: str) -> str:
    with _whisper.use() as model:
        segments = model.transcribe(audio, initial_prompt=prompt, language="en")
    text = " ".join(segment.text.strip() for segment in segments)
    return " ".join(_TAGS.sub("", text).split())


def _text(future: Future[str]) -> str:
    return "" if future.exception() else future.result()


def _problem(future: Future[str]) -> str:
    exc = future.exception()
    return str(exc) if exc else ""


def _load() -> Any:
    from pywhispercpp.model import Model

    try:
        return Model(
            model_name(),
            print_progress=False,
            print_realtime=False,
            redirect_whispercpp_logs_to=None,
        )
    except Exception as exc:
        raise VoiceError(f"The speech model couldn't be loaded: {exc}") from exc


_whisper: Resident[Any] = Resident(lambda: _load(), IDLE)


def _memory() -> int:
    """This computer's memory in bytes, or 0 when it can't be told."""
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [  # the layout ctypes reads
                ("length", ctypes.c_ulong),
                ("load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong),
                *[(name, ctypes.c_ulonglong) for name in ("a", "b", "c", "d", "e", "f")],
            ]

        status = Status(length=ctypes.sizeof(Status))
        windll = getattr(ctypes, "windll", None)
        if windll and windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.total)
        return 0
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):
        return 0
