"""The tutor, driven by a fake Claude Code so the tests run offline."""

import asyncio
import json
import stat
import time
from datetime import date, datetime, timedelta
from typing import Any, ClassVar

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
)
from fastapi.testclient import TestClient

from deskmate import days, papers, profiles, skills, tutor_routes, tutor_tools, wrapup
from deskmate import tutor as tutor_module
from deskmate.chats import Chat, ChatStore
from deskmate.config import ConfigError, load_config
from deskmate.server import create_app
from deskmate.tutor import ChatNotFound, Tutor, TutorError
from deskmate.tutor_prompt import (
    CHECK_IN_GUIDE,
    LEARN_GUIDE,
    LOOK_BACK_GUIDE,
    study_snapshot,
    system_prompt,
)
from deskmate.views import plan_groups

TODAY = date(2026, 12, 10)


def stream(text: str) -> list[Any]:
    return [
        StreamEvent("u", "s", {"type": "content_block_start", "content_block": {"type": "text"}}),
        *[
            StreamEvent("u", "s", {"type": "content_block_delta", "delta": {"text": word}})
            for word in text.split(" ")
        ],
        AssistantMessage([TextBlock(text.replace(" ", ""))], "model"),
    ]


def result(session: str = "session-1", error: str = "") -> ResultMessage:
    return ResultMessage("success", 1, 1, bool(error), 1, session, result=error or "ok")


class FakeClaude:
    """One chat's Claude Code connection. Each reply plays the next script: messages,
    ("ask", tool, input) for a permission request, ("tool", name, input) for a study tool,
    or ("wait",) to wait for Stop."""

    scripts: ClassVar[list[list[Any]]] = []
    prompts: ClassVar[list[str]] = []
    options: ClassVar[list[Any]] = []
    closed: ClassVar[int] = 0
    results: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, options: Any) -> None:
        self.opts = options
        FakeClaude.options.append(options)
        self.script: list[Any] = []
        self.stopped = asyncio.Event()

    async def connect(self) -> None:
        return None

    async def disconnect(self) -> None:
        FakeClaude.closed += 1

    async def query(self, prompt: str) -> None:
        FakeClaude.prompts.append(prompt)
        self.script = FakeClaude.scripts.pop(0)
        self.stopped = asyncio.Event()

    async def interrupt(self) -> None:
        self.stopped.set()

    async def receive_response(self):
        yield SystemMessage("init", {"session_id": "session-1"})
        for step in self.script:
            if isinstance(step, tuple) and step[0] == "ask":
                decision = await self.opts.can_use_tool(step[1], step[2], None)
                yield SystemMessage(
                    "decision", {"allowed": isinstance(decision, PermissionResultAllow)}
                )
            elif isinstance(step, tuple) and step[0] == "tool":
                tools = self.opts.mcp_servers[tutor_tools.SERVER]["tools"]
                FakeClaude.results.append(await tools[step[1]].handler(step[2]))
            elif isinstance(step, tuple) and step[0] == "wait":
                await self.stopped.wait()
                yield result()
                return
            else:
                yield step


def fake_server(name: str, tools: list[Any]) -> dict[str, Any]:
    return {"type": "sdk", "name": name, "tools": {spec.name: spec for spec in tools}}


@pytest.fixture
def home(tmp_path, monkeypatch):
    study = tmp_path / "study"
    (study / ".deskmate").mkdir(parents=True)
    (study / "notes.md").write_text("old\n")
    (tmp_path / "plan.md").write_text("## Plan\n\n- [ ] P1-K1 Attention: heads\n")
    (study / ".deskmate" / "config.toml").write_text(
        '[tutor]\n\n[[lanes]]\nid = "p"\nname = "Plan"\nfile = "../plan.md"\nread_only = true\n'
    )
    FakeClaude.scripts, FakeClaude.prompts, FakeClaude.options = [], [], []
    FakeClaude.closed, FakeClaude.results = 0, []
    monkeypatch.setattr(tutor_module, "ClaudeSDKClient", FakeClaude)
    monkeypatch.setattr(tutor_module.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(tutor_module, "get_session_info", lambda *a, **k: object())
    monkeypatch.setattr(tutor_module, "_signed_out", lambda app: False)
    monkeypatch.setattr(tutor_module.claude_history, "sync", lambda *a: None)
    monkeypatch.setattr(tutor_tools, "create_sdk_mcp_server", fake_server)
    return study


def make_tutor(home) -> Tutor:
    return Tutor(lambda: load_config(home), lambda: TODAY)


def snapshot_of(home) -> str:
    config, when = load_config(home), skills.moment(TODAY)
    return study_snapshot(config, skills.build(config, when), when)


def saved(home, chat_id: str) -> dict[str, Any]:
    return json.loads((home / ".deskmate" / "chats" / f"{chat_id}.json").read_text())


async def finish(tutor: Tutor, chat_id: str, on_change=None):
    chat = None
    async for chat in tutor.follow(chat_id):
        if on_change is not None:
            for part in chat.messages[-1]["parts"]:
                if part["kind"] == "change" and part["state"] == "waiting":
                    tutor.answer(chat_id, part["id"], on_change)
    return chat


async def test_streams_a_reply_and_saves_the_chat(home):
    FakeClaude.scripts = [[*stream("Hello there"), result()]]
    tutor = make_tutor(home)
    chat = tutor.start("Where am I?")
    chat = await finish(tutor, chat.id)
    reply = chat.messages[-1]
    assert reply["state"] == "done"
    assert reply["parts"] == [{"kind": "text", "text": "Hellothere"}]
    assert chat.session == "session-1"
    assert "<study_snapshot>" in FakeClaude.prompts[0]
    assert "Next: P1-K1 Attention (heads). File:" in FakeClaude.prompts[0]
    path = home / ".deskmate" / "chats" / f"{chat.id}.json"
    assert json.loads(path.read_text())["messages"][0]["text"] == "Where am I?"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


async def test_keeps_the_connection_and_sends_the_snapshot_only_when_it_changes(home):
    FakeClaude.scripts = [[result()], [result()], [result()]]
    tutor = make_tutor(home)
    chat = tutor.start("one")
    await finish(tutor, chat.id)
    tutor.send(chat.id, "/wrap")
    await finish(tutor, chat.id)
    assert len(FakeClaude.options) == 1
    assert FakeClaude.prompts[1] == "The learner wrote:\n\n/wrap"
    (home.parent / "plan.md").write_text("## Plan\n\n- [x] P1-K1 Attention: heads\n")
    tutor.send(chat.id, "three")
    await finish(tutor, chat.id)
    assert "<study_snapshot>" in FakeClaude.prompts[2]
    assert len(FakeClaude.options) == 1
    await tutor.close()
    assert FakeClaude.closed == 1


async def test_resumes_the_session_after_a_restart(home):
    FakeClaude.scripts = [[result()], [result()]]
    first = make_tutor(home)
    chat = first.start("one")
    await finish(first, chat.id)
    await first.close()
    again = make_tutor(home)
    again.send(chat.id, "two")
    await finish(again, chat.id)
    assert FakeClaude.options[1].resume == "session-1"
    assert FakeClaude.prompts[1] == "two"


async def test_reconnects_when_the_settings_change(home):
    FakeClaude.scripts = [[result()], [result()]]
    tutor = make_tutor(home)
    chat = tutor.start("one")
    await finish(tutor, chat.id)
    config = home / ".deskmate" / "config.toml"
    config.write_text(config.read_text().replace("[tutor]\n", '[tutor]\nmodel = "opus"\n'))
    tutor.send(chat.id, "two")
    await finish(tutor, chat.id)
    assert (len(FakeClaude.options), FakeClaude.closed) == (2, 1)
    assert (FakeClaude.options[1].model, FakeClaude.options[1].resume) == ("opus", "session-1")


async def test_carries_on_when_claude_code_lost_the_session(home, monkeypatch):
    FakeClaude.scripts = [[*stream("Answer one"), result()], [result()]]
    first = make_tutor(home)
    chat = first.start("Question one")
    await finish(first, chat.id)
    await first.close()
    monkeypatch.setattr(tutor_module, "get_session_info", lambda *a, **k: None)
    again = make_tutor(home)
    again.send(chat.id, "Question two")
    await finish(again, chat.id)
    assert FakeClaude.options[1].resume is None
    assert "Learner: Question one\n\nBuddy: Answerone" in FakeClaude.prompts[1]


@pytest.mark.parametrize("allow", [True, False])
async def test_waits_for_the_learner_before_changing_a_file(home, allow):
    edit = {"file_path": "notes.md", "old_string": "old", "new_string": "new"}
    FakeClaude.scripts = [
        [AssistantMessage([ToolUseBlock("t", "Edit", edit)], "m"), ("ask", "Edit", edit), result()]
    ]
    tutor = make_tutor(home)
    chat = tutor.start("Fix my notes")
    chat = await finish(tutor, chat.id, on_change=allow)
    change = chat.messages[-1]["parts"][0]
    assert change["file"] == "notes.md"
    assert change["state"] == ("allowed" if allow else "declined")
    assert {"kind": "added", "text": "new"} in change["diff"]


async def test_never_asks_about_files_outside_the_shared_folders(home):
    FakeClaude.scripts = [[("ask", "Write", {"file_path": "/etc/hosts", "content": "x"}), result()]]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("Break things").id)
    assert all(part["kind"] != "change" for part in chat.messages[-1]["parts"])


async def test_the_gate_runs_before_every_tool(home):
    FakeClaude.scripts = [[("wait",)]]
    tutor = make_tutor(home)
    chat = tutor.start("hi")
    await asyncio.sleep(0.05)
    gate = FakeClaude.options[0].hooks["PreToolUse"][0].hooks[0]
    blocked = await gate({"tool_name": "Bash", "tool_input": {"command": "rm -rf ~"}}, None, None)
    assert blocked["hookSpecificOutput"]["permissionDecision"] == "deny"
    edit = {"tool_name": "Edit", "tool_input": {"file_path": "notes.md"}}
    assert (await gate(edit, None, None))["hookSpecificOutput"]["permissionDecision"] == "ask"
    tool = {"tool_name": "mcp__study__note_skill", "tool_input": {}}
    assert (await gate(tool, None, None))["hookSpecificOutput"]["permissionDecision"] == "allow"
    locked = {"tool_name": "Write", "tool_input": {"file_path": ".deskmate/config.toml"}}
    assert (await gate(locked, None, None))["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert FakeClaude.options[0].setting_sources == ["project"]
    assert FakeClaude.options[0].cwd == home
    assert "own instructions" not in FakeClaude.options[0].system_prompt
    await tutor.stop(chat.id)
    after = await gate(edit, None, None)
    assert after["hookSpecificOutput"]["permissionDecision"] == "deny"


async def test_the_learners_instructions_are_added(home):
    config = home / ".deskmate" / "config.toml"
    config.write_text(
        config.read_text().replace("[tutor]\n", '[tutor]\ninstructions = "No em dashes."\n')
    )
    FakeClaude.scripts = [[result()]]
    tutor = make_tutor(home)
    await finish(tutor, tutor.start("hi").id)
    assert FakeClaude.options[0].system_prompt.endswith("No em dashes.\n")


async def test_stop_ends_the_reply_and_declines_waiting_changes(home):
    write = {"file_path": "new.md", "content": "x"}
    FakeClaude.scripts = [[*stream("Thinking about it"), ("ask", "Write", write), ("wait",)]]
    tutor = make_tutor(home)
    chat = tutor.start("Long one")
    async for current in tutor.follow(chat.id):
        parts = current.messages[-1]["parts"]
        if parts and parts[-1]["kind"] == "change" and parts[-1]["state"] == "waiting":
            await tutor.stop(chat.id)
    reply = current.messages[-1]
    assert reply["state"] == "stopped"
    assert reply["parts"][-1]["state"] == "declined"
    assert not (home / "new.md").exists()


async def test_one_reply_at_a_time(home):
    FakeClaude.scripts = [[("wait",)]]
    tutor = make_tutor(home)
    chat = tutor.start("First")
    with pytest.raises(TutorError):
        tutor.send(chat.id, "Second")
    await tutor.stop(chat.id)


async def test_explains_failures(home, monkeypatch):
    FakeClaude.scripts = [[result(error="Credit balance is too low")]]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("hi").id)
    assert chat.messages[-1]["state"] == "failed"
    assert chat.messages[-1]["error"] == "Credit balance is too low"

    monkeypatch.setattr(tutor_module, "_signed_out", lambda app: True)
    FakeClaude.scripts = [[result(error="401")]]
    chat = await finish(tutor, tutor.send(chat.id, "again").id)
    assert "claude auth login" in chat.messages[-1]["error"]

    FakeClaude.scripts = [
        [
            AssistantMessage([TextBlock("Not logged in")], "m", error="authentication_failed"),
            result(error="x"),
        ]
    ]
    monkeypatch.setattr(tutor_module, "_signed_out", lambda app: False)
    chat = await finish(tutor, tutor.send(chat.id, "last").id)
    assert "claude auth login" in chat.messages[-1]["error"]
    assert chat.messages[-1]["parts"] == []


async def test_explains_a_missing_claude_code(home, monkeypatch):
    monkeypatch.setattr(tutor_module.shutil, "which", lambda name: None)
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("hi").id)
    assert "isn't installed" in chat.messages[-1]["error"]
    assert FakeClaude.options == []


def test_a_reply_cut_off_by_a_restart_shows_as_stopped(home):
    chats = home / ".deskmate" / "chats"
    chats.mkdir()
    chat_id = "0" * 32
    running = {"role": "tutor", "state": "running", "parts": [], "error": ""}
    record = {"id": chat_id, "title": "t", "updated": "2026-12-10T10:00:00+05:30"}
    (chats / f"{chat_id}.json").write_text(json.dumps(record | {"messages": [running]}))
    assert make_tutor(home).chat(chat_id).messages[-1]["state"] == "stopped"


def test_chat_api(home):
    FakeClaude.scripts = [[*stream("Hi"), result()]]
    client = TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )
    with client:
        assert client.post("/api/chats", json={"text": "  "}).status_code == 422
        chat = client.post("/api/chats", json={"text": "Hello tutor"}).json()
        with client.stream("GET", f"/api/chats/{chat['id']}/live") as live:
            frames = [
                json.loads(line[6:]) for line in live.iter_lines() if line.startswith("data: ")
            ]
        assert frames[-1]["messages"][-1]["state"] == "done"
        assert client.get("/api/chats").json()[0]["title"] == "Hello tutor"
        missing = client.post(f"/api/chats/{chat['id']}/changes/nope", json={"allow": True})
        assert missing.status_code == 409
        assert client.get("/api/chats/../config").status_code == 404
        assert client.get("/api/chats/" + "0" * 32).status_code == 404
        assert client.delete(f"/api/chats/{chat['id']}").json() == {"ok": True}
        assert client.get(f"/api/chats/{chat['id']}").status_code == 404


BRIEF = "Covered the KV cache. Forgot that both K and V are stored. Unsure how GQA shrinks it."


async def test_the_tutor_can_set_up_a_mock_interview(home):
    mock = {"type": "concept", "focus": "attention", "minutes": 30, "brief": BRIEF}
    FakeClaude.scripts = [[("tool", "create_mock", mock), result()]]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("Interview me on attention later").id)
    part = chat.messages[-1]["parts"][0]
    assert (part["kind"], part["state"], part["minutes"]) == ("mock", "ready", 30)
    created = tutor.chat(part["id"])
    assert created.kind == "mock"
    assert created.meta["from"] == chat.id
    assert created.meta["brief"] == BRIEF
    assert created.messages == []
    assert "start it now from its card" in FakeClaude.results[0]["content"][0]["text"]


async def test_the_interviewer_gets_the_tutors_brief_but_the_candidate_does_not(home):
    FakeClaude.scripts = [[*stream("First question"), result()]]
    tutor = make_tutor(home)
    briefed = tutor.create_mock("concept", "KV cache", 15, source="abc", brief=f"  {BRIEF}  ")
    plain = tutor.create_mock("concept", "KV cache", 15)
    assert "brief" not in plain.meta
    await finish(tutor, tutor.send(briefed.id, "I'm ready. Let's start.").id)
    system = FakeClaude.options[0].system_prompt
    assert f"<tutor_brief>\n{BRIEF}\n</tutor_brief>" in system
    assert "never mention\nthe session or the brief" in system
    assert BRIEF not in FakeClaude.prompts[0]  # the brief is not part of the conversation
    assert "<tutor_brief>" not in tutor_module.system_prompt(load_config(home), plain)


async def test_a_long_brief_or_focus_is_cut_short(home):
    mock = make_tutor(home).create_mock("concept", "y" * 500, 15, brief="x" * 10_000)
    assert len(mock.meta["brief"]) == tutor_module._BRIEF_LIMIT
    assert mock.meta["focus"] == "y" * 200


def _scored(home, title: str, score: int, finished: str, source: str = "") -> Chat:
    mock = make_tutor(home).create_mock("coding", title, 30, source=source)
    fixes = ["State the complexity first.", "Test the empty input"]
    mock.meta |= {"state": "done", "finished": finished, "score": score, "fixes": fixes}
    ChatStore(home / ".deskmate" / "chats").save(mock)
    return mock


async def test_the_snapshot_lists_recent_mock_scores_and_their_fixes(home):
    FakeClaude.scripts = [[result()], [result()]]
    tutor = make_tutor(home)
    chat = tutor.start("hello")
    await finish(tutor, chat.id)
    assert "Recent mock interviews" not in FakeClaude.prompts[0]
    for day in range(1, 5):
        source = chat.id if day == 4 else ""
        _scored(home, f"Arrays {day}", day + 4, f"2026-12-0{day}T10:00:00+05:30", source)
    tutor.create_mock("concept", "Not done yet", 15)
    await finish(tutor, tutor.send(chat.id, "how did it go?").id)
    prompt = FakeClaude.prompts[1]
    assert "Recent mock interviews, newest first:" in prompt
    newest = (
        '- 2026-12-04, Coding interview on "Arrays 4", set up in this chat: 8/10. '
        "To fix: State the complexity first; Test the empty input."
    )
    assert newest in prompt
    assert '"Arrays 2"' in prompt
    assert '"Arrays 1"' not in prompt  # only the last three
    assert "Not done yet" not in prompt
    assert prompt.count("set up in this chat") == 1


def test_a_mock_card_shows_where_its_interview_is_now(home):
    FakeClaude.scripts = [
        [
            (
                "tool",
                "create_mock",
                {"type": "concept", "focus": "KV", "minutes": 15, "brief": BRIEF},
            )
        ],
        [*stream("First question"), result()],
    ]
    FakeClaude.scripts[0].append(result())
    client = TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )
    with client:
        chat = client.post("/api/chats", json={"text": "Mock me on this"}).json()
        with client.stream("GET", f"/api/chats/{chat['id']}/live") as live:
            list(live.iter_lines())

        def card():
            view = client.get(f"/api/chats/{chat['id']}").json()
            return view["messages"][-1]["parts"][0]

        assert (card()["state"], card()["title"]) == ("ready", "KV")
        mock_id = card()["id"]
        mock = client.get(f"/api/chats/{mock_id}").json()
        assert mock["source"] == {"id": chat["id"], "title": "Mock me on this", "briefed": True}
        assert "brief" not in mock["meta"]  # what the interviewer will probe stays hidden
        client.post(f"/api/mocks/{mock_id}/start")
        with client.stream("GET", f"/api/chats/{mock_id}/live") as live:
            list(live.iter_lines())
        assert card()["state"] == "running"
        opener = saved(home, mock_id)["messages"][0]
        assert (opener["text"], opener["prompted"]) == ("I'm ready. Let's start.", True)
        store = ChatStore(home / ".deskmate" / "chats")
        done = store.load(mock_id)
        done.meta |= {"state": "done", "score": 7}
        store.save(done)
        assert (card()["state"], card()["score"]) == ("done", 7)
        saved_card = saved(home, chat["id"])["messages"][-1]["parts"][0]
        assert saved_card["state"] == "ready"  # the chat file keeps the card as it was made
        assert client.delete(f"/api/chats/{mock_id}").status_code == 200
        assert card()["state"] == "deleted"
        plain = client.post("/api/mocks", json={"type": "coding", "minutes": 15}).json()
        assert plain["source"] is None
        orphan = make_tutor(home).create_mock("coding", "", 15, source=chat["id"], brief=BRIEF)
        assert client.get(f"/api/chats/{orphan.id}").json()["source"]["id"] == chat["id"]
        assert client.delete(f"/api/chats/{chat['id']}").status_code == 200
        assert client.get(f"/api/chats/{orphan.id}").json()["source"] is None


async def test_a_mock_interview_runs_on_a_clock_and_ends_with_a_scorecard(home):
    score = {"score": 6, "summary": "Solid.", "strengths": ["Clear"], "fixes": ["Pace"]}
    FakeClaude.scripts = [
        [*stream("First question"), result()],
        [("tool", "finish_mock", score), result()],
    ]
    tutor = make_tutor(home)
    mock = tutor.create_mock("concept", "attention", 30)
    assert mock.meta["state"] == "ready"
    await finish(tutor, tutor.send(mock.id, "I'm ready. Let's start.").id)
    running = tutor.chat(mock.id)
    assert running.meta["state"] == "running"
    assert running.meta["started"]
    assert "<interview_clock>0 of 30 minutes used</interview_clock>" in FakeClaude.prompts[0]
    options = FakeClaude.options[0]
    tools = set(options.mcp_servers["study"]["tools"])
    assert tools == {"plan_interview", "note_topic", "finish_mock"}
    assert "interview" in options.system_prompt.lower()
    voice = {"seconds": 75.0, "wpm": 140, "fillers": 3}
    done = await finish(tutor, tutor.send(mock.id, "My answer", voice).id)
    assert done.messages[-2]["voice"] == voice
    spoken = "(Spoken answer: 1 min 15 s, 140 words a minute, 3 filler words.)"
    assert spoken in FakeClaude.prompts[1]
    assert (done.meta["state"], done.meta["score"]) == ("done", 6)
    assert done.messages[-1]["parts"][-1]["kind"] == "scorecard"
    with pytest.raises(TutorError):
        tutor.send(mock.id, "one more")
    with pytest.raises(TutorError):
        tutor.create_mock("trivia", "", 30)


def chunks(*pieces: str) -> list[Any]:
    """A reply streamed in exactly these pieces."""
    start = {"type": "content_block_start", "content_block": {"type": "text"}}
    return [
        StreamEvent("u", "s", start),
        *[
            StreamEvent("u", "s", {"type": "content_block_delta", "delta": {"text": piece}})
            for piece in pieces
        ],
        AssistantMessage([TextBlock("".join(pieces))], "model"),
    ]


async def test_a_listening_candidate_hears_the_interviewers_transcript(home):
    pieces = (
        "<sa",
        "y>Okay. Why divide q dot k by the square root of d",
        " k?</s",
        "ay>\n\nOkay. Why divide ",
        "$q \\cdot k$ by $\\sqrt{d_k}$?",
    )
    FakeClaude.scripts = [[*chunks(*pieces), result()], [*stream("Next"), result()]]
    tutor = make_tutor(home)
    mock = tutor.create_mock("concept", "attention", 30)
    chat = await finish(tutor, tutor.start_mock(mock.id, "real", listening=True).id)
    assert tutor_module.LISTENING in FakeClaude.prompts[0]
    expected = {
        "kind": "text",
        "text": "Okay. Why divide $q \\cdot k$ by $\\sqrt{d_k}$?",
        "spoken": "Okay. Why divide q dot k by the square root of d k?",
        "spokenDone": True,
    }
    assert chat.messages[-1]["parts"] == [expected]
    assert saved(home, mock.id)["messages"][-1]["parts"] == [expected]
    # a turn the candidate doesn't listen to asks for no transcript
    await finish(tutor, tutor.send(mock.id, "My answer").id)
    assert tutor_module.LISTENING not in FakeClaude.prompts[1]


def test_while_a_reply_streams_no_tag_shows_and_the_transcript_comes_whole_first(home):
    tutor = make_tutor(home)
    mock = tutor.create_mock("concept", "attention", 30)
    reply: dict[str, Any] = {"role": "tutor", "state": "running", "parts": [], "error": ""}
    turn = tutor_module.Turn(tutor, mock, reply, load_config(home), "claude")
    part = {"kind": "text", "text": ""}
    turn.show(part)
    seen = []
    for piece in ("<s", "ay>Why q dot k", "?</sa", "y>\n\nWhy ", "$q \\cdot k$?"):
        turn.write(part, piece)
        seen.append(dict(part))
    assert [(s["text"], s.get("spoken"), s.get("spokenDone")) for s in seen] == [
        ("", None, None),
        ("", "Why q dot k", False),
        ("", "Why q dot k?", False),
        ("Why ", "Why q dot k?", True),
        ("Why $q \\cdot k$?", "Why q dot k?", True),
    ]


async def test_say_tags_mean_nothing_outside_an_interview(home):
    FakeClaude.scripts = [[*chunks("Write ", "<say>hi</say>", " in HTML?"), result()]]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("What does say do?").id)
    assert chat.messages[-1]["parts"] == [{"kind": "text", "text": "Write <say>hi</say> in HTML?"}]


TOPICS = ["Scaled attention", "Multi-head attention", "The KV cache"]


async def test_the_interviewer_plans_the_topics_and_notes_how_each_went(home):
    strong = {"topic": TOPICS[0], "verdict": "strong", "note": "You derived the variance."}
    FakeClaude.scripts = [
        [("tool", "plan_interview", {"topics": TOPICS}), *stream("Why scale it?"), result()],
        [("tool", "note_topic", strong), *stream("Next: heads."), result()],
        [
            ("tool", "note_topic", strong | {"verdict": "shaky", "note": "It needed a hint."}),
            ("tool", "note_topic", strong | {"verdict": "great"}),
            ("tool", "plan_interview", {"topics": ["Positional encodings", TOPICS[0]]}),
            result(),
        ],
    ]
    tutor = make_tutor(home)
    mock = tutor.create_mock("concept", "attention", 30)
    await finish(tutor, tutor.start_mock(mock.id, "real").id)
    assert tutor.chat(mock.id).meta["plan"] == TOPICS
    await finish(tutor, tutor.send(mock.id, "Because the variance grows.").id)
    assert tutor.chat(mock.id).meta["notes"] == [strong]
    await finish(tutor, tutor.send(mock.id, "I don't know this one.").id)
    meta = tutor.chat(mock.id).meta
    assert meta["notes"] == [strong | {"verdict": "shaky", "note": "It needed a hint."}]
    assert FakeClaude.results[-2]["is_error"]  # "great" is no verdict
    assert meta["plan"] == [TOPICS[0], "Positional encodings"]  # what's noted keeps its place
    assert tutor_routes._interview(meta) == {"progress": {"topics": 2, "done": 1}}


async def test_the_interviewer_is_told_how_much_to_cover_and_how_to_give_feedback(home):
    FakeClaude.scripts = [[result()], [result()]]
    tutor = make_tutor(home)
    real = tutor.create_mock("concept", "attention", 45)
    coach = tutor.create_mock("coding", "graphs", 15)
    await finish(tutor, tutor.start_mock(real.id, "real").id)
    await finish(tutor, tutor.start_mock(coach.id, "coach").id)
    first, second = (options.system_prompt for options in FakeClaude.options)
    assert "what you will cover, in order: four or five topics." in first
    assert "Feedback, like the real thing" in first
    assert "Feedback, as a coach" not in first
    assert "what you will cover, in order: one problem." in second
    assert "Feedback, as a coach" in second
    assert tutor.chat(coach.id).meta["style"] == "coach"
    with pytest.raises(TutorError):
        tutor.start_mock(coach.id, "coach")  # it has already started


def _finished(home, notes: list[dict[str, str]]) -> Chat:
    mock = make_tutor(home).create_mock("concept", "attention", 30)
    mock.meta |= {
        "state": "done",
        "finished": "2026-12-09T10:00:00+05:30",
        "score": 6,
        "summary": "Borderline.",
        "fixes": ["Size the KV cache."],
        "plan": [note["topic"] for note in notes],
        "notes": notes,
    }
    mock.messages = [
        {"role": "learner", "text": "I'm ready. Let's start.", "prompted": True},
        {"role": "tutor", "state": "done", "error": "", "parts": [{"kind": "text", "text": "Q1?"}]},
        {"role": "learner", "text": "My answer."},
    ]
    ChatStore(home / ".deskmate" / "chats").save(mock)
    return mock


NOTES = [
    {"topic": TOPICS[0], "verdict": "strong", "note": "You derived it."},
    {"topic": TOPICS[1], "verdict": "shaky", "note": "You needed a hint."},
    {"topic": TOPICS[2], "verdict": "gap", "note": "You couldn't size it."},
]


async def test_a_finished_interview_is_gone_over_with_the_tutor(home):
    FakeClaude.scripts = [[result()]]
    tutor = make_tutor(home)
    with pytest.raises(TutorError):
        tutor.review_mock(tutor.create_mock("concept", "", 15).id)  # not over yet
    mock = _finished(home, NOTES)
    chat_id = tutor.review_mock(mock.id)
    chat = await finish(tutor, chat_id)
    assert chat.title == "Going over: attention"
    assert chat.messages[0]["text"] == "Let's go over my concept interview on attention."
    assert chat.messages[0]["prompted"]
    prompt = FakeClaude.prompts[0]
    assert "<interview_results>\nConcept interview on attention, 2026-12-09, scored 6/10." in prompt
    assert f"- {TOPICS[2]}: gap. You couldn't size it." in prompt
    assert "Fix: Size the KV cache." in prompt
    assert "Interviewer: Q1?\n\nCandidate: My answer." in prompt
    assert "I'm ready" not in prompt.split("Transcript:")[1]  # the app's own words stay out
    assert tutor.review_mock(mock.id) == chat_id  # coming back carries on


async def test_the_snapshot_names_the_gaps_and_shaky_topics_of_recent_interviews(home):
    FakeClaude.scripts = [[result()]]
    tutor = make_tutor(home)
    _finished(home, NOTES)
    await finish(tutor, tutor.start("plan my day").id)
    line = (
        '- 2026-12-09, Concept interview on "attention": 6/10. To fix: Size the KV cache. '
        f"Gaps: {TOPICS[2]}. Shaky: {TOPICS[1]}."
    )
    assert line in FakeClaude.prompts[0]


def test_the_page_sees_progress_while_running_and_results_once_done(home):
    client = TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )
    with client:
        mock = _finished(home, NOTES)
        view = client.get(f"/api/chats/{mock.id}").json()
        assert view["results"] == NOTES
        assert view["progress"] == {"topics": 3, "done": 3}
        assert "plan" not in view["meta"] and "notes" not in view["meta"]
        store = ChatStore(home / ".deskmate" / "chats")
        running = store.load(mock.id)
        running.meta["state"] = "running"
        store.save(running)
        view = client.get(f"/api/chats/{mock.id}").json()
        assert "results" not in view  # the topics stay hidden until it's over
        ready = client.post("/api/mocks", json={"type": "concept", "minutes": 15}).json()
        assert "progress" not in ready
        bad = client.post(f"/api/mocks/{ready['id']}/start", json={"style": "gentle"})
        assert bad.status_code == 422
        assert client.post(f"/api/mocks/{ready['id']}/review").status_code == 409
        assert client.post(f"/api/mocks/{mock.id}/review").status_code == 409  # running again


def test_the_page_says_which_interview_turns_are_heard(home):
    FakeClaude.scripts = [[*stream("Q1"), result()], [*stream("Q2"), result()], [result()]]
    client = TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )

    def settled(chat_id: str) -> None:
        for _ in range(200):
            if client.get(f"/api/chats/{chat_id}").json()["messages"][-1]["state"] != "running":
                return
            time.sleep(0.01)
        raise AssertionError("the reply never finished")

    with client:
        mock = client.post("/api/mocks", json={"type": "concept", "minutes": 15}).json()
        client.post(f"/api/mocks/{mock['id']}/start", json={"listening": True})
        settled(mock["id"])
        client.post(f"/api/chats/{mock['id']}/messages", json={"text": "An answer"})
        settled(mock["id"])
        client.post(f"/api/mocks/{mock['id']}/end", json={"listening": True})
        settled(mock["id"])
    heard = [tutor_module.LISTENING in prompt for prompt in FakeClaude.prompts]
    assert heard == [True, False, True]


async def test_imported_chats_stay_read_only_and_can_be_continued(home):
    imported = Chat.new("Planning my week", kind="imported")
    answer = {"kind": "text", "text": "Do arrays first."}
    imported.messages = [
        {"role": "learner", "text": "Plan my week", "at": "2026-12-01T10:00:00+05:30"},
        {"role": "tutor", "state": "done", "error": "", "parts": [answer]},
    ]
    ChatStore(home / ".deskmate" / "chats").save(imported)
    FakeClaude.scripts = [[result()]]
    tutor = make_tutor(home)
    with pytest.raises(TutorError):
        tutor.send(imported.id, "more")
    chat = tutor.start("Let's continue", meta={"continues": imported.id})
    assert chat.title == "Planning my week"
    await finish(tutor, chat.id)
    earlier = "<earlier_conversation>\nLearner: Plan my week\n\nBuddy: Do arrays first."
    assert earlier in FakeClaude.prompts[0]
    await tutor.delete(imported.id)
    assert saved(home, imported.id)["meta"]["deleted"] is True
    assert [listed.id for listed in tutor.chats()] == [chat.id]
    with pytest.raises(ChatNotFound):
        tutor.chat(imported.id)


async def test_a_paper_chat_starts_with_the_paper(home):
    FakeClaude.scripts = [[result()], [result()]]
    tutor = make_tutor(home)
    meta = {"paper": "attention-2017", "title": "Attention Is All You Need"}
    chat = tutor.start("Walk me through this paper.", kind="paper", meta=meta)
    await finish(tutor, chat.id)
    assert chat.title == "Attention Is All You Need"
    assert "<paper>\nSlug: attention-2017" in FakeClaude.prompts[0]
    assert {"show_figure", "show_page"} <= set(FakeClaude.options[0].mcp_servers["study"]["tools"])
    await finish(tutor, tutor.send(chat.id, "next").id)
    assert "<paper>" not in FakeClaude.prompts[1]


async def test_a_chat_that_starts_with_hi_is_named_after_what_follows(home):
    FakeClaude.scripts = [[result()], [result()], [result()]]
    tutor = make_tutor(home)
    chat = tutor.start("hi")
    await finish(tutor, chat.id)
    tutor.send(chat.id, "Explain the KV cache and why it speeds up decoding")
    await finish(tutor, chat.id)
    assert tutor.chat(chat.id).title == "Explain the KV cache and why it speeds up decoding"
    tutor.send(chat.id, "Now something else entirely")
    await finish(tutor, chat.id)
    assert tutor.chat(chat.id).title == "Explain the KV cache and why it speeds up decoding"


async def test_a_paper_only_a_browser_can_get_goes_through_the_papers_page(home, monkeypatch):
    def refuse(url: str, **_: Any) -> bytes:
        raise papers.PaperError(papers._status_message("OpenReview", 403), status=403)

    monkeypatch.setattr(papers, "_http_get", refuse)
    link = "https://openreview.net/forum?id=YicbFdNTTy"
    FakeClaude.scripts = [[("tool", "add_paper", {"source": link}), result()]]
    tutor = make_tutor(home)
    await finish(tutor, tutor.start(f"Read {link} with me").id)
    reply = FakeClaude.results[0]
    assert reply["is_error"] is True
    text = reply["content"][0]["text"]
    assert "would not let Deskmate download this (error 403)" in text
    assert (
        "[Open it on Papers](/papers?link=https%3A%2F%2Fopenreview.net%2Fforum%3Fid%3DYicbFdNTTy)"
        in text
    )


def _checked(home, *entries):
    """Buddy's notes, each as (skill, verdict, day in December, extra fields)."""
    lines = [
        json.dumps({"at": f"2026-12-{day:02d}T10:00:00", "skill": name, "verdict": verdict} | extra)
        for name, verdict, day, extra in entries
    ]
    (home / ".deskmate" / "skills.jsonl").write_text("".join(line + "\n" for line in lines))


async def test_the_tutor_knows_what_is_due_weak_and_to_learn(home):
    _checked(
        home,
        ("Attention scaling", "gap", 8, {"note": "Said it was to normalize."}),
        ("Beam search", "unstudied", 9, {"chat": "r", "topic": 1}),
    )
    FakeClaude.scripts = [[result()]]
    tutor = make_tutor(home)
    await finish(tutor, tutor.start("What should I work on?").id)
    prompt = FakeClaude.prompts[0]
    assert (
        "Today's review: 1 topic left, about 2 minutes, not started: Attention scaling.\n"
        "Weak lately, weakest first:\n"
        "- Attention scaling: Gap when Buddy checked it 2 days ago. Said it was to normalize.\n"
        "To learn first (not studied yet, so Review doesn't ask about them):\n"
        "- Beam search: You said you haven't studied it yet.\n"
    ) in prompt
    assert "- Gaps: Attention scaling." in prompt  # the skill map


def test_a_review_runs_one_topic_at_a_time_in_one_chat(home):
    _checked(
        home,
        ("KV cache", "gap", 8, {"chat": "r", "topic": 1, "question": "What does it store?"}),
        ("SVD", "shaky", 7, {}),
    )
    noted = {"topic": 1, "verdict": "Strong", "question": "Why not cache Q?", "note": "Clear."}
    FakeClaude.scripts = [
        [*stream("First question"), result()],
        [("tool", "finish_topic", noted), *stream("Second question"), result()],
        [("tool", "finish_topic", {"topic": 2, "verdict": "unstudied"}), result()],
    ]
    with api(home) as client:
        today = client.get("/api/review").json()
        assert [topic["name"] for topic in today["topics"]] == ["KV cache", "SVD"]
        chat = client.post("/api/review", json={}).json()["chat"]
        settle(client, chat)
        opened = client.get(f"/api/chats/{chat}").json()
        assert (opened["kind"], opened["title"]) == ("review", "Review for Thursday 10 December")
        assert opened["messages"][0]["text"] == "Let's start today's review."
        assert opened["messages"][0]["prompted"] is True
        # Coming back carries on in the same chat, from Today, Review or the plan.
        assert client.post("/api/review", json={}).json() == {"chat": chat}
        assert client.get("/api/today").json()["review"]["chat"] == chat

        client.post(f"/api/chats/{chat}/messages", json={"text": "Q is only for this token"})
        answered = settle(client, chat)
        part = answered["messages"][-1]["parts"][0]
        back = answered["meta"]["review"]["topics"][0]["back"]
        assert part == {
            "kind": "reviewed",
            "key": "skill:kv-cache",
            "name": "KV cache",
            "where": part["where"],
            "verdict": "strong",
            "skill": "KV cache",
            "note": "Clear.",
            "back": back,
        }
        assert back > "2026-12-10"
        said, following = FakeClaude.results[0]["content"][0]["text"].split("\n\n")
        assert said.startswith("Noted. Topic 2 of 2 is open: SVD. ")
        assert following.startswith("2. SVD (studied in: ")
        assert client.get("/api/review").json()["left"] == 1

        client.post(f"/api/chats/{chat}/messages", json={"text": "Not studied yet"})
        settle(client, chat)
        view = client.get("/api/review").json()
        assert (view["topics"], view["left"], view["chat"]) == ([], 0, "")
        assert [topic["name"] for topic in view["done"]] == ["KV cache"]
        assert [topic["name"] for topic in view["learn"]] == ["SVD"]
        refused = client.post("/api/review", json={})
        assert (refused.status_code, refused.json()["detail"]) == (
            409,
            "Nothing is due for review today.",
        )
        gone = client.post("/api/review", json={"topics": ["skill:gone"]})
        assert gone.status_code == 409
        assert "Refresh to see what is" in gone.json()["detail"]

    first, second, third = FakeClaude.prompts
    topic = first.split("<review>\n")[1].split("\n</review>")[0]
    assert topic.startswith("1. KV cache (studied in: ")
    assert 'You asked: "What does it store?"' in topic
    assert "Today's review" not in first  # the snapshot doesn't give away the topics ahead
    assert "<review_progress>Topic 1 of 2 is open: KV cache. " in first
    assert "<review>" not in second
    assert "<review_progress>Topic 1 of 2 is open: KV cache. " in second
    assert "<review_progress>Topic 2 of 2 is open: SVD. " in third
    options = FakeClaude.options[0]
    assert "This chat is a review" in options.system_prompt
    assert "finish_topic" in options.mcp_servers["study"]["tools"]


async def test_a_review_whose_session_is_gone_gets_the_open_topic_again(home, monkeypatch):
    _checked(home, ("KV cache", "gap", 8, {}), ("SVD", "shaky", 7, {}))
    FakeClaude.scripts = [
        [("tool", "finish_topic", {"topic": 1, "verdict": "strong"}), result()],
        [result()],
    ]
    tutor = make_tutor(home)
    chat = tutor.review([])
    await finish(tutor, chat)
    monkeypatch.setattr(tutor_module, "get_session_info", lambda *a, **k: None)
    await tutor.close()
    await finish(tutor, tutor.send(chat, "I'm back").id)
    topics = FakeClaude.prompts[1].split("<review>\n")[1].split("\n</review>")[0]
    assert topics.startswith("2. SVD")


async def test_a_topic_the_app_cannot_finish_is_explained_to_the_tutor(home):
    (home.parent / "plan.md").write_text("## Plan\n\n- [x] P1-K1 Attention: heads\n")
    FakeClaude.scripts = [
        [
            ("tool", "finish_topic", {"topic": 4, "verdict": "gap"}),
            ("tool", "finish_topic", {"topic": 1, "verdict": "gap"}),
            result(),
        ]
    ]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.review([]))
    replies = [(reply["is_error"], reply["content"][0]["text"]) for reply in FakeClaude.results]
    assert replies == [
        (True, "This review has topics 1 to 1."),
        (True, 'Give the skill you checked on "Attention" in a few words, such as "KV cache".'),
    ]
    assert chat.messages[-1]["parts"] == []
    for kind in ("chat", "paper", "mock"):
        assert tutor_tools.PREFIX + "finish_topic" not in tutor_tools.tool_names(Chat.new("", kind))
    assert tutor_tools.PREFIX + "note_skill" not in tutor_tools.tool_names(Chat.new("", "review"))


def test_a_skill_to_learn_opens_one_chat_that_teaches_it(home, monkeypatch):
    # Messages are stamped with the clock; keep it on the app's today, whatever day this runs.
    monkeypatch.setattr(tutor_module, "now", lambda: f"{TODAY}T00:00:00")
    _checked(home, ("Beam search", "unstudied", 9, {"chat": "r", "topic": 1}))
    FakeClaude.scripts = [[*stream("What do you know?"), result()], [result()]]
    with api(home) as client:
        chat = client.post("/api/skills/beam-search/learn").json()["chat"]
        opened = settle(client, chat)
        assert opened["title"] == "Beam search"
        assert opened["messages"][0]["text"] == "Teach me Beam search. I haven't studied it yet."
        assert client.post("/api/skills/beam-search/learn").json() == {"chat": chat}
        assert client.get("/api/review").json()["learn"] != []  # only opened so far
        client.post(f"/api/chats/{chat}/messages", json={"text": "It keeps several guesses"})
        settle(client, chat)
        assert client.get("/api/review").json()["learn"] == []
        assert client.post("/api/skills/gone/learn").status_code == 409
    learn = FakeClaude.prompts[0].split("<learn>\n")[1].split("\n</learn>")[0]
    assert learn == f"{LEARN_GUIDE}\nBeam search: You said you haven't studied it yet."
    assert "<learn>" not in FakeClaude.prompts[1]


def test_cards_added_before_there_was_review_are_left_out_of_old_chats(home):
    chat = Chat.new("Old")
    text = {"kind": "text", "text": "Added one."}
    cards = {"kind": "cards", "cards": [{"id": "C1", "question": "Why?"}]}
    chat.messages = [{"role": "tutor", "state": "done", "parts": [text, cards]}]
    ChatStore(load_config(home).chats).save(chat)
    with api(home) as client:
        shown = client.get(f"/api/chats/{chat.id}").json()["messages"][0]
    assert shown["parts"] == [text]
    assert saved(home, chat.id)["messages"][0]["parts"] == [text, cards]


def _with_profile(home, journal=True):
    config = (home / ".deskmate" / "config.toml").read_text()
    config = config.replace(
        "[tutor]\n",
        '[tutor]\nabout_me = ["me.md", "notes/pace.md", "missing.md"]\n\n'
        '[activity]\njournal = "journal"\n',
    )
    (home / ".deskmate" / "config.toml").write_text(config)
    (home / "me.md").write_text("# Me\n\nResearch-level NLP. Weak on statistics.\n")
    (home / "notes").mkdir()
    front = "---\nname: pace\nmetadata:\n  type: feedback\n---\n\n"
    (home / "notes" / "pace.md").write_text(front + "State the plan up front.\n")
    if journal:
        (home / "journal").mkdir()
        (home / "journal" / "2026-12-01-old.md").write_text("Old session.\n")
        (home / "journal" / "2026-12-08-kv.md").write_text("Covered the KV cache. Next: GQA.\n")
        (home / "journal" / "notes.md").write_text("Not a session.\n")


def test_the_learner_profile_gathers_their_own_notes_and_last_session(home):
    _with_profile(home)
    profile = tutor_module.learner_profile(load_config(home))
    assert profile == (
        "### me.md\n# Me\n\nResearch-level NLP. Weak on statistics.\n\n"
        "### notes/pace.md\nState the plan up front.\n\n"
        "### Last session: journal/2026-12-08-kv.md\nCovered the KV cache. Next: GQA."
    )
    (home / "me.md").write_text("x" * 9_000)
    assert "x" * 8_000 + "\n(cut short)" in tutor_module.learner_profile(load_config(home))


def test_no_notes_means_no_profile(home):
    assert tutor_module.learner_profile(load_config(home)) == ""


async def test_the_profile_is_sent_once_and_again_when_it_changes(home, monkeypatch):
    _with_profile(home, journal=False)
    FakeClaude.scripts = [[result()], [result()], [result()], [result()]]
    tutor = make_tutor(home)
    chat = tutor.start("hello")
    await finish(tutor, chat.id)
    first = FakeClaude.prompts[0]
    assert first.index("<learner_profile>\n### me.md") < first.index("<study_snapshot>")
    await finish(tutor, tutor.send(chat.id, "next").id)
    assert "<learner_profile>" not in FakeClaude.prompts[1]
    (home / "me.md").write_text("Now confident with statistics.\n")
    await finish(tutor, tutor.send(chat.id, "and now").id)
    assert "Now confident with statistics." in FakeClaude.prompts[2]
    # A session Claude Code no longer has starts over, so it needs the profile again.
    monkeypatch.setattr(tutor_module, "get_session_info", lambda *a, **k: None)
    await tutor.close()
    await finish(tutor, tutor.send(chat.id, "back again").id)
    assert "<learner_profile>" in FakeClaude.prompts[3]


async def test_a_scorecard_carries_a_strong_answer(home):
    score = {
        "score": 4,
        "summary": "Short.",
        "strengths": [],
        "fixes": ["Shapes first"],
        "better_answer": "  Q = XW_Q, then softmax(QK^T / sqrt(d_k)) V.  ",
    }
    FakeClaude.scripts = [[("tool", "finish_mock", score), result()]]
    tutor = make_tutor(home)
    mock = tutor.create_mock("concept", "attention", 15)
    done = await finish(tutor, tutor.send(mock.id, "I'm ready. Let's start.").id)
    card = done.messages[-1]["parts"][-1]
    assert card["better_answer"] == "Q = XW_Q, then softmax(QK^T / sqrt(d_k)) V."
    # Text that arrives JSON-encoded twice is decoded once more, so its math stays intact.
    twice = {**score, "better_answer": json.dumps('Scale by $\\sqrt{d_k}$, "always".')}
    FakeClaude.scripts = [[("tool", "finish_mock", twice), result()]]
    again = tutor.create_mock("concept", "attention", 15)
    done = await finish(tutor, tutor.send(again.id, "I'm ready. Let's start.").id)
    assert done.messages[-1]["parts"][-1]["better_answer"] == 'Scale by $\\sqrt{d_k}$, "always".'
    assert tutor_tools._text('"not JSON \\q"') == '"not JSON \\q"'
    assert tutor_tools._text('"quoted" and "more"') == '"quoted" and "more"'
    # Math with every backslash doubled is set right: math would read \\ as a new line.
    doubled = "So $q \\\\cdot k$ has spread $\\\\sqrt{d_k}$, about $\\\\pm 8$."
    assert tutor_tools._text(doubled) == "So $q \\cdot k$ has spread $\\sqrt{d_k}$, about $\\pm 8$."
    kept = "$$a \\\\ b$$ and `x\\\\y`"  # a real line break, and code
    assert tutor_tools._text(kept) == kept
    schema = FakeClaude.options[0].mcp_servers["study"]["tools"]["finish_mock"].input_schema
    assert "better_answer" in schema["required"]


async def test_the_tutor_saves_the_day_plan_for_today(home):
    _checked(home, ("KV cache", "gap", 8, {}), ("SVD", "shaky", 7, {}))
    items = [
        {"kind": "lane", "lane": "Plan", "item": "P1-K1", "minutes": 40},
        {"kind": "reviews", "minutes": 10},
        {"kind": "task", "text": "Watch the first 20 minutes", "minutes": 20},
    ]
    plan = {"items": items, "start": "8 pm", "note": '"Moved the paper to Sunday."'}
    FakeClaude.scripts = [[("tool", "set_day_plan", plan), result()]]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("Plan my day").id)
    part = chat.messages[-1]["parts"][0]
    assert part == {
        "kind": "dayplan",
        "date": "2026-12-10",
        "start": "8 pm",
        "note": "Moved the paper to Sunday.",
        "done": 0,
        "total": 3,
        "minutes": 70,
        "items": [
            {"text": "Plan: P1-K1 Attention", "minutes": 40, "carried": None, "done": False},
            {"text": "Review 2 topics", "minutes": 10, "carried": None, "done": False},
            {"text": "Watch the first 20 minutes", "minutes": 20, "carried": None, "done": False},
        ],
    }
    assert "Saved" in FakeClaude.results[0]["content"][0]["text"]
    saved_plan = json.loads((home / ".deskmate" / "days" / "2026-12-10.json").read_text())
    assert (saved_plan["chat"], saved_plan["items"][0]["code"]) == (chat.id, "P1-K1")


async def test_a_plan_the_app_cannot_keep_is_explained_to_the_tutor(home):
    plan = {"items": [{"kind": "lane", "lane": "Plan", "item": "Z9", "minutes": 30}], "start": ""}
    FakeClaude.scripts = [[("tool", "set_day_plan", plan), result()]]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("Plan my day").id)
    assert FakeClaude.results[0]["is_error"] is True
    assert (
        'Plan has no item "Z9". Use its code or title, such as: P1-K1 Attention'
        in (FakeClaude.results[0]["content"][0]["text"])
    )
    assert chat.messages[-1]["parts"] == []
    assert not (home / ".deskmate" / "days").exists()


def test_mock_interviews_cannot_plan_the_day(home):
    assert tutor_tools.PREFIX + "set_day_plan" in tutor_tools.tool_names(Chat.new("", "chat"))
    assert tutor_tools.PREFIX + "set_day_plan" not in tutor_tools.tool_names(Chat.new("", "mock"))


async def test_a_check_in_chat_plans_the_day_and_does_not_count_as_study(home):
    FakeClaude.scripts = [[result()], [result()]]
    client = TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )
    with client:
        chat = client.post("/api/chats", json={"text": "Plan today", "check_in": True}).json()
        assert chat["meta"] == {"checkIn": True}  # the page leaves out the chat buttons
        with client.stream("GET", f"/api/chats/{chat['id']}/live") as live:
            list(live.iter_lines())
        client.post(f"/api/chats/{chat['id']}/messages", json={"text": "An hour, from 8"})
        with client.stream("GET", f"/api/chats/{chat['id']}/live") as live:
            list(live.iter_lines())
        check = client.get("/api/today").json()["checkIn"]
    assert saved(home, chat["id"])["meta"]["checkIn"] is True
    assert "<check_in>\n" + CHECK_IN_GUIDE + "</check_in>" in FakeClaude.prompts[0]
    assert "<check_in>" not in FakeClaude.prompts[1]
    assert check["studiedToday"] is False


def test_the_snapshot_says_which_days_the_learner_studied(home):
    snapshot = snapshot_of(home)
    assert (
        "Study days: studied on 0 of the last 6 days (none). Nothing logged in the last 14 days. "
        "Today: nothing logged yet.\nNo plan for today yet." in snapshot
    )


async def test_a_message_the_app_wrote_from_a_button_is_not_study_on_its_own(home, monkeypatch):
    # Messages are stamped with the clock; keep it on the app's today, whatever day the test runs.
    monkeypatch.setattr(tutor_module, "now", lambda: f"{TODAY}T20:00:00+05:30")
    FakeClaude.scripts = [[result()], [result()], [result()]]
    client = TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )

    def studied():
        return client.get("/api/today").json()["checkIn"]["studiedToday"]

    def wait(chat_id):
        with client.stream("GET", f"/api/chats/{chat_id}/live") as live:
            list(live.iter_lines())

    with client:
        opened = {"text": "Let's study P1-K1 Attention.", "prompted": True}
        chat = client.post("/api/chats", json=opened).json()
        wait(chat["id"])
        assert saved(home, chat["id"])["messages"][0]["prompted"] is True
        assert studied() is False  # opened from Today, then left
        client.post(f"/api/chats/{chat['id']}/messages", json={"text": "Why scale by root d?"})
        wait(chat["id"])
        assert "prompted" not in saved(home, chat["id"])["messages"][2]
        assert studied() is True
        typed = client.post("/api/chats", json={"text": "Explain BPE"}).json()
        wait(typed["id"])
        assert "prompted" not in saved(home, typed["id"])["messages"][0]


async def test_reading_a_saved_paper_starts_with_a_message_the_app_wrote(home):
    config = load_config(home)
    folder = config.papers.folder / "attention-2017"
    folder.mkdir(parents=True)
    (folder / "paper.pdf").write_bytes(b"%PDF-1.4")
    meta = {"slug": "attention-2017", "title": "Attention", "added": "2026-12-10T09:00:00+05:30"}
    (folder / "meta.json").write_text(json.dumps(meta))
    FakeClaude.scripts = [[result()]]
    client = TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )
    with client:
        chat = client.post("/api/papers/attention-2017/read").json()
        with client.stream("GET", f"/api/chats/{chat['id']}/live") as live:
            list(live.iter_lines())
    opener = saved(home, chat["id"])["messages"][0]
    assert (opener["text"], opener["prompted"]) == ("Walk me through this paper.", True)


def test_the_snapshot_names_the_lessons_lane(home):
    settings = home / ".deskmate" / "config.toml"
    lane = '\n[[lanes]]\nid = "lessons"\nname = "Lessons"\nfile = "lessons.md"\nlessons = true\n'
    settings.write_text(settings.read_text() + lane)
    snapshot = snapshot_of(home)
    file = home / "lessons.md"
    assert f"Lessons: no lessons planned yet. File: {file}. This is the lessons lane." in snapshot
    file.write_text("# Lessons\n\n## Transformers\n\n- [ ] Positional encodings: RoPE (45 min)\n")
    snapshot = snapshot_of(home)
    assert (
        'Lessons: 0 of 1 done in "Transformers", 0 of 1 overall. '
        f"Next: Positional encodings (RoPE (45 min)). File: {file}. This is the lessons lane."
    ) in snapshot
    assert "This is the lessons lane." not in snapshot.split("Lessons:")[0]


async def test_the_tutor_ticks_a_task_on_today_s_plan(home):
    task = {"kind": "task", "text": "Watch the first 20 minutes", "minutes": 20}
    days.save_plan(load_config(home), TODAY, [task])
    FakeClaude.scripts = [
        [("tool", "tick_task", {"task": "Watch the first 20 minutes"}), result()],
        [("tool", "tick_task", {"task": "Read the paper"}), result()],
    ]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("I watched it").id)
    assert days.load_plan(load_config(home), TODAY)["items"][0]["done"] is True
    await finish(tutor, tutor.send(chat.id, "And the paper").id)
    assert FakeClaude.results[1]["is_error"] is True
    assert 'no task "Read the paper"' in FakeClaude.results[1]["content"][0]["text"]
    assert tutor_tools.PREFIX + "tick_task" not in tutor_tools.tool_names(Chat.new("", "mock"))


def test_today_s_items_start_their_chat_once(home):
    _checked(home, ("KV cache", "gap", 8, {}))
    FakeClaude.scripts = [[*stream("Let's go"), result()] for _ in range(3)]
    items = [
        {"kind": "lane", "lane": "Plan", "item": "P1-K1", "minutes": 40},
        {"kind": "reviews", "minutes": 10},
        {"kind": "task", "text": "Watch the first 20 minutes of the video", "minutes": 20},
    ]
    days.save_plan(load_config(home), TODAY, items)
    with api(home) as client:
        first = client.post("/api/today/plan/0/start").json()["chat"]
        opened = client.get(f"/api/chats/{first}").json()
        assert opened["title"] == "P1-K1 Attention"
        assert opened["messages"][0]["text"] == "Let's study P1-K1 Attention."
        assert opened["messages"][0]["prompted"] is True
        assert client.post("/api/today/plan/0/start").json() == {"chat": first}
        plan = client.get("/api/today").json()["checkIn"]["plan"]
        assert plan["items"][0]["chat"] == first
        refused = client.post("/api/today/plan/1/start")
        assert (refused.status_code, refused.json()["detail"]) == (
            409,
            "Reviews start from the Review page.",
        )
        task = client.get(f"/api/chats/{client.post('/api/today/plan/2/start').json()['chat']}")
        assert task.json()["title"] == "Watch the first 20 minutes of the video"
        assert task.json()["messages"][0]["text"] == (
            "Let's work on this from today's plan: Watch the first 20 minutes of the video."
        )
        client.delete(f"/api/chats/{first}")
        assert client.get("/api/today").json()["checkIn"]["plan"]["items"][0]["chat"] == ""
        second = client.post("/api/today/plan/0/start").json()["chat"]
        assert second != first


def test_fifteen_minutes_go_to_the_next_piece_of_an_item(home):
    split = {"pieces": ["Scores", "Softmax", "Heads"]}
    FakeClaude.scripts = [
        [("tool", "split_item", split), *stream("What is a score?"), result()],
        [("tool", "finish_piece", {"piece": 1}), *stream("Right. Next is softmax."), result()],
        [*stream("What was a score again?"), result()],
    ]
    with api(home) as client:
        today = client.get("/api/today").json()
        wanted = today["short"]
        assert (wanted["name"], wanted["piece"]) == ("P1-K1 Attention", "")
        assert today["lanes"][0]["next"]["pieces"] is None
        study = f"/api/lanes/{wanted['lane']}/items/{wanted['key']}/study"
        chat = client.post(study, json={"minutes": 15}).json()["chat"]
        settle(client, chat)
        opened = client.get(f"/api/chats/{chat}").json()
        assert opened["title"] == "P1-K1 Attention"
        assert opened["messages"][0]["text"] == (
            "I have 15 minutes. Let's do one piece of P1-K1 Attention."
        )
        assert opened["messages"][0]["prompted"] is True
        assert opened["messages"][1]["parts"][0] == {"kind": "pieces", "pieces": split["pieces"]}
        assert "<item_pieces>Not split into pieces yet.</item_pieces>" in FakeClaude.prompts[0]
        assert "<sitting_clock>0 of 15 minutes used</sitting_clock>" in FakeClaude.prompts[0]
        assert client.get("/api/today").json()["short"]["piece"] == "Scores"

        # Pressed again before answering, it opens the same question instead of asking twice.
        assert client.post(study, json={"minutes": 15}).json() == {"chat": chat}
        assert len(client.get(f"/api/chats/{chat}").json()["messages"]) == 2

        client.post(f"/api/chats/{chat}/messages", json={"text": "How well a key fits"})
        settle(client, chat)
        said = client.get(f"/api/chats/{chat}").json()["messages"][-1]["parts"][0]
        assert said == {"kind": "step", "text": "Finished piece 1 of 3: Scores"}
        assert "Next is piece 2." in FakeClaude.results[1]["content"][0]["text"]
        today = client.get("/api/today").json()
        assert today["lanes"][0]["next"]["pieces"] == {"done": 1, "total": 3, "next": "Softmax"}
        assert today["short"]["piece"] == "Softmax"
        assert "1 of its 3 pieces are done, next: Softmax." in snapshot_of(home)

        # The next time, the same chat goes on with the next piece.
        assert client.post(study, json={"minutes": 15}).json() == {"chat": chat}
        settle(client, chat)
        assert FakeClaude.prompts[2].endswith("I have 15 minutes. Let's do the next piece.")
        assert "2. [ ] Softmax; 3. [ ] Heads. Next is piece 2." in FakeClaude.prompts[2]


def test_an_item_planned_for_one_piece_starts_as_a_short_sitting(home):
    FakeClaude.scripts = [[*stream("ok"), result()] for _ in range(2)]
    items = [{"kind": "lane", "lane": "p", "item": "P1-K1", "minutes": 10, "piece": True}]
    days.save_plan(load_config(home), TODAY, items)
    with api(home) as client:
        chat = client.post("/api/today/plan/0/start").json()["chat"]
        settle(client, chat)
        said = client.get(f"/api/chats/{chat}").json()["messages"][0]["text"]
        assert said == "I have 10 minutes. Let's do one piece of P1-K1 Attention."
        plan = client.get("/api/today").json()["checkIn"]["plan"]
        assert (plan["items"][0]["chat"], plan["items"][0]["pieces"]) == (chat, None)
        assert client.post("/api/today/plan/0/start").json() == {"chat": chat}
        refused = client.post(
            f"/api/lanes/p/items/{plan['items'][0]['key']}/study", json={"minutes": 500}
        )
        assert refused.status_code == 422


async def test_the_last_piece_asks_to_tick_the_item(home):
    FakeClaude.scripts = [
        [
            ("tool", "split_item", {"pieces": ["Scores", "Softmax"]}),
            ("tool", "finish_piece", {"piece": 1}),
            ("tool", "finish_piece", {"piece": 2}),
            ("tool", "finish_piece", {"piece": 3}),
            result(),
        ]
    ]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.study("p", "k", "P1-K1", "P1-K1 Attention"))
    assert [piece["done"] for piece in chat.meta["pieces"]] == ["2026-12-10", "2026-12-10"]
    said = [answer["content"][0]["text"] for answer in FakeClaude.results]
    assert "propose ticking it in its plan file" not in said[1]
    assert "propose ticking it in its plan file" in said[2]
    assert FakeClaude.results[3]["is_error"] is True
    assert "sitting_clock" not in FakeClaude.prompts[0]


def test_only_the_chat_of_a_plan_item_has_pieces(home):
    config = load_config(home)
    of_item, plain = Chat.new("P1-K1", meta={"item": {"lane": "p"}}), Chat.new("Hi")
    for name in ("split_item", "finish_piece"):
        assert tutor_tools.PREFIX + name in tutor_tools.tool_names(of_item)
        assert tutor_tools.PREFIX + name not in tutor_tools.tool_names(plain)
    assert "split_item" in system_prompt(config, of_item)
    assert "split_item" not in system_prompt(config, plain)


def test_a_lane_item_keeps_one_chat_wherever_it_is_started(home):
    FakeClaude.scripts = [[*stream("ok"), result()] for _ in range(3)]
    with api(home) as client:
        upcoming = client.get("/api/today").json()["lanes"][0]["next"]
        assert upcoming["chat"] == ""
        chat = client.post(f"/api/lanes/p/items/{upcoming['key']}/study").json()["chat"]
        settle(client, chat)
        assert client.get(f"/api/chats/{chat}").json()["title"] == "P1-K1 Attention"
        assert client.get("/api/today").json()["lanes"][0]["next"]["chat"] == chat
        study_again = client.post(f"/api/lanes/p/items/{upcoming['key']}/study")
        assert study_again.json() == {"chat": chat}
        # A plan made afterwards carries on in the same chat.
        days.save_plan(load_config(home), TODAY, [{"kind": "lane", "lane": "p", "item": "P1-K1"}])
        assert client.get("/api/today").json()["checkIn"]["plan"]["items"][0]["chat"] == chat
        assert client.post("/api/today/plan/0/start").json() == {"chat": chat}
        # Its text changed, so its key did too, but its code still finds the chat.
        (home.parent / "plan.md").write_text("## Plan\n\n- [ ] P1-K1 Attention: all heads\n")
        changed = client.get("/api/today").json()["lanes"][0]["next"]
        assert (changed["key"] != upcoming["key"], changed["chat"]) == (True, chat)
        client.delete(f"/api/chats/{chat}")
        assert client.get("/api/today").json()["lanes"][0]["next"]["chat"] == ""
        gone = client.post("/api/lanes/p/items/0123456789abcdef/study")
        assert (gone.status_code, gone.json()["detail"]) == (
            409,
            "That item changed in your plan. Refresh to see it.",
        )


def test_an_item_carries_on_in_a_chat_started_for_it_before_chats_kept_their_item(home):
    FakeClaude.scripts = [[*stream("ok"), result()] for _ in range(2)]
    with api(home) as client:
        older = client.post(
            "/api/chats", json={"text": "Let's study P1-K1 Attention.", "prompted": True}
        ).json()["id"]
        settle(client, older)
        other = client.post("/api/chats", json={"text": "Let's study P1-K1 Attention, again."})
        settle(client, other.json()["id"])
        key = client.get("/api/today").json()["lanes"][0]["next"]["key"]
        assert client.post(f"/api/lanes/p/items/{key}/study").json() == {"chat": older}
        assert client.get(f"/api/chats/{older}").json()["title"] == "P1-K1 Attention"
        assert client.get("/api/today").json()["lanes"][0]["next"]["chat"] == older


def test_a_chat_started_from_a_button_can_be_named(home):
    FakeClaude.scripts = [[*stream("ok"), result()]]
    with api(home) as client:
        started = client.post(
            "/api/chats",
            json={"text": "Let's plan a series of lessons.", "prompted": True, "title": "Lessons"},
        ).json()
        assert (started["title"], started["messages"][0]["text"]) == (
            "Lessons",
            "Let's plan a series of lessons.",
        )
        settle(client, started["id"])


def api(home) -> TestClient:
    return TestClient(
        create_app(home, today=lambda: TODAY),
        base_url="http://127.0.0.1",
        headers={"X-Deskmate": "1"},
    )


def settle(client: TestClient, chat_id: str) -> dict[str, Any]:
    with client.stream("GET", f"/api/chats/{chat_id}/live") as live:
        frames = [json.loads(line[6:]) for line in live.iter_lines() if line.startswith("data: ")]
    return frames[-1]


def test_a_session_is_wrapped_up_or_skipped_from_today(home):
    FakeClaude.scripts = [[*stream("ok"), result()] for _ in range(6)]
    with api(home) as client:
        chat = client.post("/api/chats", json={"text": "What is a KV cache?"}).json()
        settle(client, chat["id"])
        client.post(f"/api/chats/{chat['id']}/messages", json={"text": "Why only K and V?"})
        settle(client, chat["id"])
        assert wrapup.needs_wrap(make_tutor(home).chat(chat["id"]))
        wrapped = client.post(f"/api/chats/{chat['id']}/wrap-up").json()
        assert wrapped["messages"][-2]["text"] == wrapup.WRAP_UP
        assert wrapped["messages"][-2]["prompted"] is True
        settle(client, chat["id"])
        assert FakeClaude.prompts[-1].endswith(wrapup.WRAP_UP)
        assert not wrapup.needs_wrap(make_tutor(home).chat(chat["id"]))

        other = client.post("/api/chats", json={"text": "Explain RoPE"}).json()
        settle(client, other["id"])
        client.post(f"/api/chats/{other['id']}/messages", json={"text": "/wrap"})
        settle(client, other["id"])
        assert not wrapup.needs_wrap(make_tutor(home).chat(other["id"]))
        client.post(f"/api/chats/{other['id']}/messages", json={"text": "One more thing"})
        settle(client, other["id"])
        client.post(f"/api/chats/{other['id']}/messages", json={"text": "And this"})
        settle(client, other["id"])
        assert wrapup.needs_wrap(make_tutor(home).chat(other["id"]))
        assert client.post(f"/api/chats/{other['id']}/wrap-up/skip").json() == {"ok": True}
        assert not wrapup.needs_wrap(make_tutor(home).chat(other["id"]))


def test_today_lists_sessions_left_without_a_wrap_up(home):
    store = ChatStore(home / ".deskmate" / "chats")
    left = Chat.new("Sliding window")
    said = {"role": "learner", "text": "x", "at": "2026-12-09T20:00:00+05:30"}
    left.messages = [said, said]
    left.updated = (datetime.now().astimezone() - timedelta(hours=3)).isoformat()
    store.save(left)
    with api(home) as client:
        today = client.get("/api/today").json()
    assert today["unwrapped"] == [
        {"id": left.id, "title": "Sliding window", "updated": left.updated}
    ]
    assert today["lookBack"] is None


def test_mocks_and_imported_chats_are_not_wrapped_up(home):
    mock = make_tutor(home).create_mock("concept", "Attention", 30)
    with api(home) as client:
        refused = client.post(f"/api/chats/{mock.id}/wrap-up")
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "Only a study chat can be wrapped up.",
    )


def test_the_look_back_chat_gets_the_cycle_in_numbers(home):
    settings = home / ".deskmate" / "config.toml"
    plain = settings.read_text()
    with api(home) as client:
        refused = client.post("/api/chats", json={"text": "Look back", "look_back": True})
        assert refused.json()["detail"].startswith("No cycle is ending now")
        phases = '\n[[phases]]\nname = "Cycle 1"\nstart = 2026-11-30\nend = 2026-12-12\n'
        settings.write_text(plain + phases)
        assert client.get("/api/today").json()["lookBack"]["daysLeft"] == 2
        assert "Cycle 1 ends 2026-12-12. Today offers a look-back" in snapshot_of(home)
        FakeClaude.scripts = [[*stream("How did it go?"), result()]]
        body = {"text": "Let's look back at Cycle 1.", "look_back": True, "prompted": True}
        chat = client.post("/api/chats", json=body).json()
        assert chat["meta"] == {"lookBack": "Cycle 1"}
        settle(client, chat["id"])
        assert client.get("/api/today").json()["lookBack"]["chat"] == chat["id"]
        prompt = FakeClaude.prompts[0]
        assert f"<look_back>\n{LOOK_BACK_GUIDE}\nLooking back at Cycle 1, Mon 11-30" in prompt
        assert "Today offers a look-back" not in prompt  # this is the look-back
        FakeClaude.scripts = [[*stream("Noted"), result()]]
        client.post(f"/api/chats/{chat['id']}/messages", json={"text": "Work got busy"})
        settle(client, chat["id"])
        assert client.get("/api/today").json()["lookBack"] is None
        assert not wrapup.needs_wrap(make_tutor(home).chat(chat["id"]))


async def test_buddy_saves_the_coding_profiles_the_learner_gives_it(home, monkeypatch):
    def look_up(platform, handle, cache):
        return "" if handle == "alice" else f"LeetCode has no user called {handle}."

    monkeypatch.setattr(profiles, "check_handle", look_up)
    FakeClaude.scripts = [
        [
            ("tool", "save_coding_profiles", {"leetcode": "https://leetcode.com/u/alice/"}),
            ("tool", "save_coding_profiles", {"leetcode": "bob"}),
            ("tool", "save_coding_profiles", {"codeforces": "a b"}),
            ("tool", "save_coding_profiles", {}),
            result(),
        ]
    ]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.start("My LeetCode is alice, save it").id)
    replies = [(reply["is_error"], reply["content"][0]["text"]) for reply in FakeClaude.results]
    assert replies == [
        (False, "Saved. Coding profiles now: LeetCode alice. Progress shows them."),
        (True, "LeetCode has no user called bob."),
        (True, "A username on Codeforces has only letters, digits, _, . and -."),
        (True, "Name at least one site to change."),
    ]
    assert load_config(home).profiles == {"leetcode": "alice"}
    assert chat.messages[-1]["parts"] == [
        {"kind": "step", "text": "Updated your coding profiles: LeetCode alice"}
    ]
    assert tutor_tools.PREFIX + "save_coding_profiles" not in tutor_tools.tool_names(
        Chat.new("", "mock")
    )


def test_buddy_s_settings_are_read_from_buddy_or_from_the_older_tutor(home):
    settings = home / ".deskmate" / "config.toml"
    settings.write_text(settings.read_text().replace("[tutor]\n", '[buddy]\nmodel = "opus"\n'))
    assert load_config(home).tutor.model == "opus"

    settings.write_text(settings.read_text() + '\n[tutor]\nmodel = "sonnet"\n')
    with pytest.raises(ConfigError, match=r"both \[buddy\] and \[tutor\]"):
        load_config(home)


async def test_buddy_notes_how_the_learner_did_on_their_skill_map(home):
    config = load_config(home)
    lane = config.lanes[0]
    key = plan_groups(lane, lane.file.read_text())[0].items[0].key
    FakeClaude.scripts = [
        [
            (
                "tool",
                "note_skill",
                {"skill": " Attention  scaling", "verdict": "Shaky", "note": "x"},
            ),
            (
                "tool",
                "note_skill",
                {"skill": "Heads", "verdict": "strong", "note": "y", "unit": "P9"},
            ),
            ("tool", "note_skill", {"skill": "SVD", "verdict": "studied", "note": "", "unit": ""}),
            result(),
        ]
    ]
    tutor = make_tutor(home)
    chat = await finish(tutor, tutor.study("p", key, "P1-K1", "P1-K1 Attention"))
    replies = [(reply["is_error"], reply["content"][0]["text"]) for reply in FakeClaude.results]
    assert replies == [
        (False, "Noted under P1-K1."),
        (
            True,
            'No plan item is called "P9". Give an item\'s code or title from the plan, or leave '
            "unit out.",
        ),
        (False, "Noted under P1-K1."),
    ]
    assert chat.messages[-1]["parts"] == [
        {"kind": "step", "text": "Noted on your skill map: Attention scaling, shaky"},
        {"kind": "step", "text": "Noted on your skill map: SVD, studied"},
    ]
    when = datetime.now().astimezone() + timedelta(minutes=1)
    found = skills.skill_map(skills.build(load_config(home), when), when)
    unit = found["areas"][0]["groups"][0]["units"][0]
    assert (unit["code"], unit["state"], unit["skills"]) == (
        "P1-K1",
        "shaky",
        ["attention-scaling", "svd"],
    )
    assert tutor_tools.PREFIX + "note_skill" not in tutor_tools.tool_names(Chat.new("", "mock"))
