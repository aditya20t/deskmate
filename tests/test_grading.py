"""Checking a review answer, with a fake Claude Code."""

import json
import sys
from pathlib import Path

import pytest
from claude_agent_sdk import ResultMessage

from deskmate import apps, grading
from deskmate.config import load_config


@pytest.fixture
def config(tmp_path, monkeypatch):
    (tmp_path / ".deskmate").mkdir()
    (tmp_path / ".deskmate" / "config.toml").write_text('[deck]\nfile = "cards.md"\n')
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


@pytest.fixture
def codex(config, tmp_path, monkeypatch):
    """Codex chosen, with a stand-in `codex exec` that answers from a script."""
    command = tmp_path / "codex"
    fake = Path(__file__).with_name("fake_codex.py")
    command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
    command.chmod(0o755)
    monkeypatch.setattr(grading.shutil, "which", lambda name: str(command))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("FAKE_CODEX_SCRIPT", str(tmp_path / "script.json"))
    apps.choose(config, "codex")
    return tmp_path


async def test_codex_checks_an_answer_with_no_tools_or_own_settings(config, codex):
    answer = {"verdict": "right", "feedback": " Yes. "}
    (codex / "script.json").write_text(json.dumps({"answer": answer}))
    result = await grading.check(config, "Why scale?", "Softmax saturates.", "Saturation")
    assert result == {"verdict": "right", "feedback": "Yes."}
    (run,) = [json.loads(line) for line in (codex / "log.jsonl").read_text().splitlines()]
    args = run["args"]
    assert args[0] == "exec" and "--ignore-user-config" in args and "--ephemeral" in args
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert "Reference answer:\nSoftmax saturates." in run["stdin"]
    assert "You check one flashcard answer." in run["stdin"]


async def test_a_codex_failure_is_explained(config, codex):
    (codex / "script.json").write_text(json.dumps({"exit": 1}))
    with pytest.raises(grading.GradingError, match="Codex couldn't check"):
        await grading.check(config, "q", "a", "b")
    (codex / "script.json").write_text(json.dumps({"answer": {"verdict": "maybe"}}))
    with pytest.raises(grading.GradingError, match="Codex didn't return a verdict"):
        await grading.check(config, "q", "a", "b")
