"""Copying the learner's own Claude Code chats from the study folder."""

import json
from types import SimpleNamespace

import pytest

from study_app import claude_history
from study_app.chats import ChatStore

SESSION = "1b2c3d4e-0000-4000-8000-00000000abcd"


def entry(kind: str, content, uuid: str, **extra) -> dict:
    return {
        "type": kind,
        "uuid": uuid,
        "timestamp": f"2026-12-0{len(uuid) % 9 + 1}T10:00:00Z",
        "entrypoint": "cli",
        "message": {"role": kind, "content": content},
        **extra,
    }


TRANSCRIPT = [
    {"type": "summary", "summary": "ignored"},
    entry(
        "user",
        "<system-reminder>context</system-reminder>Help me plan the week",
        "u1",
    ),
    entry(
        "assistant",
        [
            {"type": "text", "text": "Let's look at your plan."},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "/s/plan.md"}},
        ],
        "a1",
    ),
    entry("user", [{"type": "tool_result", "content": "file text"}], "u2"),
    entry(
        "assistant",
        [
            {"type": "tool_use", "name": "Edit", "input": {"file_path": "/s/plan.md"}},
            {"type": "tool_use", "name": "Edit", "input": {"file_path": "/s/plan.md"}},
            {"type": "text", "text": "Done: arrays first."},
        ],
        "a2",
    ),
    entry("assistant", [{"type": "text", "text": "Done: arrays first."}], "a2"),
    entry("user", "side question", "u3", isSidechain=True),
    entry("user", "Caveat: meta", "u4", isMeta=True),
    entry(
        "user",
        "<command-name>/review</command-name><command-args> nlp </command-args>",
        "u5",
    ),
    entry("user", "<bash-input>ls</bash-input>", "u6"),
    entry("user", "[Request interrupted by user]", "u7"),
    entry("user", [{"type": "text", "text": "Thanks"}, {"type": "image"}], "u8"),
]


@pytest.fixture
def claude_home(tmp_path, monkeypatch):
    home = tmp_path / "claude"
    project = home / "projects" / "-study"
    project.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    return project


def write(project, session: str, entries: list[dict]) -> None:
    text = "\n".join(json.dumps(item) for item in entries) + "\n"
    (project / f"{session}.jsonl").write_text(text)


def test_keeps_only_what_was_said(claude_home):
    write(claude_home, SESSION, TRANSCRIPT)
    messages = claude_history.read_transcript(claude_home / f"{SESSION}.jsonl")
    assert [m.get("text") for m in messages if m["role"] == "learner"] == [
        "Help me plan the week",
        "/review nlp",
        "Thanks\n\n[image]",
    ]
    tutor = messages[1]
    assert tutor["parts"] == [
        {"kind": "text", "text": "Let's look at your plan."},
        {"kind": "step", "text": "Changed plan.md"},
        {"kind": "text", "text": "Done: arrays first."},
    ]
    assert len(messages) == 3 + 1


def test_skips_the_apps_own_sessions(claude_home):
    write(claude_home, SESSION, [entry("user", "hi", "u1", entrypoint="sdk-py")])
    assert claude_history.read_transcript(claude_home / f"{SESSION}.jsonl") is None


def test_sync_copies_once_and_respects_deletes(claude_home, tmp_path, monkeypatch):
    write(claude_home, SESSION, TRANSCRIPT)
    info = SimpleNamespace(session_id=SESSION, custom_title="", summary="Weekly plan")
    calls = []

    def sessions(directory, include_worktrees):
        calls.append((directory, include_worktrees))
        return [info]

    monkeypatch.setattr(claude_history, "list_sessions", sessions)
    store = ChatStore(tmp_path / "chats")
    claude_history.sync(tmp_path / "study", store)
    assert calls == [(str(tmp_path / "study"), False)]
    [chat] = store.list()
    assert chat.id == SESSION.replace("-", "")
    assert (chat.kind, chat.title, chat.read_only) == ("imported", "Weekly plan", True)
    assert chat.updated.startswith("2026-12-0")


def test_the_chat_is_dated_by_its_last_message(claude_home, tmp_path, monkeypatch):
    said = entry("user", "Plan my week", "u1", timestamp="2026-11-20T04:30:00Z")
    replied = entry("assistant", [{"type": "text", "text": "Sure."}], "a1")
    write(claude_home, SESSION, [said, replied])
    info = SimpleNamespace(session_id=SESSION, custom_title="Week", summary="")
    monkeypatch.setattr(claude_history, "list_sessions", lambda **_: [info])
    store = ChatStore(tmp_path / "chats")
    claude_history.sync(tmp_path, store)
    [chat] = store.list()
    assert chat.updated == claude_history._local("2026-11-20T04:30:00Z")
    assert chat.title == "Week"

    chat.title = "Renamed by hand"
    store.save(chat)
    claude_history.sync(tmp_path / "study", store)
    assert store.load(chat.id).title == "Renamed by hand"  # unchanged file, not copied again

    write(claude_home, SESSION, [*TRANSCRIPT, entry("user", "One more thing", "u9")])
    claude_history.sync(tmp_path / "study", store)
    assert store.load(chat.id).messages[-1]["text"] == "One more thing"

    chat = store.load(chat.id)
    chat.meta["deleted"] = True
    chat.messages = []
    store.save(chat)
    write(claude_home, SESSION, [*TRANSCRIPT, entry("user", "And another", "u10")])
    claude_history.sync(tmp_path / "study", store)
    assert store.list() == []


def test_a_session_without_a_transcript_is_skipped(claude_home, tmp_path, monkeypatch):
    info = SimpleNamespace(session_id="missing", custom_title="", summary="")
    monkeypatch.setattr(claude_history, "list_sessions", lambda **_: [info])
    store = ChatStore(tmp_path / "chats")
    claude_history.sync(tmp_path, store)
    assert store.list() == []
