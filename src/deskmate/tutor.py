"""Runs chats on the learner's own Claude Code or Codex, whichever they chose.

Claude Code or Codex keeps the sign-in. This module sends it messages, shows its replies as they
arrive, and holds every file change until the learner approves it. Each chat keeps its connection
open for a while after a reply, so the next one starts quickly. Codex's side is in codex_tutor.
"""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    Message,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolPermissionContext,
    ToolUseBlock,
    get_session_info,
)

from . import (
    accounts,
    apps,
    claude_history,
    codex_tutor,
    lookback,
    pieces,
    review,
    skills,
    transcript,
    tutor_tools,
    wrapup,
)
from .access import TOOLS, Access, describe_change
from .chats import Chat, ChatStore, item_chat, now, title_for
from .config import Config
from .files import StudyFileError
from .mock_types import MOCK_TYPES, mock_name
from .tutor_prompt import (
    CHECK_IN_GUIDE,
    LEARN_GUIDE,
    LOOK_BACK_GUIDE,
    learner_profile,
    study_snapshot,
    system_prompt,
)
from .views import join_names

_HISTORY_LIMIT = 40_000
_TRANSCRIPT_LIMIT = 20_000
_BRIEF_LIMIT = 4_000
_FOCUS_LIMIT = 200
_FRAME_SECONDS = 0.05  # group quick updates, so a fast reply does not flood the page
_IDLE_SECONDS = 15 * 60  # how long a chat's connection stays open after a reply
START_MOCK = "I'm ready. Let's start."
END_MOCK = "Please end the interview now and give me my scorecard."
LISTENING = "(The candidate is listening: start your reply with what you say, in <say>...</say>.)"


class TutorError(Exception):
    """The request can't be done right now. The message is shown to the learner."""


class ChatNotFound(Exception):
    """No chat has that ID."""


class Turn:
    """One reply in progress."""

    def __init__(
        self, tutor: Tutor, chat: Chat, reply: dict[str, Any], config: Config, app: str
    ) -> None:
        self.tutor = tutor
        self.chat = chat
        self.reply = reply
        self.config = config
        self.app = app
        self.access = Access.from_config(config)
        self.task: asyncio.Task[None] | None = None
        self.stopping = False
        self.error_kind = ""
        self.version = 0
        self.signal = asyncio.Event()
        self._waiting: dict[str, asyncio.Future[bool]] = {}

    @property
    def parts(self) -> list[dict[str, Any]]:
        return self.reply["parts"]

    @property
    def finished(self) -> bool:
        return self.reply["state"] != "running"

    def changed(self) -> None:
        self.version += 1
        self.signal.set()
        self.signal = asyncio.Event()

    def show(self, part: dict[str, Any]) -> None:
        self.parts.append(part)
        self.changed()

    def write(self, part: dict[str, Any], text: str, *, whole: bool = False) -> None:
        """Add ``text`` to a text part as it streams in, or with ``whole``, set all of it. In an
        interview, a transcript in <say>...</say> moves out of the text into "spoken", for the
        interviewer's voice to read."""
        if self.chat.kind != "mock":
            part["text"] = text if whole else part["text"] + text
        else:
            part["raw"] = text if whole else part.get("raw", part["text"]) + text
            part["text"], spoken, complete = transcript.split(part["raw"], finished=whole)
            if spoken is not None:
                part |= {"spoken": spoken, "spokenDone": complete}
        self.changed()

    def today(self) -> date:
        return self.tutor.today()

    def new_mock(self, kind: str, focus: str, minutes: int, brief: str) -> Chat:
        return self.tutor.create_mock(kind, focus, minutes, source=self.chat.id, brief=brief)

    def finish_mock(self, result: dict[str, Any]) -> None:
        self.chat.meta |= {"state": "done", "finished": now(), **result}
        self.show({"kind": "scorecard", **result})

    def plan_interview(self, topics: list[str]) -> None:
        """Set the topics an interview will cover. Those already noted keep their place."""
        noted = [note["topic"] for note in self.chat.meta.get("notes") or []]
        self.chat.meta["plan"] = noted + [topic for topic in topics if topic not in noted]
        self.changed()

    def note_topic(self, topic: str, verdict: str, note: str) -> None:
        """Note how a topic of an interview went; noting a topic again replaces its note."""
        notes = [old for old in self.chat.meta.get("notes") or [] if old["topic"] != topic]
        self.chat.meta["notes"] = [*notes, {"topic": topic, "verdict": verdict, "note": note}]
        self.changed()

    def finish_topic(self, number: int, verdict: str, **said: str) -> tuple[dict[str, Any], str]:
        """Note how a topic of a review went, and return it with the day it comes back, and what
        Buddy needs for the next topic."""
        when = skills.moment(self.today())
        topic = review.finish(self.config, self.chat, number, verdict, when, **said)
        built = skills.build(self.config, when)
        return topic, review.brief(self.config, built, self.chat, when)

    def handle(self, message: Message) -> None:
        """Show one of Claude Code's messages."""
        if isinstance(message, SystemMessage) and message.subtype == "init":
            self.chat.session = message.data.get("session_id", self.chat.session)
        elif isinstance(message, StreamEvent):
            self._stream(message.event)
        elif isinstance(message, AssistantMessage):
            if message.error:
                self.error_kind = message.error
            for block in message.content:
                if isinstance(block, ToolUseBlock):
                    self.step(block.name, block.input)
                elif isinstance(block, TextBlock) and not message.error:
                    self.settle(block.text)
        elif isinstance(message, ResultMessage):
            self.chat.session = message.session_id or self.chat.session
            if message.is_error and not self.stopping:
                self.fail(message.result or "; ".join(message.errors or []))

    def _stream(self, event: dict[str, Any]) -> None:
        if event.get("type") == "content_block_start":
            if event["content_block"].get("type") == "text":
                self.show({"kind": "text", "text": ""})
        elif event.get("type") == "content_block_delta":
            text = event["delta"].get("text")
            if text and self.parts and self.parts[-1]["kind"] == "text":
                self.write(self.parts[-1], text)

    def settle(self, text: str) -> None:
        """Make sure a finished block is shown in full, even if it never streamed."""
        written = (part for part in self.parts if part["kind"] == "text")
        same = next((part for part in written if part.get("raw", part["text"]) == text), None)
        if same is None:
            same = {"kind": "text", "text": ""}
            self.parts.append(same)
        self.write(same, text, whole=True)

    def step(self, tool: str, values: dict[str, Any]) -> None:
        """Show what Buddy looked at, in a word or two.

        The page counts a run of these by their first words (see Parts.tsx), as in "Searched the
        web 8 times", so a new kind of step needs a phrase there too.
        """
        file = self.access.label(
            self.access.resolve(values.get("file_path") or values.get("path") or ".")
        )
        if tool == "WebSearch":
            label = f"Searched the web for {values.get('query', '')}"
        elif tool == tutor_tools.PREFIX + "add_paper":
            label = "Saving the paper"
        elif tool not in {"Read", "Grep", "Glob"}:
            return  # Edits and the study tools have their own cards.
        elif self.access.decide(tool, values)[0] == "deny":
            label = f"Skipped {file}, which isn't shared with Buddy"
        elif tool == "Read":
            label = f"Read {file}"
        else:
            label = f"Looked through {file}"
        if not self.parts or self.parts[-1] != {"kind": "step", "text": label}:
            self.show({"kind": "step", "text": label})

    async def ask(self, tool: str, values: dict[str, Any]) -> bool:
        """Show a file change and wait for the learner's answer."""
        path = self.access.resolve(values.get("file_path", ""))
        part = {
            "kind": "change",
            "id": uuid.uuid4().hex,
            "file": self.access.label(path),
            "isNew": not path.exists(),
            "diff": describe_change(path, tool, values),
            "state": "waiting",
        }
        answer: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._waiting[part["id"]] = answer
        self.show(part)
        try:
            allowed = await answer
            part["state"] = "allowed" if allowed else "declined"
            return allowed
        except asyncio.CancelledError:
            part["state"] = "declined"
            raise
        finally:
            del self._waiting[part["id"]]
            self.changed()

    def answer(self, change_id: str, allow: bool) -> bool:
        waiting = self._waiting.get(change_id)
        if waiting is None or waiting.done():
            return False
        waiting.set_result(allow)
        return True

    def decline_all(self) -> None:
        for change_id in list(self._waiting):
            self.answer(change_id, False)

    def fail(self, detail: str) -> None:
        self.reply["state"] = "failed"
        self.reply["error"] = _explain(self.app, self.error_kind, detail)


@dataclass(frozen=True)
class _Setup:
    """What a connection was started with; a change needs a new connection."""

    app: str
    folder: str
    model: str | None
    prompt: str
    kind: str


class _Connection:
    """One chat's open Claude Code session. Its callbacks act on whichever reply is running."""

    def __init__(self, setup: _Setup) -> None:
        self.setup = setup
        self.client: ClaudeSDKClient | None = None
        self.turn: Turn | None = None
        self.closer: asyncio.TimerHandle | None = None

    def current(self) -> Turn:
        if self.turn is None:
            raise RuntimeError("No reply is running.")
        return self.turn

    @property
    def ready(self) -> bool:
        return self.client is not None

    async def open(self, executable: str, config: Config, chat: Chat, resume: str | None) -> bool:
        self.client = ClaudeSDKClient(options=self._options(executable, config, chat, resume))
        await self.client.connect()
        return True

    async def run(self, turn: Turn, prompt: str) -> None:
        """Send one message and show the reply until it ends."""
        assert self.client is not None
        await self.client.query(prompt)
        async for message in self.client.receive_response():
            turn.handle(message)

    async def interrupt(self) -> None:
        if self.client is not None:
            await self.client.interrupt()

    async def close(self) -> None:
        if self.closer:
            self.closer.cancel()
        client, self.client = self.client, None
        if client is not None:
            with suppress(Exception):
                await asyncio.wait_for(client.disconnect(), timeout=5)

    def _options(
        self, executable: str, config: Config, chat: Chat, resume: str | None
    ) -> ClaudeAgentOptions:
        async def gate(values: dict[str, Any], _id: str | None, _context: Any) -> dict[str, Any]:
            # Runs before every tool, so a folder's own settings can't skip the approval step.
            decision, reason = "deny", "No reply is running."
            if self.turn is not None:
                decision, reason = self.turn.access.decide(
                    values["tool_name"], values["tool_input"]
                )
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            }

        async def approve(
            tool: str, values: dict[str, Any], _context: ToolPermissionContext
        ) -> PermissionResultAllow | PermissionResultDeny:
            turn = self.turn
            if turn is None:
                return PermissionResultDeny(message="No reply is running.")
            decision, reason = turn.access.decide(tool, values)
            if decision == "deny":
                return PermissionResultDeny(message=reason)
            if decision == "allow" or await turn.ask(tool, values):
                return PermissionResultAllow()
            return PermissionResultDeny(message="The learner declined this change.")

        return ClaudeAgentOptions(
            cli_path=executable,
            cwd=config.folder,
            model=config.tutor.model,
            system_prompt=self.setup.prompt,
            tools=TOOLS,
            mcp_servers={tutor_tools.SERVER: tutor_tools.server(self.current, chat)},
            setting_sources=["project"],
            strict_mcp_config=True,
            hooks={"PreToolUse": [HookMatcher(hooks=[gate])]},
            can_use_tool=approve,
            include_partial_messages=True,
            resume=resume,
        )


class Tutor:
    """All chats. Every method runs on the server's event loop, so no locks are needed."""

    def __init__(self, config: Callable[[], Config], today: Callable[[], date]) -> None:
        self._config = config
        self.today = today
        self._turns: dict[str, Turn] = {}
        self._connections: dict[str, _Connection | codex_tutor.CodexConnection] = {}

    def chats(self) -> list[Chat]:
        config = self._config()
        store = ChatStore(config.chats)
        claude_history.sync(config.folder, store)
        return store.list()

    def find(self, chat_id: str) -> Chat | None:
        """The chat, or None when there is no such chat any more."""
        if not chat_id:
            return None
        try:
            return self.chat(chat_id)
        except (ChatNotFound, StudyFileError):
            return None

    def chat(self, chat_id: str) -> Chat:
        turn = self._turns.get(chat_id)
        if turn:
            return turn.chat
        chat = self._store().load(chat_id)
        if chat is None or chat.meta.get("deleted"):
            raise ChatNotFound
        last = chat.messages[-1] if chat.messages else {}
        if last.get("state") == "running":
            _stop(last)  # The app closed while this reply was being written.
        return chat

    def start(
        self,
        text: str,
        kind: str = "chat",
        meta: dict[str, Any] | None = None,
        prompted: bool = False,
        title: str = "",
    ) -> Chat:
        """Start a chat with its first message. ``prompted`` says the app wrote it for the
        learner, from a button, so it doesn't count as study on its own. The chat is named
        ``title``, or after the message when there is none."""
        title = title or text
        if kind == "paper":
            title = (meta or {}).get("title") or title
        source = self._store().load((meta or {}).get("continues", ""))
        if source:
            title = source.title  # carrying on an earlier chat, so keep its name
        chat = Chat.new(title, kind=kind, meta=meta)
        return self._send(chat, text, None, prompted)

    def study(self, lane: str, key: str, code: str, label: str, minutes: int = 0) -> str:
        """The chat for an item of a lane: the newest one started for it, so that coming back
        carries on where it left off, or else a new one named after the item. ``minutes`` is how
        long the learner has when that is enough for a piece of it only: Buddy then goes straight
        to the next piece and keeps to that time."""
        item = {"lane": lane, "key": key, "code": code}
        meta: dict[str, Any] = {"item": item}
        opener = f"Let's study {label}."
        found = self._studied_in(item, opener, label)
        if found and minutes:
            self._sit_down(self.chat(found), minutes)
        if found:
            return found
        if minutes:
            opener = f"I have {minutes} minutes. Let's do one piece of {label}."
            meta["sitting"] = pieces.sitting(minutes, messages=2)
        return self.start(opener, meta=meta, prompted=True, title=label).id

    def _studied_in(self, item: dict[str, str], opener: str, label: str) -> str:
        """The chat an item was studied in before, or ""."""
        chats = self._store().list()
        found = item_chat(chats, item["lane"], item["key"], item["code"])
        if found:
            return found
        # A chat started for the item before chats kept their item: it carries on, renamed.
        for chat in chats:
            first = chat.messages[0] if chat.messages else {}
            if chat.kind == "chat" and first.get("text") == opener and chat.id not in self._turns:
                chat.meta["item"] = item
                chat.title = title_for(label)
                self._store().save(chat)
                return chat.id
        return ""

    def _sit_down(self, chat: Chat, minutes: int) -> None:
        """Go on with the next piece of the chat's item for ``minutes``. When Buddy already asked
        for that and the learner hasn't answered yet, the chat only opens, with a new clock."""
        if chat.id in self._turns:
            return
        count = len(chat.messages)
        last = chat.messages[-1] if chat.messages else {}
        waiting = chat.meta.get("sitting", {}).get("messages") == count
        if waiting and last.get("state") == "done":
            chat.meta["sitting"] = pieces.sitting(minutes, count)
            self._store().save(chat)
        else:
            chat.meta["sitting"] = pieces.sitting(minutes, count + 2)
            self._send(chat, f"I have {minutes} minutes. Let's do the next piece.", None, True)

    def review(self, keys: list[str]) -> str:
        """The review chat for these topics, or with none given, for what is due: the one under
        way today, so coming back carries on, or else a new one."""
        config, day = self._config(), self.today()
        going = review.current(self._store().list(), day, keys)
        if going:
            return going.id
        when = skills.moment(day)
        topics = review.choose(config, skills.build(config, when), when, keys)
        if not topics:
            raise TutorError(
                "Those topics aren't up for review any more. Refresh to see what is."
                if keys
                else "Nothing is due for review today."
            )
        if keys:
            title = join_names([topic.name for topic in topics])
            opener = f"Let's review {title}."
        else:
            title = f"Review for {day:%A} {day.day} {day:%B}"
            opener = "Let's start today's review."
        meta = {"review": review.plan(topics, day, is_due=not keys)}
        return self.start(opener, kind="review", meta=meta, prompted=True, title=title).id

    def learn(self, skill_id: str) -> str:
        """The chat that teaches a skill the learner hasn't studied yet: the one started for it
        before, so coming back carries on, or else a new one."""
        config, when = self._config(), skills.moment(self.today())
        for chat in self._store().list():
            if (chat.meta.get("skill") or {}).get("id") == skill_id:
                return chat.id
        skill = skills.build(config, when).skills.get(skill_id)
        if skill is None:
            raise TutorError("That skill isn't on your map any more. Refresh to see what is.")
        meta = {"skill": {"id": skill.id, "name": skill.name}}
        opener = f"Teach me {skill.name}. I haven't studied it yet."
        return self.start(opener, meta=meta, prompted=True, title=skill.name).id

    def send(
        self,
        chat_id: str,
        text: str,
        voice: dict[str, Any] | None = None,
        prompted: bool = False,
        listening: bool = False,
    ) -> Chat:
        chat = self.chat(chat_id)
        if chat.read_only:
            raise TutorError(
                "This chat is from Claude Code and stays as it was. Continue it in a new one."
            )
        if chat.kind == "mock" and chat.meta.get("state") == "done":
            raise TutorError("This interview is over. Set up a new one to practise again.")
        return self._send(chat, text, voice, prompted, listening=listening)

    def start_mock(self, chat_id: str, style: str, listening: bool = False) -> Chat:
        """Start an interview that is ready, with the feedback style the learner chose: "real"
        keeps it to the end, as in the real thing; "coach" gives a line after each question.
        ``listening`` says the learner hears the interviewer, so it writes what it says too."""
        chat = self.chat(chat_id)
        if chat.kind != "mock" or chat.meta.get("state") != "ready":
            raise TutorError("This interview has already started.")
        chat.meta["style"] = style
        return self._send(chat, START_MOCK, None, prompted=True, listening=listening)

    def review_mock(self, chat_id: str) -> str:
        """The tutor chat that goes over a finished interview: the one started for it before, so
        coming back carries on, or else a new one that starts with the interview's results."""
        mock = self.chat(chat_id)
        if mock.kind != "mock" or mock.meta.get("state") != "done":
            raise TutorError("This interview isn't over yet, so there's nothing to go over.")
        for chat in self._store().list():
            if chat.kind == "chat" and chat.meta.get("interview") == mock.id:
                return chat.id
        name = mock_name(mock.meta.get("type", ""))
        topic = mock.meta.get("focus") or mock.title
        opener = f"Let's go over my {name.lower()} on {topic}."
        meta = {"interview": mock.id}
        return self.start(opener, meta=meta, prompted=True, title=f"Going over: {topic}").id

    def wrap_up(self, chat_id: str) -> Chat:
        """Ask the tutor to wrap the session up: skill notes, a journal entry, the next step."""
        chat = self.chat(chat_id)
        if chat.read_only or chat.kind not in ("chat", "paper"):
            raise TutorError("Only a study chat can be wrapped up.")
        return self._send(chat, wrapup.request(chat, self.today()), None, True, wraps=True)

    def skip_wrap(self, chat_id: str) -> None:
        """Take a session off Today's list of ones to wrap up, without wrapping it up."""
        chat = self.chat(chat_id)
        chat.meta["wrapped"] = len(chat.messages)
        self._store().save(chat)

    def look_back_cycle(self) -> str:
        """The cycle Today offers to look back at now."""
        config = self._config()
        due = lookback.due(config, self.today(), ChatStore(config.chats).list())
        if due is None:
            raise TutorError("No cycle is ending now, so there is nothing to look back at yet.")
        return str(due["name"])

    def create_mock(
        self, kind: str, focus: str, minutes: int, source: str = "", brief: str = ""
    ) -> Chat:
        """Set up a mock interview. A tutor that sets one up passes its chat as the source, and a
        brief for the interviewer on what the learner covered there and where they got stuck."""
        if kind not in MOCK_TYPES:
            raise TutorError("Choose a concept, coding, design or research interview.")
        focus = focus.strip()[:_FOCUS_LIMIT]  # the same limit as the Mocks page
        title = focus or "Any topic"  # the page shows the kind beside it
        meta = {"type": kind, "focus": focus, "minutes": minutes, "state": "ready", "from": source}
        if brief.strip():
            meta["brief"] = brief.strip()[:_BRIEF_LIMIT]
        chat = Chat.new(title, kind="mock", meta=meta)
        self._store().save(chat)
        return chat

    async def follow(self, chat_id: str) -> AsyncIterator[Chat]:
        """Yield the chat now, and again each time the running reply changes."""
        turn = self._turns.get(chat_id)
        if turn is None:
            yield self.chat(chat_id)
            return
        seen = -1
        while True:
            signal = turn.signal
            if turn.version == seen:
                await signal.wait()
                continue
            seen, finished = turn.version, turn.finished
            yield turn.chat
            if finished:
                return
            await asyncio.sleep(_FRAME_SECONDS)

    def answer(self, chat_id: str, change_id: str, allow: bool) -> None:
        turn = self._turns.get(chat_id)
        if turn is None or not turn.answer(change_id, allow):
            raise TutorError("That change is no longer waiting for an answer.")

    async def stop(self, chat_id: str) -> None:
        turn = self._turns.get(chat_id)
        if turn is None or turn.task is None:
            return
        turn.stopping = True
        turn.decline_all()
        connection = self._connections.get(chat_id)
        if connection is None or not connection.ready:
            turn.task.cancel()  # Still starting up, so there is nothing to interrupt.
        else:
            with suppress(Exception):
                await asyncio.wait_for(connection.interrupt(), timeout=3)
        _, pending = await asyncio.wait({turn.task}, timeout=3)
        if pending:
            turn.task.cancel()
            await asyncio.wait(pending)

    async def delete(self, chat_id: str) -> None:
        await self.stop(chat_id)
        await self._disconnect(chat_id)
        store = self._store()
        chat = store.load(chat_id)
        if chat and chat.read_only:
            # Kept as a marker, so the next sync doesn't copy the Claude Code chat again.
            chat.meta["deleted"] = True
            chat.messages = []
            store.save(chat)
        else:
            store.delete(chat_id)

    async def close(self) -> None:
        await asyncio.gather(*(self.stop(chat_id) for chat_id in list(self._turns)))
        await asyncio.gather(*(self._disconnect(chat_id) for chat_id in list(self._connections)))

    def _store(self) -> ChatStore:
        return ChatStore(self._config().chats)

    def _send(
        self,
        chat: Chat,
        text: str,
        voice: dict[str, Any] | None,
        prompted: bool = False,
        *,
        wraps: bool = False,
        listening: bool = False,
    ) -> Chat:
        """Send a message. ``wraps`` says it wraps the session up, as /wrap does too, and
        ``listening`` that the reply in an interview is read aloud."""
        if chat.id in self._turns:
            raise TutorError("Buddy is still answering. Wait, or press Stop first.")
        config = self._config()
        if chat.kind == "mock" and chat.meta.get("state") == "ready":
            chat.meta |= {"state": "running", "started": now()}
        said = [message["text"] for message in chat.messages if message["role"] == "learner"]
        if chat.kind == "chat" and len(said) == 1 and _greeting(said[0], chat.title):
            chat.title = title_for(text)  # name the chat after what it's about, not "hi"
        learner: dict[str, Any] = {"role": "learner", "text": text, "at": now()}
        if voice:
            learner["voice"] = voice
        if prompted:
            learner["prompted"] = True
        app = apps.chosen(config)
        prompt = self._prompt(config, chat, text, voice, app, listening)
        chat.meta["app"] = app
        reply: dict[str, Any] = {"role": "tutor", "state": "running", "parts": [], "error": ""}
        chat.messages += [learner, reply]
        if wraps or wrapup.wraps(text):
            chat.meta["wrapped"] = len(chat.messages)
        chat.touch()
        self._store().save(chat)
        turn = Turn(self, chat, reply, config, app)
        self._turns[chat.id] = turn
        turn.task = asyncio.create_task(self._run(turn, config, prompt))
        return chat

    def _prompt(
        self,
        config: Config,
        chat: Chat,
        text: str,
        voice: dict[str, Any] | None,
        app: str,
        listening: bool = False,
    ) -> str:
        """Build the message: what the tutor needs to know, then what the learner wrote."""
        blocks: list[str] = []
        connection = self._connections.get(chat.id)
        connected = connection is not None and connection.setup.app == app
        if not connected and not self._resumable(config, chat, app):
            chat.session = ""
            chat.snapshot = ""
            chat.meta.pop("profile", None)  # a new session has seen neither
            chat.meta["tools"] = tutor_tools.tool_names(chat)
            history = _history(chat.messages)
            source = chat.meta.get("continues")
            if not history and source:
                earlier = self._store().load(source)
                history = _history(earlier.messages) if earlier else ""
            if history:
                blocks.append(f"<earlier_conversation>\n{history}\n</earlier_conversation>")
        # Who the learner is, sent once per session and again whenever their notes change.
        profile = learner_profile(config)
        seen = hashlib.sha256(profile.encode()).hexdigest()[:16] if profile else ""
        if seen != chat.meta.get("profile", ""):
            chat.meta["profile"] = seen
            if profile:
                blocks.append(f"<learner_profile>\n{profile}\n</learner_profile>")
        looking_back = bool(chat.meta.get("lookBack"))
        when = skills.moment(self.today())
        built = skills.build(config, when)
        snapshot = study_snapshot(
            config,
            built,
            when,
            chat.id,
            looking_back=looking_back,
            reviewing=chat.kind == "review",
        )
        if snapshot != chat.snapshot:
            chat.snapshot = snapshot
            blocks.append(f"<study_snapshot>\n{snapshot}\n</study_snapshot>")
        if chat.kind == "paper" and not chat.messages:
            blocks.append(f"<paper>\n{_paper_context(config, chat)}\n</paper>")
        if chat.meta.get("checkIn") and not chat.messages:
            blocks.append(f"<check_in>\n{CHECK_IN_GUIDE}</check_in>")
        if chat.meta.get("lookBack") and not chat.messages:
            facts = "\n".join(lookback.describe(config, chat.meta["lookBack"], self.today()))
            blocks.append(f"<look_back>\n{LOOK_BACK_GUIDE}\n{facts}\n</look_back>")
        if chat.kind == "review":
            topic = review.brief(config, built, chat, when) if not chat.session else ""
            if topic:  # a new session doesn't know the open topic yet
                blocks.append(f"<review>\n{topic}\n</review>")
            blocks.append(f"<review_progress>{review.progress(chat)}</review_progress>")
        if chat.meta.get("item"):
            blocks.append(f"<item_pieces>{pieces.describe(chat)}</item_pieces>")
            if used := pieces.clock(chat):
                blocks.append(f"<sitting_clock>{used}</sitting_clock>")
        about = chat.meta.get("skill")
        if about and not chat.messages and about["id"] in built.skills:
            brief = review.learn_brief(built, about["id"], when)
            blocks.append(f"<learn>\n{LEARN_GUIDE}\n{brief}\n</learn>")
        if chat.meta.get("interview") and not chat.messages:
            results = _interview_results(self._store().load(chat.meta["interview"]))
            if results:
                blocks.append(f"<interview_results>\n{results}\n</interview_results>")
        if chat.kind == "mock":
            blocks.append(_clock(chat))
            if listening:
                blocks.append(LISTENING)
        if voice:
            blocks.append(_delivery(voice))
        if not blocks and text.startswith("/"):
            blocks.append("The learner wrote:")  # otherwise Claude Code runs it as a command
        return "\n\n".join([*blocks, text])

    def _resumable(self, config: Config, chat: Chat, app: str) -> bool:
        """Whether the chat's session can carry on in ``app``. The apps clear old sessions, and a
        session from one app can't go on in the other, so the app keeps its own copy of chats."""
        if not chat.session or chat.meta.get("app", "claude") != app:
            return False
        if app == "codex":
            # A thread keeps the tools it started with, so new ones need a new thread.
            same = chat.meta.get("tools") == tutor_tools.tool_names(chat)
            return same and codex_tutor.has_thread(chat.session)
        return get_session_info(chat.session, str(config.folder)) is not None

    async def _run(self, turn: Turn, config: Config, prompt: str) -> None:
        connection: _Connection | None = None
        try:
            connection, carried_on = await self._connect(turn, config)
            connection.turn = turn
            if not carried_on:
                # The session it had is gone after all, so the chat so far comes along.
                history = _history(turn.chat.messages[:-2])
                if history:
                    earlier = f"<earlier_conversation>\n{history}\n</earlier_conversation>"
                    prompt = f"{earlier}\n\n{prompt}"
            await connection.run(turn, prompt)
        except asyncio.CancelledError:
            turn.stopping = True
            await self._disconnect(turn.chat.id)
        except TutorError as exc:
            turn.error_kind = "app"
            turn.reply |= {"state": "failed", "error": str(exc)}
        except Exception as exc:
            # Whatever went wrong, the learner needs a reply that ends, not a spinner.
            await self._disconnect(turn.chat.id)
            if not turn.stopping and not turn.finished:
                turn.fail(str(exc))
        finally:
            if connection is not None:
                connection.turn = None
            await self._finish(turn)

    async def _connect(
        self, turn: Turn, config: Config
    ) -> tuple[_Connection | codex_tutor.CodexConnection, bool]:
        """Reuse the chat's open connection, or open one (resuming its session if it can).
        Also says whether the session it expected was there."""
        chat, app = turn.chat, turn.app
        model = config.tutor.codex_model if app == "codex" else config.tutor.model
        setup = _Setup(app, str(config.folder), model, system_prompt(config, chat), chat.kind)
        connection = self._connections.get(chat.id)
        if connection and connection.closer:
            connection.closer.cancel()
        if connection and connection.ready and connection.setup == setup:
            return connection, True
        await self._disconnect(chat.id)
        executable = shutil.which(app)
        if executable is None:
            raise TutorError(f"{apps.NAMES[app]} isn't installed. Today shows how to get it.")
        connection = codex_tutor.CodexConnection(setup) if app == "codex" else _Connection(setup)
        self._connections[chat.id] = connection
        connection.turn = turn
        carried_on = await connection.open(executable, config, chat, chat.session or None)
        return connection, carried_on

    async def _disconnect(self, chat_id: str) -> None:
        connection = self._connections.pop(chat_id, None)
        if connection:
            await connection.close()

    async def _finish(self, turn: Turn) -> None:
        for part in turn.parts:
            if "raw" in part:  # an interviewer's reply, written in full: keep it split
                turn.write(part, part.pop("raw"), whole=True)
                part.pop("raw")
        turn.reply["parts"] = [
            part
            for part in turn.parts
            if part["kind"] != "text" or part["text"].strip() or part.get("spoken")
        ]
        failed = turn.reply["state"] == "failed" and turn.error_kind != "app"
        if failed and await asyncio.to_thread(_signed_out, turn.app):
            turn.reply["error"] = _signed_out_text(turn.app)
        if turn.stopping:
            _stop(turn.reply)
        elif turn.reply["state"] == "running":
            turn.reply["state"] = "done"
        turn.chat.touch()
        self._turns.pop(turn.chat.id, None)
        connection = self._connections.get(turn.chat.id)
        if connection:
            loop = asyncio.get_running_loop()
            connection.closer = loop.call_later(
                _IDLE_SECONDS, lambda: loop.create_task(self._disconnect(turn.chat.id))
            )
        try:
            self._store().save(turn.chat)
        finally:
            turn.changed()


def _stop(reply: dict[str, Any]) -> None:
    reply["state"] = "stopped"
    for part in reply["parts"]:
        if part.get("state") == "waiting":
            part["state"] = "declined"


def _signed_out(app: str) -> bool:
    tool = next(tool for tool in accounts.TOOLS if tool.id == app)
    return accounts.check(tool).state == "signed_out"


def _signed_out_text(app: str) -> str:
    tool = next(tool for tool in accounts.TOOLS if tool.id == app)
    return (
        f"{tool.name} is signed out. Run `{tool.sign_in}` in your terminal, then send this again."
    )


def _explain(app: str, kind: str, detail: str) -> str:
    detail = detail.strip()
    if kind == "authentication_failed":
        return _signed_out_text(app)
    if kind == "rate_limit":
        plan = "Claude" if app == "claude" else "ChatGPT"
        return detail or f"You've reached your {plan} plan's limit for now. Try again later."
    return detail or f"{apps.NAMES[app]} stopped without an answer. Send your message again."


def _history(messages: list[dict[str, Any]]) -> str:
    lines = []
    for message in messages:
        if message["role"] == "learner":
            lines.append(f"Learner: {message['text']}")
        else:
            text = "\n".join(part["text"] for part in message["parts"] if part["kind"] == "text")
            lines.append(f"Buddy: {text}")
    return "\n\n".join(lines)[-_HISTORY_LIMIT:]


def _greeting(first: str, title: str) -> bool:
    """Whether a chat is still named after a first message too short to say what it's about."""
    return title == title_for(first) and len(first.split()) <= 3


def _clock(chat: Chat) -> str:
    started = datetime.fromisoformat(chat.meta.get("started") or now())
    used = int((datetime.now().astimezone() - started).total_seconds() // 60)
    minutes = chat.meta.get("minutes", 30)
    return f"<interview_clock>{used} of {minutes} minutes used</interview_clock>"


def _delivery(voice: dict[str, Any]) -> str:
    seconds = round(voice.get("seconds", 0))
    length = f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"
    return (
        f"(Spoken answer: {length}, {voice.get('wpm', 0)} words a minute, "
        f"{voice.get('fillers', 0)} filler words.)"
    )


def _interview_results(mock: Chat | None) -> str:
    """A finished interview for the tutor: the scorecard, how each topic went, and what was said,
    so it can go over the gaps with the learner."""
    if mock is None:
        return ""  # deleted since
    meta = mock.meta
    name = mock_name(meta.get("type", ""))
    lines = [
        f"{name} on {meta.get('focus') or mock.title}, {str(meta.get('finished', ''))[:10]}, "
        f"scored {meta.get('score', '?')}/10.",
        f"Summary: {meta.get('summary', '')}",
    ]
    lines += [f"- {note['topic']}: {note['verdict']}. {note['note']}" for note in _notes(meta)]
    lines += [f"Strength: {text}" for text in meta.get("strengths") or []]
    lines += [f"Fix: {text}" for text in meta.get("fixes") or []]
    if meta.get("better_answer"):
        lines.append(f"A strong answer at the weakest moment: {meta['better_answer']}")
    said = []
    for message in mock.messages:
        if message["role"] == "learner":
            if not message.get("prompted"):
                said.append(f"Candidate: {message['text']}")
        else:
            text = "\n".join(p["text"] for p in message["parts"] if p["kind"] == "text").strip()
            if text:
                said.append(f"Interviewer: {text}")
    transcript = "\n\n".join(said)[-_TRANSCRIPT_LIMIT:]
    return "\n".join(lines) + f"\n\nTranscript:\n{transcript}"


def _notes(meta: dict[str, Any]) -> list[dict[str, str]]:
    return [note for note in meta.get("notes") or [] if isinstance(note, dict)]


def _paper_context(config: Config, chat: Chat) -> str:
    slug = chat.meta.get("paper", "")
    text_file = config.papers.folder / slug / "paper.md"
    return (
        f"Slug: {slug}\nTitle: {chat.meta.get('title', '')}\n"
        f"Text with page markers: {text_file}\nPDF: {text_file.with_name('paper.pdf')}"
    )
