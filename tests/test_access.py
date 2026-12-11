from pathlib import Path

import pytest

from study_app.access import Access, describe_change
from study_app.config import load_config


@pytest.fixture
def access(tmp_path) -> Access:
    study = tmp_path / "study"
    (study / ".claude" / "memory").mkdir(parents=True)
    (study / ".claude" / "memory" / "profile.md").write_text("Learns by deriving.\n")
    (study / ".study-app").mkdir()
    (study / "notes.md").write_text("one\ntwo\nthree\n")
    other = tmp_path / "other"
    other.mkdir()
    for name in ("plan.md", "locked.md", "log.md", "secret.md", "cards.md", "me.md"):
        (other / name).write_text("- [ ] item\n")
    (study / ".study-app" / "config.toml").write_text(
        """
[deck]
file = "../other/cards.md"

[tutor]
also_read = ["../other/log.md"]
about_me = ["../other/me.md", ".claude/memory/profile.md"]

[[lanes]]
id = "a"
name = "A"
file = "../other/plan.md"

[[lanes]]
id = "b"
name = "B"
file = "../other/locked.md"
read_only = true
"""
    )
    return Access.from_config(load_config(study))


@pytest.mark.parametrize(
    ("tool", "values", "decision"),
    [
        ("Read", {"file_path": "notes.md"}, "allow"),
        ("Read", {"file_path": "../other/log.md"}, "allow"),
        ("Read", {"file_path": "../other/locked.md"}, "allow"),
        ("Read", {"file_path": "../other/secret.md"}, "deny"),
        ("Read", {"file_path": "/etc/hosts"}, "deny"),
        ("Grep", {"pattern": "x", "path": ".."}, "deny"),
        ("Glob", {"pattern": "**/*.md"}, "allow"),
        ("Glob", {"pattern": "../**/*.md"}, "deny"),
        ("Glob", {"pattern": "/Users/**"}, "deny"),
        ("WebSearch", {"query": "rope"}, "allow"),
        ("Edit", {"file_path": "notes.md"}, "ask"),
        ("Write", {"file_path": "journal/2026-12-10.md"}, "ask"),
        ("Edit", {"file_path": "../other/plan.md"}, "ask"),
        ("Edit", {"file_path": "../other/cards.md"}, "ask"),
        ("Edit", {"file_path": "../other/locked.md"}, "deny"),
        ("Edit", {"file_path": "../other/log.md"}, "deny"),
        ("Write", {"file_path": ".claude/settings.json"}, "deny"),
        # The learner's notes about themselves: readable, and changed only with their approval.
        ("Read", {"file_path": "../other/me.md"}, "allow"),
        ("Edit", {"file_path": "../other/me.md"}, "ask"),
        ("Edit", {"file_path": ".claude/memory/profile.md"}, "ask"),
        ("Write", {"file_path": ".claude/memory/other.md"}, "deny"),
        ("Write", {"file_path": ".study-app/config.toml"}, "deny"),
        ("Edit", {"file_path": ".study-app/reviews.jsonl"}, "deny"),
        ("Read", {"file_path": ".study-app/chats/x.json"}, "allow"),
        ("mcp__study__add_cards", {"cards": []}, "allow"),
        ("mcp__other__tool", {}, "deny"),
        ("Bash", {"command": "ls"}, "deny"),
        ("WebFetch", {"url": "https://example.com"}, "deny"),
    ],
)
def test_decide(access, tool, values, decision):
    assert access.decide(tool, values)[0] == decision


def test_a_refusal_says_why(access):
    assert access.decide("Write", {"file_path": ".claude/memory/other.md"})[1] == (
        "Study App never changes files in a .git or .claude folder."
    )
    assert access.decide("Edit", {"file_path": "../other/log.md"})[1] == (
        "The learner's settings keep that file read-only."
    )


def test_links_cannot_reach_outside(access, tmp_path):
    (access.folder / "escape.md").symlink_to(tmp_path / "other" / "secret.md")
    assert access.decide("Read", {"file_path": "escape.md"})[0] == "deny"
    assert access.decide("Write", {"file_path": "escape.md"})[0] == "deny"


def test_describes_an_edit_as_a_diff(access):
    path = access.folder / "notes.md"
    lines = describe_change(path, "Edit", {"old_string": "two", "new_string": "2"})
    assert {"kind": "removed", "text": "two"} in lines
    assert {"kind": "added", "text": "2"} in lines
    assert {"kind": "same", "text": "one"} in lines


def test_describes_a_new_file(access):
    lines = describe_change(Path(access.folder / "new.md"), "Write", {"content": "a\nb"})
    assert lines == [{"kind": "added", "text": "a"}, {"kind": "added", "text": "b"}]
