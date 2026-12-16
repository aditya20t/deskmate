"""Speech to text while the learner speaks, with a fake model: the real one is a large download."""

import itertools
from concurrent.futures import Future
from types import SimpleNamespace

import numpy as np
import pytest

from deskmate import voice

PIECE = voice.RATE // 4  # the page sends a quarter second at a time
SAID = "Um, attention weighs the values, you know."


def pcm(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


def tone(seconds: float, pitch: int = 220) -> np.ndarray:
    t = np.arange(int(seconds * voice.RATE)) / voice.RATE
    return 0.3 * np.sin(2 * np.pi * pitch * t)


def quiet(seconds: float) -> np.ndarray:
    return np.random.default_rng(0).normal(0, 0.0005, int(seconds * voice.RATE))


class FakeModel:
    """Hears a tone as words: each pitch says its own text, so a phrase reads the same whether
    it is written out while it is spoken or once it is done."""

    def __init__(self, said: dict[int, str]) -> None:
        self.said = said
        self.calls: list[tuple[float, str]] = []

    def transcribe(self, samples, initial_prompt, language):
        assert language == "en"
        self.calls.append((len(samples) / voice.RATE, initial_prompt))
        spectrum = np.abs(np.fft.rfft(samples))
        pitch = round(int(np.argmax(spectrum)) * voice.RATE / len(samples) / 10) * 10
        return [SimpleNamespace(text=f" {part}") for part in self.said.get(pitch, "").split("|")]


class AtOnce:
    """Writes each phrase down straight away, so the tests see every step in order."""

    def submit(self, work, *args):
        future: Future[str] = Future()
        try:
            future.set_result(work(*args))
        except Exception as exc:
            future.set_exception(exc)
        return future


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel(
        {220: "Um, attention weighs|the values, you know.", 440: "Like, a sum. [BLANK_AUDIO]"}
    )
    monkeypatch.setattr(voice, "_load", lambda: fake)
    monkeypatch.setattr(voice, "_worker", AtOnce())
    voice._whisper.release()
    yield fake
    voice._whisper.release()


def speak(answer: voice.LiveAnswer, *parts: np.ndarray) -> list[dict]:
    """Send the parts a quarter second at a time, and return each update."""
    audio = pcm(np.concatenate(parts))
    return [answer.add(audio[i : i + 2 * PIECE]) for i in range(0, len(audio), 2 * PIECE)]


def test_each_phrase_is_written_down_when_it_ends(model):
    answer = voice.LiveAnswer("What does attention do?")
    updates = speak(answer, quiet(1), tone(2), quiet(1.5), tone(1.5, pitch=440), quiet(1))
    written = [update["text"] for update in updates]
    assert written[0] == ""
    assert SAID in written  # the first phrase, before the second began
    result = answer.finish()
    assert result["text"] == f"{SAID} Like, a sum."
    assert result["seconds"] == pytest.approx(5, abs=0.3)  # first word to last, pauses included
    assert result["fillerWords"] == {"um": 1, "you know": 1}
    first = next(prompt for length, prompt in model.calls if length > 2.4)
    second = model.calls[-1]
    assert first.endswith("What does attention do?")
    assert second[1].endswith(f"What does attention do? {SAID}")
    assert second[0] == pytest.approx(2.1, abs=0.1)  # the phrase, with a little quiet around it


def test_the_update_says_whether_the_learner_is_speaking_and_how_long_it_has_been_quiet(model):
    answer = voice.LiveAnswer()
    before = speak(answer, quiet(1))[-1]
    assert (before["heard"], before["speaking"], before["quiet"]) == (False, False, 0.0)
    during = speak(answer, tone(1))[-1]
    assert (during["heard"], during["speaking"]) == (True, True)
    after = speak(answer, quiet(2))[-1]
    assert (after["speaking"], after["quiet"]) == (False, pytest.approx(2, abs=0.2))


def test_a_long_phrase_shows_up_while_it_is_spoken_and_never_shrinks(model):
    answer = voice.LiveAnswer()
    shown = [update["text"] for update in speak(answer, tone(2.5), quiet(1))]
    assert shown[8] == SAID  # written out while still being spoken, two seconds in
    assert all(len(after) >= len(before) for before, after in itertools.pairwise(shown))
    assert answer.finish()["text"] == SAID


def test_silence_hum_and_a_click_are_not_speech(model):
    hum = 0.01 * np.sin(2 * np.pi * 50 * np.arange(3 * voice.RATE) / voice.RATE)
    for audio in (quiet(3), hum, np.concatenate([quiet(1), tone(0.1), quiet(3)])):
        answer = voice.LiveAnswer()
        speak(answer, audio)
        with pytest.raises(voice.VoiceError, match="didn't hear"):
            answer.finish()
    assert model.calls == []


def test_a_very_long_phrase_is_cut_where_it_is_quietest(model, monkeypatch):
    monkeypatch.setattr(voice, "PARTIAL", 10_000)  # only the two halves are written down
    answer = voice.LiveAnswer()
    speak(answer, tone(13), quiet(0.3), tone(5), quiet(1))
    answer.finish()
    # cut in the short breath in its last three seconds, not where it happened to reach 15 s
    (first, cut), (after, last) = answer._spans
    assert (first, last) == (0, 182)
    assert 130 <= cut < after <= 133
    # no word is heard twice: the two halves share no audio
    (head, _), (tail, _) = model.calls
    assert head + tail == pytest.approx(13 + 0.3 + 5 + 0.3, abs=0.01)


def test_problems_are_explained(model, monkeypatch):
    answer = voice.LiveAnswer()
    with pytest.raises(voice.VoiceError, match="arrived broken"):
        answer.add(b"odd")
    monkeypatch.setattr(voice, "MAX_SECONDS", 1)
    with pytest.raises(voice.VoiceError, match="over 10 minutes"):
        speak(answer, tone(2))
    monkeypatch.setattr(voice, "MAX_SECONDS", 600)
    nothing = voice.LiveAnswer()
    speak(nothing, tone(1, pitch=880), quiet(1))  # a pitch the fake hears no words in
    with pytest.raises(voice.VoiceError, match="couldn't make out"):
        nothing.finish()


def test_a_model_that_cant_load_is_explained_in_the_update(monkeypatch):
    def broken():
        raise voice.VoiceError("The speech model couldn't be loaded: no space.")

    monkeypatch.setattr(voice, "_load", broken)
    monkeypatch.setattr(voice, "_worker", AtOnce())
    voice._whisper.release()
    answer = voice.LiveAnswer()
    assert speak(answer, tone(1), quiet(1))[-1]["problem"].endswith("no space.")
    with pytest.raises(voice.VoiceError, match="no space"):
        answer.finish()


def test_answers_are_kept_until_finished_or_forgotten(model):
    key = voice.start("hint")
    voice.answer(key).add(pcm(np.concatenate([tone(1), quiet(1)])))
    assert voice.finish(key)["text"] == SAID
    with pytest.raises(voice.VoiceError, match="has ended"):
        voice.answer(key)
    old = voice.start()
    voice.answer(old).touched -= voice.FORGET + 1
    voice.start()
    with pytest.raises(voice.VoiceError, match="has ended"):
        voice.answer(old)
    dropped = voice.start()
    voice.drop(dropped)
    with pytest.raises(voice.VoiceError, match="has ended"):
        voice.finish(dropped)


@pytest.mark.parametrize(
    ("memory", "name"), [(16 * 2**30, "small.en"), (4 * 2**30, "base.en"), (0, "small.en")]
)
def test_the_model_fits_the_computers_memory(monkeypatch, memory, name):
    monkeypatch.setattr(voice, "_memory", lambda: memory)
    assert voice.model_name() == name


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
