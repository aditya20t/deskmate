"""A quick second opinion on a review answer, from the learner's own Claude Code or Codex."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

from . import apps
from .config import Config

_GRADER = """\
You check one flashcard answer. Compare the learner's answer with the reference answer.
"right": it has the reference's key idea, in any words; extra correct detail is fine. "partly":
the core is there, but something that matters is missing, loose or slightly off; or it is correct
but takes a different route from the one the question asks for. "wrong": the key idea is missing
or wrong.
The answer may be a transcript of speech: ignore filler words and transcription slips, and judge
the ideas.
Feedback: one or two short sentences to the learner, as "you". When it isn't right, name exactly
what was missing or wrong, and the idea that fixes it; if the answer shows a misconception, name
it. When it is right, say in a few words what made it right. The feedback must agree with the
verdict. Never use the em dash.
"""

_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["right", "partly", "wrong"]},
        "feedback": {"type": "string"},
    },
    "required": ["verdict", "feedback"],
}


class GradingError(Exception):
    """The answer couldn't be checked. The message says why."""


_CODEX_SECONDS = 120


async def check(config: Config, question: str, reference: str, answer: str) -> dict[str, str]:
    """A verdict and a line of feedback, from whichever app the tutor runs on."""
    app = apps.chosen(config)
    name = apps.NAMES[app]
    executable = shutil.which(app)
    if executable is None:
        raise GradingError(f"Checking needs {name}, which isn't installed.")
    prompt = (
        f"Question:\n{question}\n\nReference answer:\n{reference}\n\nLearner's answer:\n{answer}"
    )
    failed = f"{name} couldn't check this answer. Rate it yourself this time."
    try:
        if app == "codex":
            result = await _ask_codex(executable, config, prompt, failed)
        else:
            result = await _ask_claude(executable, config, prompt, failed)
    except GradingError:
        raise
    except Exception as exc:
        # Whatever went wrong, the learner can still rate the card themselves.
        raise GradingError(failed) from exc
    if not isinstance(result, dict) or result.get("verdict") not in {"right", "partly", "wrong"}:
        raise GradingError(f"{name} didn't return a verdict. Rate it yourself this time.")
    return {"verdict": result["verdict"], "feedback": str(result.get("feedback", "")).strip()}


async def _ask_claude(executable: str, config: Config, prompt: str, failed: str) -> Any:
    options = ClaudeAgentOptions(
        cli_path=executable,
        cwd=config.folder,
        model=config.tutor.model,
        system_prompt=_GRADER,
        tools=[],
        setting_sources=[],
        strict_mcp_config=True,
        max_turns=2,
        effort="low",
        output_format={"type": "json_schema", "schema": _SCHEMA},
    )
    result: Any = None
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, ResultMessage):
            if message.is_error:
                raise GradingError(message.result or failed)
            result = message.structured_output
    return result


async def _ask_codex(executable: str, config: Config, prompt: str, failed: str) -> Any:
    """One short Codex run with no tools and none of the learner's own Codex settings."""
    with tempfile.TemporaryDirectory(prefix="deskmate-") as folder:
        schema, answer = Path(folder) / "schema.json", Path(folder) / "answer.json"
        schema.write_text(json.dumps(_SCHEMA | {"additionalProperties": False}))
        args = [
            executable,
            "exec",
            "--ignore-user-config",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "-c",
            'model_reasoning_effort="low"',
            "-c",
            'web_search="disabled"',
            "--output-schema",
            str(schema),
            "-o",
            str(answer),
            "-C",
            folder,
        ]
        if config.tutor.codex_model:
            args += ["-m", config.tutor.codex_model]
        process = await asyncio.create_subprocess_exec(
            *args,
            "-",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(
                process.communicate(f"{_GRADER}\n{prompt}".encode()), timeout=_CODEX_SECONDS
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            raise GradingError(failed) from None
        if process.returncode != 0 or not answer.is_file():
            raise GradingError(failed)
        try:
            return json.loads(answer.read_text())
        except ValueError:
            return None
