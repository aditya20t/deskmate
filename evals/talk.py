"""Runs a sample chat: the tutor from the app, in a study folder of its own."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_agent_sdk import delete_session, get_session_messages, project_key_for_directory

from deskmate import days, pieces
from deskmate.config import load_config
from deskmate.tutor import Tutor

if TYPE_CHECKING:
    from .scenarios import Scenario

REPLY_SECONDS = 240


class Broken(Exception):
    """The chat couldn't be finished, such as when a usage limit was reached. It says nothing
    about the teaching, so it isn't marked."""


@dataclass
class Reply:
    said: str  # what the learner wrote
    text: str  # what Buddy answered
    did: list[str] = field(default_factory=list)  # what the app showed of its actions


@dataclass
class Talk:
    replies: list[Reply] = field(default_factory=list)
    verdicts: list[str] = field(default_factory=list)  # of the skills and topics noted, in order
    plan: dict[str, Any] | None = None  # the day plan Buddy saved
    pieces: list[dict[str, Any]] = field(default_factory=list)  # of the plan item it is for
    model: str = ""

    @property
    def last(self) -> str:
        return self.replies[-1].text

    def written(self) -> str:
        """The chat as text, for the judge, the played learner and the saved copy."""
        parts = []
        for number, reply in enumerate(self.replies, 1):
            parts.append(f"LEARNER: {reply.said}")
            parts += [f"[app] {done}" for done in reply.did]
            parts.append(f"TUTOR (reply {number}): {reply.text}")
        return "\n\n".join(parts)


Learner = Callable[[str, Talk], Awaitable[str]]


async def converse(scenario: Scenario, folder: Path, day: date, learner: Learner) -> Talk:
    """Have the scenario's chat in ``folder``. ``learner`` writes what the learner says once the
    scenario's own lines run out."""
    tutor = Tutor(lambda: load_config(folder), lambda: day)
    talk, chat_id = Talk(), ""
    noted = len(_notes(folder))
    try:
        if scenario.review:
            chat_id = tutor.review([])
        if scenario.short:
            item = days.short_sitting(load_config(folder), None, [], frozenset())
            assert item, "The folder has nothing left to study."
            chat_id = tutor.study(item["lane"], item["key"], "", item["name"], item["minutes"])
        if chat_id:
            talk.replies.append(await _answer(tutor, chat_id))
        for turn in range(scenario.turns):
            if turn < len(scenario.lines):
                text = scenario.lines[turn]
            else:
                text = await learner(scenario.learner, talk)
            chat_id = (tutor.send(chat_id, text) if chat_id else tutor.start(text)).id
            talk.replies.append(await _answer(tutor, chat_id))
        talk.model = _model(tutor.chat(chat_id).session, folder)
        talk.pieces = pieces.of(tutor.chat(chat_id))
    finally:
        session = tutor.chat(chat_id).session if chat_id else ""
        await tutor.close()
        _forget(session, folder)
    talk.verdicts = [note["verdict"] for note in _notes(folder)[noted:]]
    talk.plan = days.load_plan(load_config(folder), day)
    return talk


async def _answer(tutor: Tutor, chat_id: str) -> Reply:
    """Wait for the reply, approving any file change it proposes."""
    try:
        async with asyncio.timeout(REPLY_SECONDS):
            async for chat in tutor.follow(chat_id):
                for part in chat.messages[-1]["parts"]:
                    if part.get("state") == "waiting":
                        tutor.answer(chat_id, part["id"], allow=True)
    except TimeoutError as exc:
        raise Broken(f"No reply within {REPLY_SECONDS} seconds.") from exc
    learner, reply = tutor.chat(chat_id).messages[-2:]
    if reply["state"] != "done":
        raise Broken(reply["error"] or f"The reply {reply['state']}.")
    texts = [part["text"].strip() for part in reply["parts"] if part["kind"] == "text"]
    did = [_shown(part) for part in reply["parts"] if part["kind"] != "text"]
    return Reply(learner["text"], "\n\n".join(texts), did)


def _shown(part: dict[str, Any]) -> str:
    if part["kind"] == "step":
        return part["text"]
    if part["kind"] == "change":
        signs = {"added": "+", "removed": "-"}
        lines = [f"{signs.get(line['kind'], ' ')} {line['text']}" for line in part["diff"]]
        return "\n".join([f"Proposed a change to {part['file']}:", *lines])
    return f"Showed a card: {json.dumps(part, ensure_ascii=False)}"


def _notes(folder: Path) -> list[dict[str, Any]]:
    path = folder / ".deskmate" / "skills.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _model(session: str, folder: Path) -> str:
    """The model that answered, which is Claude Code's own choice unless one was set."""
    with suppress(Exception):
        for message in reversed(get_session_messages(session, str(folder))):
            model = message.message.get("model")
            if model:
                return str(model)
    return "unknown"


def _forget(session: str, folder: Path) -> None:
    """Remove the chat from Claude Code's own history, which is the learner's."""
    with suppress(FileNotFoundError, ValueError):
        delete_session(session, str(folder))
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    with suppress(OSError):  # only removes it when empty
        (home / "projects" / project_key_for_directory(folder)).rmdir()
