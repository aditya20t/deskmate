"""Checking a review answer, with a fake Claude Code."""

import pytest
from claude_agent_sdk import ResultMessage

from study_app import grading
from study_app.config import load_config


@pytest.fixture
def config(tmp_path, monkeypatch):
    (tmp_path / ".study-app").mkdir()
    (tmp_path / ".study-app" / "config.toml").write_text('[deck]\nfile = "cards.md"\n')
    monkeypatch.setattr(grading.shutil, "which", lambda name: f"/bin/{name}")
    return load_config(tmp_path)


def answer_with(monkeypatch, *, output=None, error=""):
    seen = {}

    async def query(prompt, options):
        seen.update(prompt=prompt, options=options)
        yield ResultMessage(
            "success", 1, 1, bool(error), 1, "s", result=error or "ok", structured_output=output
        )

    monkeypatch.setattr(grading, "query", query)
    return seen


async def test_returns_the_verdict(config, monkeypatch):
    seen = answer_with(monkeypatch, output={"verdict": "partly", "feedback": " Missing why. "})
    result = await grading.check(config, "Why scale?", "Softmax saturates.", "To be smaller")
    assert result == {"verdict": "partly", "feedback": "Missing why."}
    assert "Reference answer:\nSoftmax saturates." in seen["prompt"]
    assert "Learner's answer:\nTo be smaller" in seen["prompt"]
    options = seen["options"]
    assert (options.tools, options.setting_sources, options.cwd) == ([], [], config.folder)


@pytest.mark.parametrize(
    ("output", "error", "message"),
    [
        (None, "Credit balance is too low", "Credit balance"),
        ({"verdict": "maybe"}, "", "didn't return a verdict"),
        (None, "", "didn't return a verdict"),
    ],
)
async def test_explains_failures(config, monkeypatch, output, error, message):
    answer_with(monkeypatch, output=output, error=error)
    with pytest.raises(grading.GradingError, match=message):
        await grading.check(config, "q", "a", "b")


async def test_needs_claude_code(config, monkeypatch):
    monkeypatch.setattr(grading.shutil, "which", lambda name: None)
    with pytest.raises(grading.GradingError, match="isn't installed"):
        await grading.check(config, "q", "a", "b")


async def test_a_crash_is_explained(config, monkeypatch):
    async def query(prompt, options):
        raise RuntimeError("Command failed with exit code 1")
        yield

    monkeypatch.setattr(grading, "query", query)
    with pytest.raises(grading.GradingError, match="couldn't check"):
        await grading.check(config, "q", "a", "b")
