"""A quick second opinion on a review answer, from the learner's own Claude Code."""

from __future__ import annotations

import shutil
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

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


_FAILED = "Claude Code couldn't check this answer. Rate it yourself this time."


class GradingError(Exception):
    """The answer couldn't be checked. The message says why."""


async def check(config: Config, question: str, reference: str, answer: str) -> dict[str, str]:
    executable = shutil.which("claude")
    if executable is None:
        raise GradingError("Checking needs Claude Code, which isn't installed.")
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
    prompt = (
        f"Question:\n{question}\n\nReference answer:\n{reference}\n\nLearner's answer:\n{answer}"
    )
    result: Any = None
    try:
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, ResultMessage):
                if message.is_error:
                    raise GradingError(message.result or _FAILED)
                result = message.structured_output
    except GradingError:
        raise
    except Exception as exc:
        # Whatever went wrong, the learner can still rate the card themselves.
        raise GradingError(_FAILED) from exc
    if not isinstance(result, dict) or result.get("verdict") not in {"right", "partly", "wrong"}:
        raise GradingError("Claude Code didn't return a verdict. Rate it yourself this time.")
    return {"verdict": result["verdict"], "feedback": str(result.get("feedback", "")).strip()}
