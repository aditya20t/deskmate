"""The tutor on Codex, with a stand-in Codex app server that follows a script."""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from deskmate import apps, codex_tutor, tutor_tools
from deskmate import tutor as tutor_module
from deskmate.chats import Chat
from deskmate.config import load_config
from deskmate.tutor import Tutor

TODAY = date(2026, 12, 11)
FAKE = Path(__file__).with_name("fake_codex.py")


@pytest.fixture
def home(tmp_path, monkeypatch):
    study = tmp_path / "study"
    (study / ".deskmate").mkdir(parents=True)
    (study / ".deskmate" / "config.toml").write_text('[tutor]\ncodex_model = "gpt-test"\n')
    (study / "notes.md").write_text("# Notes\n\nAttention: softmax.\n")
    codex_home = tmp_path / "codex-home"
    (codex_home / "sessions" / "2026" / "12" / "10").mkdir(parents=True)
    (codex_home / "config.toml").write_text(
        '[mcp_servers.node_repl]\ncommand = "node"\n\n[mcp_servers."my server"]\nurl = "x"\n'
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    command = tmp_path / "codex"
    command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    command.chmod(0o755)
    monkeypatch.setattr(
        tutor_module.shutil, "which", lambda name: str(command) if name == "codex" else None
    )
    monkeypatch.setattr(tutor_module, "_signed_out", lambda app: False)
    monkeypatch.setenv("FAKE_CODEX_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setenv("FAKE_CODEX_SCRIPT", str(tmp_path / "script.json"))
    apps.choose(load_config(study), "codex")
    return study


def script(home: Path, turns: list[list[dict]], threads: tuple[str, ...] = ()) -> None:
    (home.parent / "script.json").write_text(json.dumps({"turns": turns, "threads": threads}))


def log(home: Path) -> list[dict]:
    lines = (home.parent / "log.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def sent(home: Path, method: str) -> list[dict]:
    return [entry["params"] for entry in log(home) if entry.get("method") == method]


def answers(home: Path) -> list[dict]:
    return [entry for entry in log(home) if entry.get("from") == "app" and "result" in entry]


def make_tutor(home: Path) -> Tutor:
    return Tutor(lambda: load_config(home), lambda: TODAY)


async def finish(tutor: Tutor, chat_id: str, on_change=None):
    chat = None
    async for chat in tutor.follow(chat_id):
        for part in chat.messages[-1]["parts"]:
            if on_change is not None and part["kind"] == "change" and part["state"] == "waiting":
                tutor.answer(chat_id, part["id"], on_change)
    return chat


async def test_a_chat_runs_on_codex_with_only_the_app_s_tools(home):
    script(
        home,
        [
            [
                {"say": "Let me look."},
                {"tool": "Read", "args": {"file_path": "notes.md"}},
                {"search": "attention scaling"},
                {
                    "tool": "Edit",
                    "args": {
                        "file_path": "notes.md",
                        "old_string": "softmax.",
                        "new_string": "softmax, scaled by sqrt(d).",
                    },
                },
                {"say": "Added the scaling."},
            ]
        ],
    )
    tutor = make_tutor(home)
    try:
        chat = await finish(tutor, tutor.start("Fix my notes").id, on_change=True)
    finally:
        await tutor.close()
    reply = chat.messages[-1]
    assert reply["state"] == "done"
    kinds = [(part["kind"], part.get("text") or part.get("state")) for part in reply["parts"]]
    assert kinds == [
        ("text", "Let me look."),
        ("step", "Read notes.md"),
        ("step", "Searched the web for attention scaling"),
        ("change", "allowed"),
        ("text", "Added the scaling."),
    ]
    assert "scaled by sqrt(d)" in (home / "notes.md").read_text()
    assert (chat.session, chat.meta["app"]) == ("aaaa-0", "codex")
    # Codex runs with no shell, no add-ons and none of the learner's own MCP servers.
    command = next(entry for entry in log(home) if entry.get("from") == "command")
    args = " ".join(command["args"])
    assert command["args"][0] == "app-server"
    for setting in (
        "features.shell_tool=false",
        "features.plugins=false",
        "features.computer_use=false",
        "mcp_servers.node_repl.enabled=false",
        'mcp_servers."my server".enabled=false',
        'sandbox_mode="read-only"',
    ):
        assert setting in args
    assert command["cwd"] == str(home)
    (start,) = sent(home, "thread/start")
    assert (start["sandbox"], start["environments"], start["model"]) == (
        "read-only",
        [],
        "gpt-test",
    )
    assert start["baseInstructions"].startswith("You are Buddy, the learner's personal tutor")
    names = {tool["name"] for tool in start["dynamicTools"]}
    assert {"Read", "Glob", "Grep", "Edit", "Write"} <= names
    assert {
        name.removeprefix(tutor_tools.PREFIX) for name in tutor_tools.tool_names(Chat.new(""))
    } <= (names)


async def test_a_declined_change_leaves_the_file_as_it_was(home):
    edit = {"file_path": "notes.md", "old_string": "softmax.", "new_string": "gone"}
    script(home, [[{"tool": "Edit", "args": edit}, {"say": "Okay."}]])
    tutor = make_tutor(home)
    try:
        chat = await finish(tutor, tutor.start("Change it").id, on_change=False)
    finally:
        await tutor.close()
    assert chat.messages[-1]["parts"][0]["state"] == "declined"
    assert (home / "notes.md").read_text() == "# Notes\n\nAttention: softmax.\n"
    tool_answer = next(entry for entry in answers(home) if "contentItems" in entry["result"])
    assert tool_answer["result"]["success"] is False
    assert "declined" in tool_answer["result"]["contentItems"][0]["text"]


async def test_whatever_codex_asks_to_run_or_change_itself_is_declined(home):
    script(
        home,
        [
            [
                {"request": "item/commandExecution/requestApproval", "params": {"command": "ls"}},
                {"request": "item/fileChange/requestApproval", "params": {}},
                {"request": "execCommandApproval", "params": {}},
                {"tool": "Read", "args": {"file_path": "/etc/hosts"}},
                {"say": "Fine."},
            ]
        ],
    )
    tutor = make_tutor(home)
    try:
        await finish(tutor, tutor.start("Try things").id)
    finally:
        await tutor.close()
    results = [entry["result"] for entry in answers(home)]
    assert results[:3] == [{"decision": "decline"}, {"decision": "decline"}, {"decision": "denied"}]
    assert results[3]["success"] is False
    assert "outside the folders" in results[3]["contentItems"][0]["text"]


async def test_study_tools_work_on_codex(home):
    note = {"skill": "Scaling", "verdict": "strong", "note": "Variance."}
    script(home, [[{"tool": "note_skill", "args": note}, {"say": "Noted."}]])
    tutor = make_tutor(home)
    try:
        chat = await finish(tutor, tutor.start("Because of the variance").id)
    finally:
        await tutor.close()
    step = {"kind": "step", "text": "Noted on your skill map: Scaling, strong"}
    assert chat.messages[-1]["parts"][0] == step
    assert '"skill": "Scaling"' in (home / ".deskmate" / "skills.jsonl").read_text()


async def test_an_interview_on_codex_says_its_transcript_aloud(home):
    say = "<say>Why divide q dot k by root d k?</say> Why divide $q \\cdot k$ by $\\sqrt{d_k}$?"
    script(home, [[{"say": say}]])
    tutor = make_tutor(home)
    mock = tutor.create_mock("concept", "attention", 30)
    try:
        chat = await finish(tutor, tutor.start_mock(mock.id, "real", listening=True).id)
    finally:
        await tutor.close()
    assert chat.messages[-1]["parts"] == [
        {
            "kind": "text",
            "text": "Why divide $q \\cdot k$ by $\\sqrt{d_k}$?",
            "spoken": "Why divide q dot k by root d k?",
            "spokenDone": True,
        }
    ]


async def test_a_codex_failure_is_explained(home, monkeypatch):
    script(home, [[{"fail": {"message": "", "codexErrorInfo": "unauthorized"}}]])
    tutor = make_tutor(home)
    try:
        chat = await finish(tutor, tutor.start("hi").id)
    finally:
        await tutor.close()
    assert chat.messages[-1]["state"] == "failed"
    assert "Codex is signed out. Run `codex login`" in chat.messages[-1]["error"]


async def test_stop_interrupts_codex(home):
    script(home, [[{"say": "Thinking"}, {"wait_for_interrupt": True}]])
    tutor = make_tutor(home)
    try:
        chat_id = tutor.start("Long one").id
        async for chat in tutor.follow(chat_id):
            if chat.messages[-1]["parts"]:
                await tutor.stop(chat_id)
        chat = tutor.chat(chat_id)
    finally:
        await tutor.close()
    assert chat.messages[-1]["state"] == "stopped"
    assert sent(home, "turn/interrupt") == [{"threadId": "aaaa-0", "turnId": "turn-0"}]


async def test_a_chat_carries_on_in_its_codex_thread_or_brings_itself_along(home):
    script(home, [[{"say": "One."}], [{"say": "Two."}]], threads=("aaaa-0",))
    tutor = make_tutor(home)
    try:
        chat = await finish(tutor, tutor.start("First").id)
        await tutor.close()  # as after a quiet while, or a restart
        # Codex keeps the thread, so the chat goes on in it.
        sessions = Path(codex_tutor.home()) / "sessions" / "2026" / "12" / "10"
        (sessions / "rollout-2026-12-10T10-00-00-aaaa-0.jsonl").write_text("")
        chat = await finish(tutor, tutor.send(chat.id, "Second").id)
    finally:
        await tutor.close()
    assert sent(home, "thread/resume")[0]["threadId"] == "aaaa-0"
    assert "<earlier_conversation>" not in sent(home, "turn/start")[1]["input"][0]["text"]
    assert chat.messages[-1]["parts"][0]["text"] == "Two."


async def test_a_chat_with_new_tools_goes_on_in_a_new_thread(home):
    """Codex gives a thread its tools only when it starts."""
    script(home, [[{"say": "One."}], [{"say": "Two."}]])
    tutor = make_tutor(home)
    try:
        chat = await finish(tutor, tutor.start("First").id)
        await tutor.close()
        sessions = Path(codex_tutor.home()) / "sessions" / "2026" / "12" / "10"
        (sessions / "rollout-2026-12-10T10-00-00-aaaa-0.jsonl").write_text("")
        chat.meta["tools"] = chat.meta["tools"][:-1]  # as from a version before the last tool
        tutor._store().save(chat)
        await finish(tutor, tutor.send(chat.id, "Second").id)
    finally:
        await tutor.close()
    assert sent(home, "thread/resume") == []
    assert "Learner: First" in sent(home, "turn/start")[1]["input"][0]["text"]


async def test_a_thread_codex_lost_is_rebuilt_from_the_chat(home):
    script(home, [[{"say": "One."}], [{"say": "Two."}]])
    tutor = make_tutor(home)
    try:
        chat = await finish(tutor, tutor.start("First").id)
        await tutor.close()
        sessions = Path(codex_tutor.home()) / "sessions" / "2026" / "12" / "10"
        (sessions / "rollout-2026-12-10T10-00-00-aaaa-0.jsonl").write_text("")
        await finish(tutor, tutor.send(chat.id, "Second").id)
    finally:
        await tutor.close()
    text = sent(home, "turn/start")[1]["input"][0]["text"]
    assert "<earlier_conversation>\nLearner: First\n\nBuddy: One.\n</earlier_conversation>" in text
    assert text.endswith("Second")


async def test_a_chat_moves_to_the_other_app_with_its_history(home):
    script(home, [[{"say": "From Codex."}]])
    config = load_config(home)
    tutor = make_tutor(home)
    chat = Chat.new("Earlier")
    chat.messages = [
        {"role": "learner", "text": "Explain RoPE", "at": "2026-12-10T10:00:00+00:00"},
        {
            "role": "tutor",
            "state": "done",
            "error": "",
            "parts": [{"kind": "text", "text": "Rot."}],
        },
    ]
    chat.session, chat.meta["app"] = "claude-session", "claude"
    tutor._store().save(chat)
    try:
        await finish(tutor, tutor.send(chat.id, "Go on").id)
    finally:
        await tutor.close()
    text = sent(home, "turn/start")[0]["input"][0]["text"]
    assert "Learner: Explain RoPE\n\nBuddy: Rot." in text
    assert sent(home, "thread/resume") == []
    assert tutor.chat(chat.id).meta["app"] == "codex"
    assert apps.chosen(config) == "codex"


def test_a_thread_is_found_only_by_its_own_id(home):
    sessions = Path(codex_tutor.home()) / "sessions" / "2026" / "12" / "10"
    (sessions / "rollout-2026-12-10T10-00-00-01a2-77.jsonl").write_text("")
    assert codex_tutor.has_thread("01a2-77")
    assert not codex_tutor.has_thread("01a2-78")
    assert not codex_tutor.has_thread("*")
    assert not codex_tutor.has_thread("")


@pytest.mark.parametrize("name", ["AGENTS.md", "CLAUDE.md"])
async def test_the_study_folder_s_rules_reach_codex(home, name):
    (home / name).write_text("# Rules\n\nAlways start with an example.\n")
    if name == "CLAUDE.md":
        (home / "AGENTS.md").write_text("  \n")  # an empty AGENTS.md doesn't hide the CLAUDE.md
    script(home, [[{"say": "Hi."}]])
    tutor = make_tutor(home)
    try:
        await finish(tutor, tutor.start("hi").id)
    finally:
        await tutor.close()
    (start,) = sent(home, "thread/start")
    assert start["baseInstructions"].endswith(
        f"\nThe study folder's {name}, with its teaching rules:\n# Rules\n\nAlways start with an "
        "example.\n"
    )
