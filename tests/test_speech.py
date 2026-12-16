"""Reading the interviewer's words aloud, with a fake voice: the real one is a large download."""

import hashlib
import io
import socket
import time
import urllib.error
import wave

import numpy as np
import pytest

from deskmate import resident, speech


@pytest.mark.parametrize(
    ("markdown", "spoken"),
    [
        (
            "Okay. Why do we divide by $\\sqrt{d_k}$ in attention?",
            "Okay. Why do we divide by the square root of d k in attention?",
        ),
        (
            "What happens to $\\mathrm{softmax}(QK^\\top / \\sqrt{d_k})$ as $d_k$ grows?",
            "What happens to softmax of Q K transpose over the square root of d k as d k grows?",
        ),
        (
            "Minimise $\\sum_{i=1}^{n} (y_i - \\hat{y}_i)^2$, with $-\\log \\frac{e^{z_y}}{\\sum_j "
            "e^{z_j}}$ as the loss.",
            "Minimise the sum from i equals 1 to n of y i minus y hat i squared, with minus log e "
            "to the z y over the sum over j of e to the z j as the loss.",
        ),
        (
            "Is $\\mathbb{E}[X] = \\nabla_\\theta f$ when $\\|w\\|$ is small?",
            "Is the expected value of X equals the gradient with respect to theta of f when the "
            "norm of w is small?",
        ),
        (
            "Given $$L = -\\sum_i y_i \\log p_i$$ what is $\\frac{\\partial L}{\\partial z}$?",
            "Given L equals minus the sum over i of y i log p i. what is partial L over partial z?",
        ),
        (
            "Here's the problem:\n\n```python\ndef two_sum(nums):\n    ...\n```\n\nCan you beat "
            "$O(n^2)$?",
            "Here's the problem: The code is on your screen. Can you beat O of n squared?",
        ),
        (
            "**Good.** Three things:\n- the *memory*\n- the [latency](https://x.y)\n"
            "- `batch_size`\n\n| a | b |\n|---|---|\n\nWhich matters most?",
            "Good. Three things: the memory. the latency. batch size. Which matters most?",
        ),
        ("With $n = 4{,}000$ and $W^{-1}$, $\\alpha \\approx 0.1$.", None),
    ],
)
def test_text_is_read_the_way_a_person_says_it(markdown, spoken):
    said = speech.speakable(markdown)
    if spoken is None:
        assert said == "With n equals 4,000 and W inverse, alpha about 0.1."
    else:
        assert said == spoken
    assert not set(said) & set("$\\{}_^`*#|")


class FakeKokoro:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def create(self, text, voice, speed, lang):
        assert (voice, speed, lang) == (speech.VOICE, 1.0, "en-us")
        self.calls.append(text)
        return np.zeros(2_400, dtype=np.float32), 24_000


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "HOME", tmp_path)
    monkeypatch.setattr(speech, "available", lambda: True)
    monkeypatch.setattr(speech, "_progress", {"running": False, "share": 0.0, "problem": ""})
    fake = FakeKokoro()
    monkeypatch.setattr(speech, "_kokoro", resident.Resident(lambda: fake, 60))
    speech._say.cache_clear()
    yield tmp_path, fake
    speech._say.cache_clear()


def ready(home) -> FakeKokoro:
    _, fake = home
    for name in speech.FILES:
        speech.folder().mkdir(parents=True, exist_ok=True)
        (speech.folder() / name).write_bytes(b"model")
    return fake


def test_the_voice_says_where_it_stands(home, monkeypatch):
    assert speech.status() == {"state": "missing", "progress": 0.0, "problem": ""}
    ready(home)
    assert speech.status()["state"] == "ready"
    monkeypatch.setattr(speech, "available", lambda: False)
    assert speech.status()["state"] == "unavailable"


def test_speaking_returns_a_wav_and_repeats_from_memory(home):
    fake = ready(home)
    audio = speech.say("Okay. Why scale by $\\sqrt{d_k}$?")
    with wave.open(io.BytesIO(audio)) as out:
        assert (out.getnchannels(), out.getsampwidth(), out.getframerate()) == (1, 2, 24_000)
        assert out.getnframes() == 2_400
    assert speech.say("Okay. Why scale by $\\sqrt{d_k}$?") == audio
    assert fake.calls == ["Okay. Why scale by the square root of d k?"]  # once, then remembered


def test_speaking_problems_are_explained(home):
    with pytest.raises(speech.SpeechError, match="isn't downloaded yet"):
        speech.say("Hello.")
    ready(home)
    with pytest.raises(speech.SpeechError, match="nothing to read"):
        speech.say("  ")


class Response(io.BytesIO):
    """A download in flight: it may answer a Range, stall after some bytes, or end early."""

    def __init__(self, data: bytes, status: int, stall_after: int | None) -> None:
        super().__init__(data)
        self.status = status
        self.stall_after = stall_after

    def read1(self, size: int = -1) -> bytes:
        if self.stall_after is not None and self.tell() >= self.stall_after:
            raise TimeoutError("The read operation timed out")
        limit = size if self.stall_after is None else min(size, self.stall_after - self.tell())
        return super().read1(max(limit, 1))


class Download:
    """Serves model files by URL, as Hugging Face and GitHub would. ``stalls`` makes the next
    requests for a URL stop after that many bytes; ``short`` makes them end early."""

    def __init__(self, files: dict[str, bytes], ranges: bool = True) -> None:
        self.files = files
        self.ranges = ranges
        self.asked: list[tuple[str, str]] = []
        self.stalls: dict[str, list[int]] = {}
        self.short: dict[str, int] = {}

    def __call__(self, request, timeout):
        url = request.full_url
        name = url.rsplit("/", 1)[1]
        start = int(request.get_header("Range", "bytes=0-")[6:-1])
        self.asked.append((name, request.get_header("Range", "")))
        data = self.files[name]
        if url in self.short:
            data = data[: self.short.pop(url)]
        stall = self.stalls.get(url, [None]).pop(0) if self.stalls.get(url) else None
        if start and self.ranges:
            return Response(data[start:], 206, None if stall is None else stall)
        return Response(data, 200, stall)


MODEL, VOICES = b"m" * 300, b"v" * 100


@pytest.fixture
def two_sources(monkeypatch):
    """The two voice files, each from a mirror and from the release, with no waiting between
    tries."""
    files = {"kokoro-v1.0.int8.onnx": MODEL, "voices-v1.0.bin": VOICES}
    sums = {name: (len(data), hashlib.sha256(data).hexdigest()) for name, data in files.items()}
    monkeypatch.setattr(speech, "FILES", sums)
    monkeypatch.setattr(
        speech,
        "_SOURCES",
        {name: (f"https://mirror/{name}", f"https://release/{name}") for name in files},
    )
    monkeypatch.setattr(speech, "_PAUSE", 0)
    monkeypatch.setattr(speech, "_CHUNK", 32)
    serve = Download(files)
    monkeypatch.setattr(speech.urllib.request, "urlopen", serve)
    return serve


def wait_for_download() -> dict:
    for _ in range(300):
        status = speech.status()
        if status["state"] != "downloading":
            return status
        time.sleep(0.01)
    raise AssertionError("the download never finished")


def test_the_voice_downloads_once_and_checks_each_file(home, two_sources):
    speech.download()
    assert wait_for_download() == {"state": "ready", "progress": 1.0, "problem": ""}
    assert (speech.folder() / "voices-v1.0.bin").read_bytes() == VOICES
    assert not list(speech.folder().glob("*.part"))
    speech.download()
    wait_for_download()
    # each file once, from the first source; a file already here isn't fetched again
    assert two_sources.asked == [("kokoro-v1.0.int8.onnx", ""), ("voices-v1.0.bin", "")]


def test_a_stalled_download_carries_on_from_the_other_source(home, two_sources):
    two_sources.stalls["https://mirror/kokoro-v1.0.int8.onnx"] = [128]
    speech.download()
    assert wait_for_download()["state"] == "ready"
    assert (speech.folder() / "kokoro-v1.0.int8.onnx").read_bytes() == MODEL
    assert two_sources.asked[:2] == [
        ("kokoro-v1.0.int8.onnx", ""),
        ("kokoro-v1.0.int8.onnx", "bytes=128-"),  # from the release, where the mirror stopped
    ]


def test_a_source_that_crawls_gives_way_to_the_other(home, two_sources, monkeypatch):
    monkeypatch.setattr(speech, "_PACE", (0.0, 10**9))  # every source counts as slow
    speech.download()
    assert wait_for_download()["state"] == "ready"
    assert (speech.folder() / "kokoro-v1.0.int8.onnx").read_bytes() == MODEL
    # the mirror is left after its first chunk; the release, the last hope, is let finish
    assert two_sources.asked[:2] == [
        ("kokoro-v1.0.int8.onnx", ""),
        ("kokoro-v1.0.int8.onnx", "bytes=32-"),
    ]


def test_a_source_that_ignores_ranges_starts_the_file_over(home, two_sources):
    two_sources.ranges = False
    two_sources.short["https://mirror/kokoro-v1.0.int8.onnx"] = 100  # ends early, no error
    speech.download()
    assert wait_for_download()["state"] == "ready"
    assert (speech.folder() / "kokoro-v1.0.int8.onnx").read_bytes() == MODEL


def test_after_too_many_stalls_the_part_is_kept_for_next_time(home, two_sources):
    for url in ("https://mirror/kokoro-v1.0.int8.onnx", "https://release/kokoro-v1.0.int8.onnx"):
        two_sources.stalls[url] = [20, 20, 20]  # each try gets 20 more bytes of 300
    speech.download()
    status = wait_for_download()
    assert status["state"] == "missing"
    assert "the connection stalled" in status["problem"]
    assert "carries on where it stopped" in status["problem"]
    part = speech.folder() / "kokoro-v1.0.int8.onnx.part"
    assert part.read_bytes() == MODEL[: part.stat().st_size]
    kept = part.stat().st_size
    speech.download()  # Try again
    assert wait_for_download() == {"state": "ready", "progress": 1.0, "problem": ""}
    assert ("kokoro-v1.0.int8.onnx", f"bytes={kept}-") in two_sources.asked


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (TimeoutError("The read operation timed out"), "the connection stalled"),
        (urllib.error.URLError(socket.gaierror(8, "nodename")), "seems to be offline"),
        (urllib.error.URLError(ConnectionRefusedError(61, "refused")), "the server refused"),
        (urllib.error.HTTPError("https://x", 503, "Busy", {}, None), "the server answered 503"),
    ],
)
def test_a_failed_download_says_why_in_plain_words(home, monkeypatch, error, words):
    def fail(request, timeout):
        raise error

    monkeypatch.setattr(speech, "_PAUSE", 0)
    monkeypatch.setattr(speech.urllib.request, "urlopen", fail)
    speech.download()
    assert words in wait_for_download()["problem"]


def test_a_damaged_download_is_thrown_away_and_explained(home, monkeypatch):
    monkeypatch.setattr(speech, "FILES", {"voices-v1.0.bin": (3, "0" * 64)})
    monkeypatch.setattr(speech, "_SOURCES", {})
    monkeypatch.setattr(speech.urllib.request, "urlopen", Download({"voices-v1.0.bin": b"bad"}))
    speech.download()
    status = wait_for_download()
    assert status["state"] == "missing"
    assert status["problem"].startswith("The voice couldn't be downloaded: voices-v1.0.bin")
    assert "start it over" in status["problem"]
    assert not list(speech.folder().iterdir())


def test_an_unexpected_failure_still_ends_the_download(home, monkeypatch):
    def broken(request, timeout):
        raise RuntimeError("something odd")

    monkeypatch.setattr(speech.urllib.request, "urlopen", broken)
    speech.download()
    status = wait_for_download()
    assert (status["state"], status["problem"]) == (
        "missing",
        "The voice couldn't be downloaded: something odd.",
    )


def test_a_voice_that_is_here_shows_no_old_problem(home, monkeypatch):
    monkeypatch.setattr(speech, "_PAUSE", 0)
    monkeypatch.setattr(speech, "_TRIES", 1)

    def offline(request, timeout):
        raise TimeoutError("The read operation timed out")

    monkeypatch.setattr(speech.urllib.request, "urlopen", offline)
    speech.download()
    assert wait_for_download()["problem"]
    ready(home)  # the files arrive some other way
    assert speech.status()["problem"] == ""


def test_a_model_is_let_go_after_a_while_without_use():
    loads: list[int] = []
    model = resident.Resident(lambda: loads.append(1) or object(), idle=0.05)
    with model.use() as first:
        pass
    assert model.loaded
    with model.use() as again:
        assert again is first
    time.sleep(0.2)
    assert not model.loaded
    with model.use():
        pass
    assert len(loads) == 2
    model.release()
    assert not model.loaded


def test_warming_up_says_a_word_so_the_first_question_starts_quickly(home):
    fake = ready(home)
    speech.warm_up()
    assert fake.calls == ["Okay."]
    speech.say("Okay.")
    assert fake.calls == ["Okay."]  # already said once, so it plays at once
