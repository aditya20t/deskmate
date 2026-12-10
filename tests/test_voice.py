"""Speech to text, with a fake model: the real one is a large download."""

import io
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from study_app import voice


def wav(samples: np.ndarray, rate: int = voice.RATE, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def tone(seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * voice.RATE)) / voice.RATE
    return 0.3 * np.sin(2 * np.pi * 220 * t)


def quiet(seconds: float) -> np.ndarray:
    return np.random.default_rng(0).normal(0, 0.0005, int(seconds * voice.RATE))


class FakeModel:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[tuple[int, str]] = []

    def transcribe(self, samples, initial_prompt, language):
        assert language == "en"
        self.calls.append((len(samples), initial_prompt))
        return [SimpleNamespace(text=f" {part}") for part in self.text.split("|")]


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel("Um, attention weighs|the values, you know.")
    monkeypatch.setattr(voice, "_load", lambda: fake)
    return fake


def test_transcribes_only_the_speech(model):
    audio = wav(np.concatenate([quiet(3), tone(2), quiet(4)]))
    result = voice.transcribe(audio, hint="What does attention do?")
    assert result["text"] == "Um, attention weighs the values, you know."
    assert result["seconds"] == pytest.approx(2, abs=0.2)
    assert result["fillers"] == 2
    assert result["fillerWords"] == {"um": 1, "you know": 1}
    length, prompt = model.calls[0]
    assert length / voice.RATE == pytest.approx(3, abs=0.3)  # the speech, padded half a second
    assert prompt.endswith("What does attention do?")


def test_silence_and_steady_hum_are_explained(model):
    with pytest.raises(voice.VoiceError, match="didn't hear"):
        voice.transcribe(wav(quiet(3)))
    hum = 0.01 * np.sin(2 * np.pi * 50 * np.arange(3 * voice.RATE) / voice.RATE)
    with pytest.raises(voice.VoiceError, match="didn't hear"):
        voice.transcribe(wav(hum))
    assert model.calls == []


def test_speech_with_no_pause_is_kept(model):
    voice.transcribe(wav(tone(2)))
    assert model.calls[0][0] == 2 * voice.RATE


@pytest.mark.parametrize(
    ("audio", "message"),
    [
        (b"not audio", "didn't arrive as audio"),
        (wav(tone(1), rate=44_100), "16 kHz mono"),
        (wav(np.repeat(tone(1), 2), channels=2), "16 kHz mono"),
    ],
)
def test_bad_recordings_are_explained(model, audio, message):
    with pytest.raises(voice.VoiceError, match=message):
        voice.transcribe(audio)


def test_empty_text_is_explained(monkeypatch):
    monkeypatch.setattr(voice, "_load", lambda: FakeModel("  "))
    with pytest.raises(voice.VoiceError, match="couldn't make out"):
        voice.transcribe(wav(tone(2)))


def test_delivery_counts_pace_and_fillers():
    text = "So, like, I mean the model is, uh, basically a kind of lookup. Umm, yes."
    result = voice.delivery(text, 6)
    assert result["words"] == 15
    assert result["wpm"] == 150
    assert result["fillerWords"] == {
        "um": 1,
        "uh": 1,
        "like": 1,
        "I mean": 1,
        "basically": 1,
        "kind of": 1,
    }
    assert voice.delivery("I like it", 10)["fillers"] == 0  # "like" as a verb isn't a filler
    assert voice.delivery("hi", 0.5)["wpm"] == 0
