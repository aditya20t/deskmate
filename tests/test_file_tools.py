"""The file tools a tutor app with no file access of its own (Codex) works through."""

from typing import Any

import pytest

from deskmate import file_tools
from deskmate.access import Access
from deskmate.config import load_config


class Host:
    def __init__(self, access: Access, allow: bool = True) -> None:
        self.access = access
        self.allow = allow
        self.asked: list[tuple[str, dict[str, Any]]] = []

    async def ask(self, tool: str, values: dict[str, Any]) -> bool:
        self.asked.append((tool, values))
        return self.allow


@pytest.fixture
def home(tmp_path):
    study = tmp_path / "study"
    (study / ".deskmate").mkdir(parents=True)
    (study / ".deskmate" / "config.toml").write_text(
        '[deck]\nfile = "cards.md"\n\n[[lanes]]\nid = "p"\nname = "Plan"\nfile = "../plan.md"\n'
        "read_only = true\n"
    )
    (study / "cards.md").write_text("# Deck\n")
    (study / "notes").mkdir()
    (study / "notes" / "attention.md").write_text("Attention\nsoftmax(QK^T/sqrt(d))V\nheads\n")
    (study / "notes" / "rope.md").write_text("RoPE rotates pairs.\n")
    (study / ".git").mkdir()
    (study / ".git" / "config").write_text("softmax in git\n")
    (tmp_path / "plan.md").write_text("- [ ] P1 Attention\n")
    (tmp_path / "secret.md").write_text("softmax secret\n")
    return study


def host(home, allow: bool = True) -> Host:
    return Host(Access.from_config(load_config(home)), allow)


async def call(home_host: Host, name: str, **values: Any) -> tuple[str, bool]:
    content, worked = await file_tools.call(home_host, name, values)
    return content[0].get("text") or content[0].get("imageUrl", ""), worked


async def test_reads_with_line_numbers_and_pages_long_files(home):
    text, worked = await call(host(home), "Read", file_path="notes/attention.md")
    assert worked and text == "     1\tAttention\n     2\tsoftmax(QK^T/sqrt(d))V\n     3\theads"
    text, _ = await call(host(home), "Read", file_path="notes/attention.md", offset=2, limit=1)
    assert text == "     2\tsoftmax(QK^T/sqrt(d))V\n(Lines 2 to 2 of 3. Read on with offset 3.)"
    text, worked = await call(host(home), "Read", file_path=str(home.parent / "plan.md"))
    assert worked and "P1 Attention" in text


async def test_reads_only_what_the_learner_shared(home):
    text, worked = await call(host(home), "Read", file_path="../secret.md")
    assert (worked, text) == (False, "That is outside the folders the learner shared with you.")
    text, worked = await call(host(home), "Read", file_path="notes")
    assert not worked and "Glob" in text
    text, worked = await call(host(home), "Read", file_path="missing.md")
    assert (worked, text) == (False, "There is no file at missing.md.")


async def test_shows_an_image_and_points_a_pdf_to_its_text(home):
    (home / "figure.png").write_bytes(b"\x89PNG\r\n")
    text, worked = await call(host(home), "Read", file_path="figure.png")
    assert worked and text.startswith("data:image/png;base64,")
    (home / "paper.pdf").write_bytes(b"%PDF-1.7")
    text, worked = await call(host(home), "Read", file_path="paper.pdf")
    assert not worked and "paper.md" in text


async def test_finds_files_and_text_but_never_in_git_or_outside(home):
    text, worked = await call(host(home), "Glob", pattern="**/*.md")
    assert worked and set(text.splitlines()) == {"cards.md", "notes/attention.md", "notes/rope.md"}
    text, worked = await call(host(home), "Glob", pattern="../*.md")
    assert not worked
    text, worked = await call(host(home), "Grep", pattern="SOFTMAX", ignore_case=True)
    assert worked and text == "notes/attention.md:2: softmax(QK^T/sqrt(d))V"
    text, _ = await call(host(home), "Grep", pattern="rot", glob="*.md")
    assert text == "notes/rope.md:1: RoPE rotates pairs."
    text, worked = await call(host(home), "Grep", pattern="(")
    assert not worked and "regular expression" in text


async def test_an_edit_is_approved_first_and_must_match_once(home):
    learner = host(home)
    text, worked = await call(
        learner, "Edit", file_path="notes/rope.md", old_string="pairs", new_string="pairs of dims"
    )
    assert (worked, text) == (True, "Changed notes/rope.md.")
    assert (home / "notes" / "rope.md").read_text() == "RoPE rotates pairs of dims.\n"
    assert learner.asked[0][0] == "Edit"
    text, worked = await call(
        learner, "Edit", file_path="notes/rope.md", old_string="x", new_string="y"
    )
    assert not worked and "isn't in the file" in text
    (home / "twice.md").write_text("a a\n")
    text, worked = await call(learner, "Edit", file_path="twice.md", old_string="a", new_string="b")
    assert not worked and "2 times" in text
    text, worked = await call(
        learner, "Edit", file_path="twice.md", old_string="a", new_string="b", replace_all=True
    )
    assert worked and (home / "twice.md").read_text() == "b b\n"
    assert len(learner.asked) == 2  # nothing is asked for a change that can't be made


async def test_a_declined_or_refused_change_writes_nothing(home):
    text, worked = await call(host(home, allow=False), "Write", file_path="new.md", content="hi")
    assert (worked, text) == (False, "The learner declined this change.")
    assert not (home / "new.md").exists()
    for path in (".git/config", str(home.parent / "plan.md"), "../elsewhere.md"):
        text, worked = await call(host(home), "Write", file_path=path, content="x")
        assert not worked, path
    assert (home / ".git" / "config").read_text() == "softmax in git\n"


async def test_writes_a_new_file_in_a_new_folder(home):
    text, worked = await call(
        host(home), "Write", file_path="journal/2026-12-11.md", content="Day\n"
    )
    assert (worked, text) == (True, "Saved journal/2026-12-11.md.")
    assert (home / "journal" / "2026-12-11.md").read_text() == "Day\n"
