"""Text to speech on this computer, so the interviewer can ask its questions out loud.

Kokoro-82M (Apache-2.0) runs with ONNX Runtime in the voice af_heart, and espeak-ng (GPL-3.0,
installed as its own library) gives the pronunciation. The model, about 120 MB, downloads once
into ~/.deskmate/models. Text is read the way a person would say it: math in words, code left on
the screen. Where Kokoro can't run (Intel Macs, which ONNX Runtime no longer supports), the page
falls back to the browser's own voice.
"""

from __future__ import annotations

import hashlib
import io
import re
import threading
import urllib.request
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from .config import HOME
from .resident import Resident

VOICE = "af_heart"
LONGEST = 2_000  # characters read in one go
IDLE = 10 * 60  # seconds without use before the model is let go
_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
FILES = {
    "kokoro-v1.0.int8.onnx": (
        92_361_271,
        "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    ),
    "voices-v1.0.bin": (
        28_214_398,
        "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    ),
}
_CHUNK = 1 << 20


class SpeechError(Exception):
    """The text couldn't be read aloud. The message says why."""


def folder() -> Path:
    return HOME / "models" / "kokoro"


def available() -> bool:
    """Whether Kokoro can run here at all."""
    try:
        import kokoro_onnx  # noqa: F401
    except Exception:
        return False
    return True


def status() -> dict[str, Any]:
    """Where the voice stands: unavailable, missing, downloading or ready, with the download's
    progress from 0 to 1 and what went wrong with the last try, if anything."""
    if not available():
        return {"state": "unavailable", "progress": 0.0, "problem": ""}
    with _progress_lock:
        progress = dict(_progress)
    if progress["running"]:
        state = "downloading"
    elif all((folder() / name).is_file() for name in FILES):
        state = "ready"
    else:
        state = "missing"
    return {"state": state, "progress": progress["share"], "problem": progress["problem"]}


def download() -> dict[str, Any]:
    """Start downloading the voice, unless it is here or on its way."""
    with _progress_lock:
        if not _progress["running"] and available():
            _progress.update(running=True, share=0.0, problem="")
            threading.Thread(target=_download, name="speech-download", daemon=True).start()
    return status()


def warm_up() -> None:
    """Load the voice and say a word with it, so the first question isn't kept waiting while
    the model and its pronunciation start up."""
    _say("Okay.")


def say(text: str) -> bytes:
    """``text``, Markdown from the interviewer, spoken: a WAV file."""
    spoken = speakable(text)[:LONGEST]
    if not spoken:
        raise SpeechError("There is nothing to read aloud.")
    if status()["state"] != "ready":
        raise SpeechError("The interviewer's voice isn't downloaded yet.")
    return _say(spoken)


@lru_cache(maxsize=64)  # so "Repeat the question" plays at once
def _say(spoken: str) -> bytes:
    with _kokoro.use() as kokoro:
        samples, rate = kokoro.create(spoken, voice=VOICE, speed=1.0, lang="en-us")
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(pcm)
    return out.getvalue()


# ---- what to say ------------------------------------------------------------------------------

_FENCE = re.compile(r"^\s*(```|~~~).*?^\s*\1[^\n]*$", re.DOTALL | re.MULTILINE)
_DISPLAY = re.compile(r"\$\$(.+?)\$\$", re.DOTALL)
_INLINE = re.compile(r"(?<![\\$])\$(?!\s)([^$\n]+?)(?<!\s)\$")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_CODE = re.compile(r"`([^`\n]+)`")
_MARKER = re.compile(r"^\s{0,3}(?:#{1,6}|>|[-*+]|\d{1,3}[.)])\s+", re.MULTILINE)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1")
_TABLE = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$", re.MULTILINE)
_ENDS = ".!?:;"

# LaTeX, in the words someone would use saying it out loud. Applied in order.
_MATH = [
    (r"\\(?:left|right|big|Big|bigg|Bigg)\b", ""),
    (r"\\(?:math\w+|boldsymbol|text\w*|operatorname)\{([^{}]*)\}", r"\1"),
    (r"\{,\}", ","),
    (r"\\sum_\{?(\w+)\}?", r" the sum over \1 of "),
    (r"\\sqrt\{([^{}]*)\}", r" the square root of \1 "),
    (r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r" \1 over \2 "),
    (r"\^\{?\\top\}?", " transpose "),
    (r"\^\{?-1\}?", " inverse "),
    (r"\^\{?2\}?(?![0-9])", " squared "),
    (r"\^\{([^{}]*)\}", r" to the \1 "),
    (r"\^(\w)", r" to the \1 "),
    (r"_\{([^{}]*)\}", r" \1 "),
    (r"_(\w)", r" \1 "),
    (r"\b([A-Za-z]+)\(", r"\1 of ("),
    (r"\\(?:cdot|times)", " times "),
    (r"\\(?:approx|sim)\b", " about "),
    (r"\\(?:leq|le)\b|<=", " at most "),
    (r"\\(?:geq|ge)\b|>=", " at least "),
    (r"\\(?:neq|ne)\b|!=", " is not "),
    (r"\\(?:to|rightarrow|mapsto)\b", " to "),
    (r"\\in\b", " in "),
    (r"\\sum\b", " the sum of "),
    (r"\\prod\b", " the product of "),
    (r"\\infty\b", " infinity "),
    (r"\\(log|exp|max|min|arg|sin|cos|tanh|softmax)\b", r" \1 "),
    (r"\\([A-Za-z]+)", r" \1 "),  # Greek letters and anything else by name: \alpha, \theta
    (r"=", " equals "),
    (r"\+", " plus "),
    (r"(?<=[\w)\s])-(?=[\w(\s])", " minus "),
    (r"/", " over "),
    (r"<", " less than "),
    (r">", " greater than "),
    (r"\|", " "),
    (r"[{}()\[\]^_~]", " "),
]
_MATH_RULES = [(re.compile(pattern), words) for pattern, words in _MATH]


def speakable(markdown: str) -> str:
    """Markdown as it should sound: one line of plain sentences."""
    text = _FENCE.sub(" The code is on your screen. ", markdown)
    text = _DISPLAY.sub(lambda match: f" {math_words(match[1])}. ", text)
    text = _INLINE.sub(lambda match: math_words(match[1]), text)
    text = _TABLE.sub(" ", text)
    text = _RULE.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _CODE.sub(lambda match: match[1].replace("_", " "), text)
    text = _MARKER.sub("", text)
    text = _EMPHASIS.sub(r"\2", text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    # A line that ends without punctuation, such as a list item, still ends: pause after it.
    lines = [line if line[-1] in _ENDS else f"{line}." for line in lines if line]
    return " ".join(lines)


def math_words(latex: str) -> str:
    text = latex
    for _ in range(3):  # nested \sqrt and \frac come apart one level at a time
        for pattern, words in _MATH_RULES:
            text = pattern.sub(words, text)
    return " ".join(text.split())


# ---- the model --------------------------------------------------------------------------------

_progress_lock = threading.Lock()
_progress: dict[str, Any] = {"running": False, "share": 0.0, "problem": ""}


def _download() -> None:
    total = sum(size for size, _ in FILES.values())
    done = 0
    try:
        folder().mkdir(parents=True, exist_ok=True)
        for name, (size, digest) in FILES.items():
            path = folder() / name
            if not path.is_file():
                _fetch(name, path, digest, lambda got, start=done: _report((start + got) / total))
            done += size
            _report(done / total)
        problem = ""
    except (OSError, SpeechError) as exc:
        problem = f"The voice couldn't be downloaded: {exc}. Check the connection and try again."
    with _progress_lock:
        _progress.update(running=False, problem=problem)


def _fetch(name: str, path: Path, digest: str, progress: Any) -> None:
    partial = path.with_suffix(path.suffix + ".part")
    request = urllib.request.Request(f"{_RELEASE}/{name}", headers={"User-Agent": "Deskmate"})
    hasher = hashlib.sha256()
    got = 0
    with urllib.request.urlopen(request, timeout=30) as response, partial.open("wb") as out:
        while chunk := response.read(_CHUNK):
            out.write(chunk)
            hasher.update(chunk)
            got += len(chunk)
            progress(got)
    if hasher.hexdigest() != digest:
        partial.unlink(missing_ok=True)
        raise SpeechError(f"{name} arrived damaged")
    partial.replace(path)


def _report(share: float) -> None:
    with _progress_lock:
        _progress["share"] = round(min(share, 1.0), 3)


def _load() -> Any:
    from kokoro_onnx import Kokoro

    try:
        return Kokoro(str(folder() / "kokoro-v1.0.int8.onnx"), str(folder() / "voices-v1.0.bin"))
    except Exception as exc:
        raise SpeechError(f"The voice couldn't be loaded: {exc}") from exc


_kokoro: Resident[Any] = Resident(lambda: _load(), IDLE)
