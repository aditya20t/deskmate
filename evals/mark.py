"""The two parts Claude plays besides Buddy: the learner in longer chats, and the judge."""

from __future__ import annotations

import json
import tempfile
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

from .scenarios import Scenario
from .talk import Broken, Talk

# Fixed, so that two runs are marked by the same judge whatever Buddy runs on.
LEARNER_MODEL = "claude-sonnet-5-5"
JUDGE_MODEL = "claude-sonnet-5-5"

LEARNER = """\
You play a learner in a chat with a tutor, so that the tutor can be tested. Who you are:
{learner}

Write only the learner's next message, the way someone types in a chat: one to three short
sentences. Answer what the tutor asked last. You know what is said above and what the tutor has
taught in this chat, and nothing more. Never act as the tutor, and never mention that this is a
test.
"""

JUDGE = """\
You mark a chat between a tutor and a learner. You get a list of statements about the tutor's
replies, and decide for each one whether it is true of this chat.

- Decide from what is written, not from what the tutor probably meant.
- Decide each statement alone. Whether the teaching was good in other ways doesn't matter.
- First quote the few words that decide it, or say that there are none. Then give the reason in
  one sentence. Only then decide.
- Lines that start with [app] are what the app showed of the tutor's actions, such as a note on
  how the learner did. The learner sees them too.
"""

_MARKS = {
    "type": "object",
    "properties": {
        "marks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "statement": {"type": "integer"},
                    "quote": {"type": "string"},
                    "reason": {"type": "string"},
                    "true": {"type": "boolean"},
                },
                "required": ["statement", "quote", "reason", "true"],
            },
        }
    },
    "required": ["marks"],
}


async def play(learner: str, talk: Talk) -> str:
    """The learner's next message."""
    prompt = f"<chat>\n{talk.written()}\n</chat>\n\nWrite the learner's next message."
    answer = await _ask(LEARNER.format(learner=learner), prompt, LEARNER_MODEL)
    return str(answer.result or "").strip().removeprefix("LEARNER:").strip()


async def mark(scenario: Scenario, talk: Talk, model: str = JUDGE_MODEL) -> dict[str, str]:
    """What each check and statement came to: "" when it holds, or else what went wrong."""
    marks = {name: check(talk) for name, check in scenario.checks.items()}
    return marks | await judge(scenario, talk, model)


async def judge(scenario: Scenario, talk: Talk, model: str = JUDGE_MODEL) -> dict[str, str]:
    """Have the judge decide the scenario's statements."""
    names = list(scenario.statements)
    if not names:
        return {}
    listed = "\n".join(f"{n}. {scenario.statements[name]}" for n, name in enumerate(names, 1))
    prompt = (
        f"What the chat is about: {scenario.about}\n\n<chat>\n{talk.written()}\n</chat>\n\n"
        f"<statements>\n{listed}\n</statements>\n\nMark all {len(names)} statements, in order."
    )
    for _ in range(2):  # it very rarely skips one
        answer = await _ask(JUDGE, prompt, model, _MARKS)
        found = {each["statement"]: each for each in (answer.structured_output or {})["marks"]}
        if set(found) == set(range(1, len(names) + 1)):
            return {name: _wrong(found[n]) for n, name in enumerate(names, 1)}
    raise Broken("The judge didn't mark every statement.")


def _wrong(found: dict[str, Any]) -> str:
    return "" if found["true"] else f"{found['reason']} Quote: {json.dumps(found['quote'])}"


async def _ask(
    system: str, prompt: str, model: str, schema: dict[str, Any] | None = None
) -> ResultMessage:
    """One question to Claude, outside any folder and kept out of its history."""
    with tempfile.TemporaryDirectory(prefix="deskmate-evals-") as folder:
        options = ClaudeAgentOptions(
            cwd=folder,
            model=model,
            system_prompt=system,
            tools=[],
            setting_sources=[],
            strict_mcp_config=True,
            extra_args={"no-session-persistence": None},
            output_format={"type": "json_schema", "schema": schema} if schema else None,
        )
        async for message in query(prompt=prompt, options=options):
            if isinstance(message, ResultMessage):
                if message.is_error or (schema and not message.structured_output):
                    raise Broken(message.result or "; ".join(message.errors or ["No answer."]))
                return message
    raise Broken("Claude gave no answer.")
