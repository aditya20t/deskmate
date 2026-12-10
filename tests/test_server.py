import io
import json
import stat
import subprocess
from datetime import date

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from study_app import accounts, grading, paper_routes, papers, voice
from study_app.chats import Chat, ChatStore
from study_app.server import create_app

TODAY = date(2026, 12, 10)
HEADERS = {"X-Study-App": "1"}

CARDS = """# Deck

### C1 | math | first
Q: one?
A: 1
Box: 1 | Due: 2026-11-22

### C2 | nlp | second
Q: two?
A: 2
Box: 5 | Due: 2026-12-10

### C3 | nlp | later
Q: three?
A: 3
Box: 1 | Due: 2027-01-04 (held)
"""

PLAN = """# Plan

## DSA

### Week 1

- [x] W1-D1 Hashing: warm-up
- [ ] W1-D2 Two pointers: pairs [02, 09]
- [ ] W1-D3 Stack: brackets
"""

CONFIG = """
[deck]
file = "cards.md"

[[lanes]]
id = "dsa"
name = "DSA"
file = "plan.md"
section = "DSA"
resources = "links.json"
library = "books/Module_{ref}_*.pdf"

[[lanes]]
id = "locked"
name = "Locked"
file = "plan.md"
section = "DSA"
read_only = true
note = "Ticked elsewhere"

[[phases]]
name = "Cycle 1"
start = 2026-11-28
end = 2026-12-13
"""


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".study-app").mkdir()
    (tmp_path / ".study-app" / "config.toml").write_text(CONFIG)
    (tmp_path / "cards.md").write_text(CARDS)
    (tmp_path / "plan.md").write_text(PLAN)
    (tmp_path / "books").mkdir()
    (tmp_path / "books" / "Module_02_Arrays.pdf").write_bytes(b"%PDF-1.4")
    link = {"title": "Video", "url": "https://example.com/v", "minutes": 9}
    (tmp_path / "links.json").write_text(json.dumps({"W1-D2": {"watch": [link]}}))
    return tmp_path


@pytest.fixture
def client(home):
    app = create_app(home, today=lambda: TODAY)
    return TestClient(app, base_url="http://127.0.0.1", headers=HEADERS)


def test_today_shows_reviews_phase_and_next_item(client):
    data = client.get("/api/today").json()
    assert data["phase"] == {"name": "Cycle 1", "daysLeft": 3}
    assert data["reviews"] == {
        "due": 2,
        "total": 3,
        "oldestDays": 18,
        "nextDue": "2027-01-04",
        "problems": [],
    }
    lane = data["lanes"][0]
    assert (lane["done"], lane["total"]) == (1, 3)
    assert lane["group"] == {"name": "Week 1", "done": 1, "total": 3}
    assert lane["next"]["title"] == "Two pointers"
    assert lane["next"]["modules"] == ["02"]
    assert lane["next"]["watch"][0]["minutes"] == 9


def test_rating_a_card_updates_only_its_schedule(client, home):
    cards = client.get("/api/review").json()["cards"]
    assert [card["id"] for card in cards] == ["C1", "C2"]
    assert (cards[0]["ifMissed"], cards[0]["ifRight"]) == (1, 3)
    assert cards[1]["ifRight"] is None

    seen = cards[0]["schedule"]
    assert client.post("/api/review/C1", json={"seen": seen, "correct": True}).status_code == 200
    expected = CARDS.replace("Box: 1 | Due: 2026-11-22", "Box: 2 | Due: 2026-12-13")
    assert (home / "cards.md").read_text() == expected
    assert client.get("/api/review").json()["due"] == 1


def test_a_stale_or_repeated_rating_is_refused(client, home):
    seen = "Box: 1 | Due: 2026-11-22"
    client.post("/api/review/C1", json={"seen": seen, "correct": True})
    before = (home / "cards.md").read_text()
    again = client.post("/api/review/C1", json={"seen": seen, "correct": True})
    assert again.status_code == 409
    held = client.post(
        "/api/review/C3", json={"seen": "Box: 1 | Due: 2027-01-04 (held)", "correct": True}
    )
    assert held.status_code == 409
    assert (home / "cards.md").read_text() == before


def test_undo_walks_back_through_ratings(client, home):
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "correct": False})
    client.post("/api/review/C2", json={"seen": "Box: 5 | Due: 2026-12-10", "correct": True})
    assert "Box: retired" in (home / "cards.md").read_text()
    assert client.post("/api/review/undo").json() == {"card": "C2"}
    assert client.post("/api/review/undo").json() == {"card": "C1"}
    assert (home / "cards.md").read_text() == CARDS
    assert client.post("/api/review/undo").status_code == 409


def test_undo_leaves_a_card_that_changed_since(client, home):
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "correct": True})
    edited = (home / "cards.md").read_text().replace("2026-12-13", "2026-12-20")
    (home / "cards.md").write_text(edited)
    assert client.post("/api/review/undo").status_code == 409
    assert (home / "cards.md").read_text() == edited


def test_saving_keeps_file_permissions_and_symlinks(client, home):
    real = home / "real.md"
    (home / "cards.md").rename(real)
    (home / "cards.md").symlink_to(real)
    real.chmod(0o640)
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "correct": True})
    assert (home / "cards.md").is_symlink()
    assert stat.S_IMODE(real.stat().st_mode) == 0o640
    assert "Box: 2 | Due: 2026-12-13" in real.read_text()


def test_ticking_an_item_moves_to_the_next(client, home):
    key = client.get("/api/today").json()["lanes"][0]["next"]["key"]
    lane = client.post(f"/api/lanes/dsa/items/{key}", json={"done": True}).json()
    assert lane["next"]["title"] == "Stack"
    assert (home / "plan.md").read_text() == PLAN.replace("- [ ] W1-D2", "- [x] W1-D2")
    client.post(f"/api/lanes/dsa/items/{key}", json={"done": False})
    assert (home / "plan.md").read_text() == PLAN


def test_read_only_lanes_are_never_written(client, home):
    key = client.get("/api/today").json()["lanes"][1]["next"]["key"]
    assert client.post(f"/api/lanes/locked/items/{key}", json={"done": True}).status_code == 403
    assert (home / "plan.md").read_text() == PLAN


def test_library_serves_only_configured_modules(client):
    found = client.get("/api/lanes/dsa/library/02")
    assert found.headers["content-type"] == "application/pdf"
    assert found.headers["content-disposition"].startswith("inline")
    for ref in ("09", "*", "..%2F..%2F.study-app%2Fconfig"):
        assert client.get(f"/api/lanes/dsa/library/{ref}").status_code == 404


def test_other_sites_cannot_reach_or_change_anything(home):
    app = create_app(home, today=lambda: TODAY)
    plain = TestClient(app, base_url="http://127.0.0.1")
    body = {"seen": "Box: 1 | Due: 2026-11-22", "correct": True}
    assert plain.post("/api/review/C1", json=body).status_code == 403
    assert TestClient(app, base_url="http://evil.example").get("/api/today").status_code == 400
    assert (home / "cards.md").read_text() == CARDS


def test_a_missing_file_is_explained_not_hidden(client, home):
    (home / "plan.md").unlink()
    (home / "cards.md").unlink()
    data = client.get("/api/today").json()
    assert "File not found" in data["reviews"]["problems"][0]
    assert "File not found" in data["lanes"][0]["problem"]


def test_config_mistakes_are_reported(client, home):
    (home / ".study-app" / "config.toml").write_text('[deck]\nfile = "cards.md"\nintervals = []\n')
    response = client.get("/api/today")
    assert response.status_code == 500
    assert "intervals" in response.json()["detail"]


@pytest.mark.parametrize(
    ("tool", "stdout", "code", "state"),
    [
        (0, '{"loggedIn": true, "email": "a@example.com"}', 0, "ready"),
        (0, '{"loggedIn": false}', 1, "signed_out"),
        (0, "unexpected", 0, "signed_out"),
        (1, "Logged in", 0, "ready"),
        (1, "Not logged in", 1, "signed_out"),
    ],
)
def test_account_state_never_includes_the_tool_output(monkeypatch, tool, stdout, code, state):
    monkeypatch.setattr(accounts.shutil, "which", lambda name: f"/bin/{name}")
    result = subprocess.CompletedProcess([], code, stdout=stdout, stderr="")
    monkeypatch.setattr(accounts.subprocess, "run", lambda *a, **k: result)
    account = accounts.check(accounts.TOOLS[tool])
    assert account.state == state
    assert "example.com" not in repr(account)


def test_missing_tool_gets_an_install_link(monkeypatch):
    monkeypatch.setattr(accounts.shutil, "which", lambda name: None)
    account = accounts.check(accounts.TOOLS[0])
    assert account.state == "missing"
    assert account.url.startswith("https://")


def test_a_rating_keeps_the_typed_answer(client, home):
    body = {"seen": "Box: 1 | Due: 2026-11-22", "correct": False, "answer": " about 1 "}
    client.post("/api/review/C1", json=body)
    entry = json.loads((home / ".study-app" / "reviews.jsonl").read_text().splitlines()[-1])
    assert (entry["card"], entry["result"], entry["answer"]) == ("C1", "missed", "about 1")


def test_checking_an_answer_compares_it_with_the_card(client, monkeypatch):
    seen = {}

    async def check(config, question, reference, answer):
        seen.update(question=question, reference=reference, answer=answer)
        return {"verdict": "right", "feedback": "Yes."}

    monkeypatch.setattr(grading, "check", check)
    response = client.post("/api/review/C1/check", json={"answer": "one"})
    assert response.json() == {"verdict": "right", "feedback": "Yes."}
    assert seen == {"question": "one?", "reference": "1", "answer": "one"}
    assert client.post("/api/review/C9/check", json={"answer": "x"}).status_code == 404
    assert client.post("/api/review/C1/check", json={"answer": "  "}).status_code == 422


def test_a_failed_check_is_reported(client, monkeypatch):
    async def check(*_):
        raise grading.GradingError("The tutor couldn't check that answer.")

    monkeypatch.setattr(grading, "check", check)
    response = client.post("/api/review/C1/check", json={"answer": "one"})
    assert (response.status_code, response.json()["detail"]) == (
        502,
        "The tutor couldn't check that answer.",
    )


def _save_chat(home, title, kind="chat", meta=None, messages=()):
    chat = Chat.new(title, kind, meta)
    chat.messages = list(messages)
    ChatStore(home / ".study-app" / "chats").save(chat)
    return chat


def test_today_lists_open_mocks_and_cards_added_today(client, home):
    ready = _save_chat(
        home, "Attention", "mock", {"type": "concept", "minutes": 30, "state": "ready"}
    )
    _save_chat(home, "Old", "mock", {"type": "coding", "minutes": 15, "state": "done"})
    cards = [
        {"id": "C4", "removed": False},
        {"id": "C5", "removed": True},
    ]
    added = {
        "role": "tutor",
        "state": "done",
        "parts": [{"kind": "cards", "at": f"{TODAY}T09:00:00+00:00", "cards": cards}],
    }
    earlier = {
        "role": "tutor",
        "state": "done",
        "parts": [{"kind": "cards", "at": "2026-12-01T09:00:00+00:00", "cards": cards}],
    }
    _save_chat(home, "Chat", messages=[added, earlier])
    data = client.get("/api/today").json()
    assert data["mocks"] == [
        {
            "id": ready.id,
            "title": "Attention",
            "type": "concept",
            "focus": None,
            "minutes": 30,
            "state": "ready",
        }
    ]
    assert data["newCards"] == 1
    assert data["folder"] == home.name


def test_progress_counts_each_kind_of_study(client, home):
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "correct": True})
    client.post("/api/review/C2", json={"seen": "Box: 5 | Due: 2026-12-10", "correct": False})
    client.post("/api/review/undo")
    learner = {"role": "learner", "text": "hi", "at": f"{TODAY}T10:00:00+05:30"}
    _save_chat(home, "Chat", messages=[learner, learner])
    _save_chat(
        home,
        "Mock",
        "mock",
        {"type": "design", "state": "done", "finished": "2026-12-09T10:00:00+05:30", "score": 7},
        [{**learner, "at": "2026-12-09T10:00:00+05:30"}],
    )
    data = client.get("/api/progress").json()
    days = {day["date"]: day for day in data["days"]}
    assert data["today"] == "2026-12-10"
    assert len(data["days"]) == 25 * 7 + 4  # whole weeks from a Monday, then Monday to Thursday
    assert data["days"][0]["date"] == "2026-06-15"
    assert days["2026-12-10"] == {
        "date": "2026-12-10",
        "reviews": 1,
        "tutor": 2,
        "mocks": 0,
        "notes": 0,
    }
    assert days["2026-12-09"]["mocks"] == 1
    assert (data["reviews"]["right30"], data["reviews"]["missed30"]) == (1, 0)
    assert data["mocks"] == [
        {
            "id": data["mocks"][0]["id"],
            "title": "Mock",
            "type": "design",
            "date": "2026-12-09",
            "score": 7,
        }
    ]
    assert data["lanes"][0] == {"name": "DSA", "done": 1, "total": 3}


def test_progress_reads_journal_notes_and_daily_logs(client, home):
    config = home / ".study-app" / "config.toml"
    config.write_text(CONFIG + '\n[activity]\njournal = "journal"\nlogs = ["prep/LOG.md"]\n')
    (home / "journal").mkdir()
    (home / "journal" / "2026-12-08-attention.md").write_text("# notes")
    (home / "journal" / "readme.md").write_text("# not a session")
    (home / "prep").mkdir()
    (home / "prep" / "LOG.md").write_text(
        "# Log\n\n| Date | Did |\n|---|---|\n| 2026-12-07 | arrays |\n| 2026-12-08 | stacks |\n"
        "\n| Date | Other table |\n|---|---|\n| 2026-12-09 | ignored |\n"
    )
    data = client.get("/api/progress").json()
    days = {day["date"]: day for day in data["days"]}
    assert data["logs"] == ["prep"]
    assert days["2026-12-08"]["notes"] == 1
    assert (days["2026-12-07"]["prep"], days["2026-12-08"]["prep"]) == (1, 1)
    assert "prep" not in days["2026-12-09"]


def test_coding_stats_are_empty_without_profiles(client):
    assert client.get("/api/progress/coding").json() == {"profiles": []}


def test_voice_problems_are_explained(client, monkeypatch):
    def transcribe(audio, hint):
        assert hint == "what is attention"
        raise voice.VoiceError("I didn't hear anything.")

    monkeypatch.setattr(voice, "transcribe", transcribe)
    response = client.post("/api/voice?hint=what is attention", content=b"RIFF")
    assert (response.status_code, response.json()["detail"]) == (422, "I didn't hear anything.")
    too_long = client.post("/api/voice", content=b"0" * (25 * 1024 * 1024 + 1))
    assert too_long.status_code == 413


def test_unknown_api_paths_are_not_found(client):
    assert client.get("/api/nothing/here").status_code == 404
    assert client.get("/api/version").json().keys() == {"running", "installed"}


def _blank_pdf() -> bytes:
    document = pdfium.PdfDocument.new()
    document.new_page(612, 792)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def test_a_paper_a_site_refuses_can_be_saved_in_the_browser_and_uploaded(client, monkeypatch):
    def refuse(url, **_):
        raise papers.PaperError(papers._status_message("OpenReview", 403), status=403)

    monkeypatch.setattr(papers, "_http_get", refuse)
    link = "https://openreview.net/forum?id=YicbFdNTTy"
    response = client.post("/api/papers", json={"source": link})
    assert response.status_code == 422
    assert response.json() == {
        "detail": "OpenReview would not let Study App download this (error 403). "
        "Open the PDF in your browser, save it, and upload it here.",
        "saveFrom": "https://openreview.net/pdf?id=YicbFdNTTy",
    }
    response = client.post(
        "/api/papers/upload",
        params={"filename": "vit.pdf", "source": link},
        content=_blank_pdf(),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 200
    assert (response.json()["slug"], response.json()["pageUrl"]) == ("openreview-YicbFdNTTy", link)
    # The link now opens the saved copy.
    assert (
        client.post("/api/papers", json={"source": link}).json()["slug"] == "openreview-YicbFdNTTy"
    )


def test_other_paper_problems_are_plain_messages(client):
    response = client.post("/api/papers", json={"source": "not a link"})
    assert response.status_code == 422
    assert set(response.json()) == {"detail"}


def test_paper_lists_are_kept_and_used_when_the_site_is_busy(client, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(paper_routes.time, "time", lambda: clock[0])
    calls = []

    def trending(limit):
        calls.append(limit)
        if len(calls) > 1:
            raise papers.PaperError("arXiv is getting too many requests right now (error 429).")
        return [{"id": "2612.00001", "title": "Fresh"}]

    monkeypatch.setattr(papers, "trending", trending)
    assert client.get("/api/papers/trending").json()[0]["title"] == "Fresh"
    assert client.get("/api/papers/trending").json()[0]["title"] == "Fresh"
    assert len(calls) == 1  # kept, not asked again
    clock[0] += 2 * 60 * 60
    assert client.get("/api/papers/trending").json()[0]["title"] == "Fresh"
    assert len(calls) == 2  # asked again; busy, so the last list stands in


def test_paper_lists_outlive_a_restart(home, monkeypatch):
    calls = []

    def trending(limit):
        calls.append(limit)
        return [{"id": "2612.00001", "title": "Kept"}]

    monkeypatch.setattr(papers, "trending", trending)
    for _ in range(2):  # the second app is a restart
        app = TestClient(create_app(home, today=lambda: TODAY), base_url="http://127.0.0.1")
        assert app.get("/api/papers/trending").json()[0]["title"] == "Kept"
    assert len(calls) == 1
    kept = home / ".study-app" / "cache" / "papers-trending.json"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600


def test_a_search_is_kept_and_a_busy_site_says_so(client, monkeypatch):
    calls = []

    def search(query, limit, *, recent=False):
        calls.append(query)
        if query == "busy":
            raise papers.PaperError("arXiv is getting too many requests right now (error 429).")
        return [{"id": "2612.00002", "title": query}]

    monkeypatch.setattr(papers, "search", search)
    assert client.get("/api/papers/search", params={"q": " RAG  calibration "}).status_code == 200
    assert client.get("/api/papers/search", params={"q": "rag calibration"}).status_code == 200
    assert calls == ["RAG calibration"]
    response = client.get("/api/papers/search", params={"q": "busy"})
    assert response.status_code == 422
    assert "too many requests" in response.json()["detail"]


def test_a_paper_continues_the_newest_chat_it_was_read_in(client, home):
    slug = client.post(
        "/api/papers/upload",
        params={"filename": "gqa.pdf"},
        content=_blank_pdf(),
        headers={"Content-Type": "application/octet-stream"},
    ).json()["slug"]
    assert client.get("/api/papers").json()[0]["chat"] is None
    session = _save_chat(home, "GQA", "paper", {"paper": slug, "title": "GQA"})
    assert client.get("/api/papers").json()[0]["chat"] == session.id
    saved = {"kind": "paper", "slug": slug, "title": "GQA", "authors": [], "published": ""}
    reply = {"role": "tutor", "state": "done", "error": "", "parts": [saved]}
    later = _save_chat(home, "KV cache", messages=[{"role": "learner", "text": "hi"}, reply])
    later.updated = "2099-01-01T00:00:00+00:00"  # newer than the paper session
    ChatStore(home / ".study-app" / "chats").save(later)
    assert client.get("/api/papers").json()[0]["chat"] == later.id
