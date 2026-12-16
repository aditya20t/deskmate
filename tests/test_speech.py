"""Reading the interviewer's words aloud, with a fake voice: the real one is a large download."""

import hashlib
import io
import time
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
            "What happens to softmax of QK transpose over the square root of d k as d k grows?",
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


class Download:
    """Serves each model file, as GitHub's release downloads would."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.asked: list[str] = []

    def __call__(self, request, timeout):
        name = request.full_url.rsplit("/", 1)[1]
        self.asked.append(name)
        return io.BytesIO(self.files[name])


def wait_for_download() -> dict:
    for _ in range(200):
        status = speech.status()
        if status["state"] != "downloading":
            return status
        time.sleep(0.01)
    raise AssertionError("the download never finished")


def test_the_voice_downloads_once_and_checks_each_file(home, monkeypatch):
    files = {"kokoro-v1.0.int8.onnx": b"m" * 300, "voices-v1.0.bin": b"v" * 100}
    sums = {name: (len(data), hashlib.sha256(data).hexdigest()) for name, data in files.items()}
    monkeypatch.setattr(speech, "FILES", sums)
    serve = Download(files)
    monkeypatch.setattr(speech.urllib.request, "urlopen", serve)
    speech.download()
    assert wait_for_download() == {"state": "ready", "progress": 1.0, "problem": ""}
    assert (speech.folder() / "voices-v1.0.bin").read_bytes() == files["voices-v1.0.bin"]
    assert not list(speech.folder().glob("*.part"))
    speech.download()
    wait_for_download()
    assert serve.asked == list(files)  # a file that is already here isn't fetched again


def test_a_damaged_download_is_thrown_away_and_explained(home, monkeypatch):
    monkeypatch.setattr(speech, "FILES", {"voices-v1.0.bin": (3, "0" * 64)})
    monkeypatch.setattr(speech.urllib.request, "urlopen", Download({"voices-v1.0.bin": b"bad"}))
    speech.download()
    status = wait_for_download()
    assert status["state"] == "missing"
    assert status["problem"].startswith("The voice couldn't be downloaded: voices-v1.0.bin")
    assert not list(speech.folder().iterdir())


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
