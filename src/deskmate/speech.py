"""Text to speech on this computer, so the interviewer can ask its questions out loud.

Kokoro-82M (Apache-2.0) runs with ONNX Runtime in the voice af_heart, and espeak-ng (GPL-3.0,
installed as its own library) gives the pronunciation. The model, about 120 MB, downloads once
into ~/.deskmate/models. Text is read the way a person would say it: math in words, code left on
the screen. Where Kokoro can't run (Intel Macs, which ONNX Runtime no longer supports), the page
falls back to the browser's own voice.

The model comes from Hugging Face or from kokoro-onnx's GitHub release, whichever keeps up: a
download that stalls or crawls carries on from the other, where it stopped, and every file is
checked against its SHA-256 before it is used.
"""

from __future__ import annotations

import hashlib
import io
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import wave
from functools import lru_cache, partial
from pathlib import Path
from typing import Any

import numpy as np

from .config import HOME
from .resident import Resident

VOICE = "af_heart"
LONGEST = 2_000  # characters read in one go
IDLE = 10 * 60  # seconds without use before the model is let go
_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
_MIRROR = "https://huggingface.co/speaches-ai/Kokoro-82M-v1.0-ONNX-int8/resolve/main"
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
# Where each file can be fetched, in the order to try. The copies are byte for byte the same.
_SOURCES = {
    "kokoro-v1.0.int8.onnx": (f"{_MIRROR}/model.onnx", f"{_RELEASE}/kokoro-v1.0.int8.onnx"),
    "voices-v1.0.bin": (f"{_MIRROR}/voices.bin", f"{_RELEASE}/voices-v1.0.bin"),
}
_CHUNK = 1 << 16
_STALL = 60  # seconds without a byte before a try gives up
_TRIES = 5  # tries in all, after stalls and dropped connections
_PAUSE = 2.0  # seconds before trying again, doubling each time
_PACE = (15.0, 1 << 19)  # too slow: under 512 KB in 15 seconds, while another source may be faster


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
    problem = "" if state == "ready" else progress["problem"]  # a failed try that's since done
    return {"state": state, "progress": progress["share"], "problem": problem}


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

# LaTeX, in the words someone would use saying it out loud. First the structure, repeated until
# nothing nested is left, so \frac{e^{z}}{\sum_j e^{z_j}} comes apart from the inside out; then
# the symbols, in order.
_STRUCTURE = [
    (r"\\(?:left|right|big|Big|bigg|Bigg)\b", ""),
    (r"\\mathbb\{E\}", " the expected value of "),
    (r"\\(?:math\w+|boldsymbol|text\w*|operatorname)\{([^{}]*)\}", r"\1"),
    (r"\{,\}", ","),
    (r"\\(hat|bar|tilde)\{([^{}]*)\}", r" \2 \1 "),
    (r"\\(hat|bar|tilde)\s*(\w)", r" \2 \1 "),
    (r"\\nabla_\{?(\\?\w+)\}?", r" the gradient with respect to \1 of "),
    (r"\\nabla\b", " the gradient of "),
    (r"\\sum_\{([^{}]*)\}\^\{?([^{}\s]+)\}?", r" the sum from \1 to \2 of "),
    (r"\\sum_\{?(\w+)\}?", r" the sum over \1 of "),
    (r"\\\|([^|]+?)\\\|", r" the norm of \1 "),
    (r"\\sqrt\{([^{}]*)\}", r" the square root of \1 "),
    (r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r" \1 over \2 "),
    (r"\^\{?(?:\\top|T)\}?(?![A-Za-z0-9])", " transpose "),
    (r"\^\{?-1\}?", " inverse "),
    (r"\^\{?2\}?(?![0-9])", " squared "),
    (r"\^\{([^{}]*)\}", r" to the \1 "),
    (r"\^(\w)", r" to the \1 "),
    (r"_\{([^{}]*)\}", r" \1 "),
    (r"_(\w)", r" \1 "),
]
_SYMBOLS = [
    (r"\b([A-Za-z]+)\(", r"\1 of ("),
    (r"\b([A-Z])([A-Z])\b", r"\1 \2"),  # QK, one letter at a time
    (r"\\(?:cdot|times)", " times "),
    (r"\\(?:approx|sim)\b", " about "),
    (r"\\(?:leq|le)\b|<=", " at most "),
    (r"\\(?:geq|ge)\b|>=", " at least "),
    (r"\\(?:neq|ne)\b|!=", " is not "),
    (r"\\(?:to|rightarrow|mapsto)\b", " to "),
    (r"\\in\b", " in "),
    (r"\\\|", " and "),  # as in KL(P || Q)
    (r"\\sum\b", " the sum of "),
    (r"\\prod\b", " the product of "),
    (r"\\infty\b", " infinity "),
    (r"\\(log|exp|max|min|arg|sin|cos|tanh|softmax)\b", r" \1 "),
    (r"\\([A-Za-z]+)", r" \1 "),  # Greek letters and anything else by name: \alpha, \theta
    (r"=", " equals "),
    (r"\+", " plus "),
    (r"-", " minus "),
    (r"/", " over "),
    (r"<", " less than "),
    (r">", " greater than "),
    (r"\|", " "),
    (r"[{}()\[\]^_~\\]", " "),
]
_STRUCTURE_RULES = [(re.compile(pattern), words) for pattern, words in _STRUCTURE]
_SYMBOL_RULES = [(re.compile(pattern), words) for pattern, words in _SYMBOLS]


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
    for _ in range(8):  # nested \sqrt and \frac come apart one level at a time
        before = text
        for pattern, words in _STRUCTURE_RULES:
            text = pattern.sub(words, text)
        if text == before:
            break
    for pattern, words in _SYMBOL_RULES:
        text = pattern.sub(words, text)
    return " ".join(text.split())


# ---- the model --------------------------------------------------------------------------------

_progress_lock = threading.Lock()
_progress: dict[str, Any] = {"running": False, "share": 0.0, "problem": ""}


def _download() -> None:
    total = sum(size for size, _ in FILES.values())
    done = 0
    problem = ""
    try:
        folder().mkdir(parents=True, exist_ok=True)
        for name, (size, digest) in FILES.items():
            path = folder() / name
            if not path.is_file():
                _fetch(name, path, size, digest, partial(_report_file, done, total))
            done += size
            _report(done / total)
    except SpeechError as exc:
        problem = f"The voice couldn't be downloaded: {exc}. Try again to start it over."
    except OSError as exc:
        problem = (
            f"The voice couldn't be downloaded: {_why(exc)}. Check your connection, then try "
            "again: it carries on where it stopped."
        )
    except Exception as exc:  # whatever it was, the page must not wait on it forever
        problem = f"The voice couldn't be downloaded: {exc}."
    finally:
        with _progress_lock:
            _progress.update(running=False, problem=problem)


def _why(exc: OSError) -> str:
    """What went wrong with the connection, in a few plain words."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"the server answered {exc.code}"
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    for kind, words in _REASONS:
        if isinstance(reason, kind):
            return words
    return str(reason)


_REASONS: tuple[tuple[type[BaseException], str], ...] = (
    (TimeoutError, "the connection stalled"),
    (socket.gaierror, "this computer seems to be offline"),
    (ConnectionRefusedError, "the server refused the connection"),
    (ConnectionResetError, "the connection dropped"),
)


def _report_file(start: int, total: int, got: int) -> None:
    _report((start + got) / total)


class _TooSlow(Exception):
    """A source is sending too slowly, and another may do better."""


def _fetch(name: str, path: Path, size: int, digest: str, progress: Any) -> None:
    """Download one file, from whichever source keeps up, carrying on from what a stalled or
    stopped try left behind, then check it."""
    part = path.with_suffix(path.suffix + ".part")
    sources = _SOURCES.get(name, (f"{_RELEASE}/{name}",))
    slow: set[str] = set()
    which = failures = 0
    while not part.is_file() or part.stat().st_size < size:
        url = sources[which % len(sources)]
        try:
            # Watch the pace only while some other source hasn't been tried and found slow too.
            _fetch_from(url, part, size, progress, watch=len(slow | {url}) < len(sources))
        except _TooSlow:
            slow.add(url)
            which += 1
        except OSError:
            failures += 1
            if failures >= _TRIES:
                raise
            which += 1
            time.sleep(_PAUSE * 2 ** (failures - 1))
    if _sha256(part) != digest:
        part.unlink(missing_ok=True)
        raise SpeechError(f"{name} arrived damaged")
    part.replace(path)


def _fetch_from(url: str, part: Path, size: int, progress: Any, watch: bool) -> None:
    """Add to ``part`` from ``url``, from where it ends, until the file is whole."""
    have = part.stat().st_size if part.is_file() else 0
    headers = {"User-Agent": "Deskmate"} | ({"Range": f"bytes={have}-"} if have else {})
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=_STALL) as response:
        if have and response.status != 206:
            have = 0  # the source sends the whole file: start over
        with part.open("ab" if have else "wb") as out:
            window, since = time.monotonic(), have
            while chunk := response.read1(_CHUNK):
                out.write(chunk)
                have += len(chunk)
                progress(have)
                if watch and time.monotonic() - window >= _PACE[0]:
                    if have - since < _PACE[1]:
                        raise _TooSlow(url)
                    window, since = time.monotonic(), have
    if have < size:
        raise ConnectionError("the connection closed before the end")


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(1 << 20):
            hasher.update(block)
    return hasher.hexdigest()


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
