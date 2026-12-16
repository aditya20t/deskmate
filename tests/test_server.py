import io
import json
import stat
import subprocess
from datetime import date, datetime, timedelta

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from deskmate import (
    accounts,
    apps,
    days,
    grading,
    paper_routes,
    papers,
    profiles,
    reviews,
    server,
    speech,
    voice,
)
from deskmate.chats import Chat, ChatStore
from deskmate.config import load_config
from deskmate.server import create_app
from deskmate.tutor_prompt import study_snapshot

TODAY = date(2026, 12, 10)
HEADERS = {"X-Deskmate": "1"}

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
    (tmp_path / ".deskmate").mkdir()
    (tmp_path / ".deskmate" / "config.toml").write_text(CONFIG)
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
        "waiting": 0,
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
    waits = cards[0]["waits"]
    assert waits["missed"] == 1
    assert waits["missed"] <= waits["partly"] < waits["right"]
    assert cards[1]["waits"]["right"] > waits["right"]  # box 5 was known for longer than box 1

    seen = cards[0]["schedule"]
    assert client.post("/api/review/C1", json={"seen": seen, "grade": "right"}).status_code == 200
    due = TODAY + timedelta(days=waits["right"])
    expected = CARDS.replace("Box: 1 | Due: 2026-11-22", f"Due: {due.isoformat()}")
    assert (home / "cards.md").read_text() == expected
    assert client.get("/api/review").json()["due"] == 1


def test_each_rating_starts_from_the_memory_the_last_one_left(client, home):
    card = client.get("/api/review").json()["cards"][0]
    client.post("/api/review/C1", json={"seen": card["schedule"], "grade": "right"})
    entry = json.loads((home / ".deskmate" / "reviews.jsonl").read_text().splitlines()[-1])
    assert entry["memory"]["stability"] > 0
    assert entry["at"].startswith(TODAY.isoformat())
    due = TODAY + timedelta(days=card["waits"]["right"])
    later = TestClient(
        create_app(home, today=lambda: due), base_url="http://127.0.0.1", headers=HEADERS
    )
    again = next(c for c in later.get("/api/review").json()["cards"] if c["id"] == "C1")
    assert again["waits"]["right"] > card["waits"]["right"]
    assert again["lastTime"] is None  # it was right


def test_a_card_waits_for_the_plan_item_that_teaches_it(home):
    waiting = "\n### C4 | dsa | stacks\nQ: four?\nA: 4\nDue: after W1-D3\n"
    (home / "cards.md").write_text(CARDS + waiting)
    client = TestClient(
        create_app(home, today=lambda: TODAY), base_url="http://127.0.0.1", headers=HEADERS
    )
    review = client.get("/api/review").json()
    assert [card["id"] for card in review["cards"]] == ["C1", "C2"]
    assert review["waiting"] == [
        {"name": "W1-D3 Stack", "cards": 1, "done": 0, "total": 1, "inPlan": True}
    ]
    assert client.get("/api/today").json()["reviews"]["waiting"] == 1
    key = client.get("/api/today").json()["lanes"][0]["next"]["key"]
    client.post(f"/api/lanes/dsa/items/{key}", json={"done": True})  # W1-D2
    key = client.get("/api/today").json()["lanes"][0]["next"]["key"]
    client.post(f"/api/lanes/dsa/items/{key}", json={"done": True})  # W1-D3
    review = client.get("/api/review").json()
    assert [card["id"] for card in review["cards"]] == ["C1", "C2", "C4"]
    assert review["waiting"] == []
    seen = review["cards"][2]["schedule"]
    assert client.post("/api/review/C4", json={"seen": seen, "grade": "right"}).status_code == 200


def test_a_card_can_wait_for_a_unit_the_plan_does_not_have(home):
    (home / "cards.md").write_text(CARDS + "\n### C4 | math | SVD\nQ: q\nA: a\nDue: after A5\n")
    client = TestClient(
        create_app(home, today=lambda: TODAY), base_url="http://127.0.0.1", headers=HEADERS
    )
    assert client.get("/api/review").json()["waiting"] == [
        {"name": "A5", "cards": 1, "done": 0, "total": 0, "inPlan": False}
    ]


def test_editing_a_card_keeps_its_schedule(client, home):
    card = client.get("/api/review").json()["cards"][0]
    body = {"version": card["version"], "topic": " first ", "question": "One?", "answer": "1."}
    edited = client.put("/api/cards/C1", json=body).json()["cards"]
    assert [(c["id"], c["question"], c["schedule"]) for c in edited] == [
        ("C1", "One?", "Box: 1 | Due: 2026-11-22")
    ]
    assert edited[0]["waits"] == card["waits"]
    text = (home / "cards.md").read_text()
    assert text == CARDS.replace("Q: one?\nA: 1\n", "Q: One?\nA: 1.\n")
    stale = client.put("/api/cards/C1", json=body)
    assert stale.status_code == 409
    assert "changed in the deck file" in stale.json()["detail"]
    empty = client.put(
        "/api/cards/C1", json=body | {"version": edited[0]["version"], "answer": " "}
    )
    assert empty.status_code == 422
    assert (home / "cards.md").read_text() == text


def test_splitting_a_card_adds_one_after_it(client, home):
    card = client.get("/api/review").json()["cards"][1]
    body = {
        "version": card["version"],
        "topic": "second",
        "question": "Two?",
        "answer": "2",
        "split": {"question": "And three?", "answer": "3"},
    }
    edited = client.put("/api/cards/C2", json=body).json()["cards"]
    assert [(c["id"], c["question"], c["schedule"]) for c in edited] == [
        ("C2", "Two?", "Box: 5 | Due: 2026-12-10"),
        ("C4", "And three?", "Due: 2026-12-10"),
    ]
    assert edited[1]["waits"]["right"] < edited[0]["waits"]["right"]  # a new card starts over
    order = [
        line[4:6] for line in (home / "cards.md").read_text().splitlines() if line[:4] == "### "
    ]
    assert order == ["C1", "C2", "C4", "C3"]


def test_a_new_card_never_takes_the_id_of_a_deleted_one(client, home):
    # C2 is the newest card: rate it, take it out of the deck, then add a card
    (home / "cards.md").write_text(CARDS[: CARDS.index("### C3")])
    card = client.get("/api/review").json()["cards"][1]
    client.post("/api/review/C2", json={"seen": card["schedule"], "grade": "missed", "answer": "x"})
    text = (home / "cards.md").read_text()
    (home / "cards.md").write_text(text[: text.index("### C2")])
    new = {"track": "t", "topic": "t", "question": "q", "answer": "a"}
    added = reviews.add(load_config(home), [new], TODAY)
    # C2's ratings stay in the log, so a new C2 would inherit them
    assert added[0]["id"] == "C3"


def test_retiring_and_deleting_a_card(client, home):
    first, second = client.get("/api/review").json()["cards"]
    assert (
        client.post("/api/cards/C1/retire", json={"version": first["version"]}).status_code == 200
    )
    assert "Due: retired" in (home / "cards.md").read_text()
    gone = client.post("/api/cards/C2/delete", json={"version": second["version"]})
    assert gone.status_code == 200
    text = (home / "cards.md").read_text()
    assert "### C2" not in text and "### C1" in text and "### C3" in text
    review = client.get("/api/review").json()
    assert (review["cards"], review["due"]) == ([], 0)
    again = client.post("/api/cards/C2/delete", json={"version": second["version"]})
    assert again.status_code == 409


def test_a_stale_or_repeated_rating_is_refused(client, home):
    seen = "Box: 1 | Due: 2026-11-22"
    client.post("/api/review/C1", json={"seen": seen, "grade": "right"})
    before = (home / "cards.md").read_text()
    again = client.post("/api/review/C1", json={"seen": seen, "grade": "right"})
    assert again.status_code == 409
    held = client.post(
        "/api/review/C3", json={"seen": "Box: 1 | Due: 2027-01-04 (held)", "grade": "right"}
    )
    assert held.status_code == 409
    assert (home / "cards.md").read_text() == before


def test_undo_walks_back_through_ratings(client, home):
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "grade": "missed"})
    client.post("/api/review/C2", json={"seen": "Box: 5 | Due: 2026-12-10", "grade": "partly"})
    assert "Box: 1 | Due: 2026-11-22" not in (home / "cards.md").read_text()
    assert "Box: 5" not in (home / "cards.md").read_text()
    assert client.post("/api/review/undo").json() == {"card": "C2"}
    assert client.post("/api/review/undo").json() == {"card": "C1"}
    assert (home / "cards.md").read_text() == CARDS
    assert client.post("/api/review/undo").status_code == 409


def test_undo_leaves_a_card_that_changed_since(client, home):
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "grade": "right"})
    rated = (home / "cards.md").read_text()
    line = next(line for line in rated.splitlines() if line.startswith("Due:"))
    edited = rated.replace(line, "Due: 2026-12-31")
    (home / "cards.md").write_text(edited)
    assert client.post("/api/review/undo").status_code == 409
    assert (home / "cards.md").read_text() == edited


def test_saving_keeps_file_permissions_and_symlinks(client, home):
    real = home / "real.md"
    (home / "cards.md").rename(real)
    (home / "cards.md").symlink_to(real)
    real.chmod(0o640)
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "grade": "right"})
    assert (home / "cards.md").is_symlink()
    assert stat.S_IMODE(real.stat().st_mode) == 0o640
    assert "Box: 1 | Due: 2026-11-22" not in real.read_text()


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
    for ref in ("09", "*", "..%2F..%2F.deskmate%2Fconfig"):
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
    (home / ".deskmate" / "config.toml").write_text(
        '[deck]\nfile = "cards.md"\nsession_limit = 0\n'
    )
    response = client.get("/api/today")
    assert response.status_code == 500
    assert "session_limit" in response.json()["detail"]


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


def test_the_learner_chooses_the_tutor_app(client, home, monkeypatch):
    monkeypatch.setattr(accounts.shutil, "which", lambda name: f"/bin/{name}")
    ready = subprocess.CompletedProcess([], 0, stdout='{"loggedIn": true}', stderr="")
    monkeypatch.setattr(accounts.subprocess, "run", lambda *a, **k: ready)
    data = client.get("/api/accounts").json()
    assert [(a["id"], a["state"]) for a in data["accounts"]] == [
        ("claude", "ready"),
        ("codex", "ready"),
    ]
    assert data["tutor"] == "claude"
    assert client.post("/api/tutor-app", json={"app": "codex"}).json() == {"tutor": "codex"}
    assert client.get("/api/accounts").json()["tutor"] == "codex"
    assert apps.chosen(load_config(home)) == "codex"
    assert client.post("/api/tutor-app", json={"app": "gemini"}).status_code == 422


def test_the_tutor_runs_on_whichever_app_is_installed_until_one_is_chosen(home, monkeypatch):
    config = load_config(home)
    monkeypatch.setattr(
        apps.shutil, "which", lambda name: "/bin/codex" if name == "codex" else None
    )
    assert apps.chosen(config) == "codex"
    monkeypatch.setattr(apps.shutil, "which", lambda name: f"/bin/{name}")
    assert apps.chosen(config) == "claude"
    (home / ".deskmate" / "tutor.json").write_text("not json")
    assert apps.chosen(config) == "claude"


def test_a_rating_keeps_the_typed_answer_and_the_card_topic(client, home):
    body = {"seen": "Box: 1 | Due: 2026-11-22", "grade": "partly", "answer": " about 1 "}
    client.post("/api/review/C1", json=body)
    entry = json.loads((home / ".deskmate" / "reviews.jsonl").read_text().splitlines()[-1])
    assert (entry["card"], entry["result"], entry["answer"]) == ("C1", "partly", "about 1")
    # the topic is the skill the card checks, kept for the skill map once the card is gone
    assert (entry["track"], entry["topic"]) == ("math", "first")
    # the next time the card comes up, Review shows what was answered
    later = TestClient(
        create_app(home, today=lambda: date(2027, 1, 30)),
        base_url="http://127.0.0.1",
        headers=HEADERS,
    )
    card = next(c for c in later.get("/api/review").json()["cards"] if c["id"] == "C1")
    assert card["lastTime"] == {"result": "partly", "answer": "about 1", "date": "2026-12-10"}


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
    ChatStore(home / ".deskmate" / "chats").save(chat)
    return chat


def test_today_lists_open_mocks_and_cards_added_today(client, home):
    ready = _save_chat(
        home, "Attention", "mock", {"type": "concept", "minutes": 30, "state": "ready"}
    )
    _save_chat(home, "Old", "mock", {"type": "coding", "minutes": 15, "state": "done"})
    cards = [
        {"id": "C4", "removed": False},
        {"id": "C5", "removed": True},
        {"id": "C6", "removed": False, "after": "W1-D3"},  # waits for its plan item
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


def test_progress_counts_each_kind_of_study(client, home, monkeypatch):
    # Ratings are stamped with the clock; keep it on the app's today, whatever day the test runs.
    monkeypatch.setattr(reviews, "_now", lambda: datetime(2026, 12, 10, 10).astimezone())
    client.post("/api/review/C1", json={"seen": "Box: 1 | Due: 2026-11-22", "grade": "right"})
    client.post("/api/review/C2", json={"seen": "Box: 5 | Due: 2026-12-10", "grade": "missed"})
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
    assert (data["reviews"]["right30"], data["reviews"]["rated30"]) == (1, 1)
    strength = {row["key"]: row["count"] for row in data["reviews"]["strength"]}
    # C1 was right after 18 days overdue, C2 is from box 5 (35 days) and C3 from box 1 (1 day)
    assert strength == {"new": 0, "week": 1, "month": 1, "longer": 1, "waiting": 0, "retired": 0}
    assert data["mocks"] == [
        {
            "id": data["mocks"][0]["id"],
            "title": "Mock",
            "type": "design",
            "date": "2026-12-09",
            "score": 7,
        }
    ]
    assert "lanes" not in data  # the skill map shows the plans


def test_progress_reads_journal_notes_and_daily_logs(client, home):
    config = home / ".deskmate" / "config.toml"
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


def test_a_spoken_answer_is_written_down_as_it_arrives(client, monkeypatch):
    calls = []

    class LiveAnswer:
        def __init__(self, hint):
            calls.append(("start", hint))

        def add(self, pcm):
            calls.append(("add", len(pcm)))
            if pcm == b"odd":
                raise voice.VoiceError("The recording arrived broken.")
            return {"text": "So", "heard": True, "speaking": True, "quiet": 0.0, "problem": ""}

        def finish(self):
            return {"text": "So, attention.", "seconds": 2.0, "words": 2, "wpm": 60, "fillers": 0}

    monkeypatch.setattr(voice, "LiveAnswer", LiveAnswer)
    key = client.post("/api/voice/live?hint=what is attention", json={}).json()["id"]
    assert client.post(f"/api/voice/live/{key}", content=b"\0\0" * 4000).json()["text"] == "So"
    broken = client.post(f"/api/voice/live/{key}", content=b"odd")
    assert (broken.status_code, broken.json()["detail"]) == (422, "The recording arrived broken.")
    too_big = client.post(f"/api/voice/live/{key}", content=b"0" * (1024 * 1024 + 1))
    assert too_big.status_code == 413
    assert client.post(f"/api/voice/live/{key}/finish", json={}).json()["text"] == "So, attention."
    gone = client.post(f"/api/voice/live/{key}/finish", json={})
    assert (gone.status_code, gone.json()["detail"]) == (
        422,
        "That recording has ended. Press the mic to answer again.",
    )
    other = client.post("/api/voice/live", json={}).json()["id"]
    assert client.delete(f"/api/voice/live/{other}").json() == {"ok": True}
    assert calls == [("start", "what is attention"), ("add", 8000), ("add", 3), ("start", "")]


def test_the_interviewer_speaks_once_its_voice_is_ready(client, monkeypatch):
    state = {"state": "missing", "progress": 0.0, "problem": ""}
    monkeypatch.setattr(speech, "status", lambda: state)
    monkeypatch.setattr(speech, "download", lambda: state | {"state": "downloading"})
    assert client.get("/api/speech").json()["state"] == "missing"
    assert client.post("/api/speech/download", json={}).json()["state"] == "downloading"

    def say(text):
        if state["state"] != "ready":
            raise speech.SpeechError("The interviewer's voice isn't downloaded yet.")
        return b"RIFF" + text.encode()

    monkeypatch.setattr(speech, "say", say)
    early = client.post("/api/speech", json={"text": "Hello."})
    assert (early.status_code, early.json()["detail"]) == (
        409,
        "The interviewer's voice isn't downloaded yet.",
    )
    state["state"] = "ready"
    monkeypatch.setattr(speech, "warm_up", lambda: None)
    spoken = client.post("/api/speech", json={"text": "Hello."})
    assert (spoken.headers["content-type"], spoken.content) == ("audio/wav", b"RIFFHello.")
    assert client.post("/api/speech", json={"text": ""}).status_code == 422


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
        "detail": "OpenReview would not let Deskmate download this (error 403). "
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
    kept = home / ".deskmate" / "cache" / "papers-trending.json"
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
    ChatStore(home / ".deskmate" / "chats").save(later)
    assert client.get("/api/papers").json()[0]["chat"] == later.id


LEETCODE_PLAN = (
    "# Plan\n\n## DSA\n\n"
    "- [x] C1-D1 Hashing: [Two Sum](https://leetcode.com/problems/two-sum/) (E)\n"
    "- [ ] C1-D2 Stack: [Valid Parentheses](https://leetcode.com/problems/valid-parentheses/) (E)\n"
    "- [ ] C1-D3 Stack: [Min Stack](https://leetcode.com/problems/min-stack/) (M), "
    "[Daily Temperatures](https://leetcode.com/problems/daily-temperatures/description/) (M)\n"
    "- [ ] C1-D4 Reading: no problems to solve here\n"
    "- [ ] C1-D5 Trees: [Invert Tree](https://leetcode.com/problems/invert-binary-tree/) (E)\n"
)


@pytest.fixture
def leetcode(home, monkeypatch):
    """A LeetCode profile in the settings, and a stand-in for LeetCode that records each request."""
    config = home / ".deskmate" / "config.toml"
    config.write_text(config.read_text() + '\n[profiles]\nleetcode = "alice"\n')
    (home / "plan.md").write_text(LEETCODE_PLAN)
    site = {"accepted": [], "requests": 0}

    def answer(url, payload=None, headers=None):
        assert url == "https://leetcode.com/graphql"
        site["requests"] += 1
        rows = [
            {"title": slug, "titleSlug": slug, "timestamp": "1765000000"}
            for slug in site["accepted"]
        ]
        user = {
            "submitStatsGlobal": {"acSubmissionNum": [{"difficulty": "All", "count": len(rows)}]},
            "userCalendar": {"submissionCalendar": "{}"},
        }
        data = {
            "matchedUser": user,
            "userContestRanking": None,
            "userContestRankingHistory": [],
            "recentAcSubmissionList": rows,
        }
        return json.dumps({"data": data}).encode()

    monkeypatch.setattr(profiles, "_http", answer)
    return site


def test_today_counts_problems_solved_on_leetcode(client, leetcode):
    # Nothing is known before Today asks LeetCode.
    lane = client.get("/api/today").json()["lanes"][0]
    assert lane["next"]["code"] == "C1-D2"
    assert (lane["next"]["solved"], lane["solvedNote"]) == ([], "")

    leetcode["accepted"] = ["valid-parentheses", "min-stack"]
    assert client.post("/api/today/check").json() == {"checked": ["leetcode"]}
    lane = client.get("/api/today").json()["lanes"][0]
    # C1-D2 is solved, so C1-D3 is next with one of its two problems marked solved.
    assert lane["next"]["code"] == "C1-D3"
    assert lane["next"]["solved"] == ["https://leetcode.com/problems/min-stack/"]
    assert lane["solvedNote"] == "C1-D2 is solved on LeetCode but not ticked in plan.md yet."
    assert (lane["done"], lane["group"]["done"]) == (2, 2)

    # Daily Temperatures was linked to its description page; it is the same problem.
    leetcode["accepted"] += ["daily-temperatures"]
    assert client.post("/api/today/check").json() == {"checked": ["leetcode"]}
    assert leetcode["requests"] == 1  # asked again within half a minute, so not refetched


def test_a_problem_list_moves_on_once_every_problem_is_solved(client, leetcode, home):
    leetcode["accepted"] = ["valid-parentheses", "min-stack", "daily-temperatures"]
    client.post("/api/today/check")
    lane = client.get("/api/today").json()["lanes"][0]
    # An item without problem links is never skipped.
    assert lane["next"]["code"] == "C1-D4"
    assert (
        lane["solvedNote"]
        == "C1-D2 and C1-D3 are solved on LeetCode but not ticked in plan.md yet."
    )
    # The plan itself is never changed: whoever keeps it ticks it.
    assert (home / "plan.md").read_text() == LEETCODE_PLAN
    # The tutor sees the same picture as Today.
    snapshot = study_snapshot(load_config(home), TODAY)
    assert "Next: C1-D4 Reading" in snapshot
    assert "C1-D2 and C1-D3 are solved on LeetCode but not ticked in plan.md yet." in snapshot


def test_the_check_asks_only_sites_with_open_problems(client, leetcode, home):
    (home / "plan.md").write_text(PLAN)
    assert client.post("/api/today/check").json() == {"checked": []}
    assert leetcode["requests"] == 0


def test_open_pages_refresh_when_a_plan_is_made_or_a_new_day_starts(home):
    config = load_config(home)
    before = server._signature(config, TODAY)
    assert server._signature(config, TODAY) == before
    assert server._signature(config, date(2026, 12, 11)) != before
    days.save_plan(config, TODAY, [{"kind": "task", "text": "Warm up", "minutes": 10}])
    assert server._signature(config, TODAY) != before


def test_today_shows_the_check_in_and_ticks_free_tasks(client, home):
    check = client.get("/api/today").json()["checkIn"]
    assert (check["today"], check["plan"], check["studiedToday"]) == ("2026-12-10", None, False)
    items = [
        {"kind": "lane", "lane": "dsa", "item": "W1-D2", "minutes": 30},
        {"kind": "task", "text": "Warm up", "minutes": 10},
    ]
    days.save_plan(load_config(home), TODAY, items)
    plan = client.get("/api/today").json()["checkIn"]["plan"]
    assert [(item["kind"], item["done"]) for item in plan["items"]] == [
        ("lane", False),
        ("task", False),
    ]
    ticked = client.post("/api/today/plan/1", json={"done": True})
    assert ticked.status_code == 200
    assert ticked.json()["items"][1]["done"] is True
    refused = client.post("/api/today/plan/0", json={"done": True})
    assert refused.status_code == 409
    assert "ticks itself" in refused.json()["detail"]
    assert client.post("/api/today/plan/9", json={"done": True}).status_code == 409


@pytest.fixture
def sites(monkeypatch):
    """LeetCode, which knows alice, and Codeforces, which knows no one. Records who was asked."""
    asked: list[str] = []

    def answer(url, payload=None, headers=None):
        if url != "https://leetcode.com/graphql":
            asked.append(url)
            return json.dumps({"status": "FAILED", "comment": "handles: User not found"}).encode()
        name = payload["variables"]["username"]
        asked.append(name)
        if name != "alice":
            return json.dumps({"data": {"matchedUser": None}}).encode()
        user = {
            "submitStatsGlobal": {"acSubmissionNum": [{"difficulty": "All", "count": 7}]},
            "userCalendar": {"submissionCalendar": "{}"},
        }
        data = {
            "matchedUser": user,
            "userContestRanking": None,
            "userContestRankingHistory": [],
            "recentAcSubmissionList": [],
        }
        return json.dumps({"data": data}).encode()

    monkeypatch.setattr(profiles, "_http", answer)
    return asked


def test_coding_profiles_are_added_on_progress_once_each_site_knows_them(client, home, sites):
    settings = home / ".deskmate" / "config.toml"
    refused = client.put(
        "/api/progress/coding",
        json={"leetcode": "https://leetcode.com/u/alice/", "codeforces": "ghost"},
    )
    assert refused.status_code == 422
    assert refused.json()["fields"] == {"codeforces": "Codeforces has no user called ghost."}
    assert settings.read_text() == CONFIG

    saved = client.put(
        "/api/progress/coding", json={"leetcode": "https://leetcode.com/u/alice/", "codeforces": ""}
    )
    assert [(entry["handle"], entry["solved"]) for entry in saved.json()["profiles"]] == [
        ("alice", 7)
    ]
    assert settings.read_text() == (
        CONFIG + "\n# Your public coding profiles, for the Progress page.\n[profiles]\n"
        'leetcode = "alice"\n'
    )
    assert load_config(home).profiles == {"leetcode": "alice"}

    # Progress shows what the look-up fetched, without asking LeetCode again.
    asked = len(sites)
    assert client.get("/api/progress/coding").json()["profiles"][0]["solved"] == 7
    assert len(sites) == asked


def test_changing_profiles_leaves_the_rest_of_the_settings_as_written(client, home, sites):
    settings = home / ".deskmate" / "config.toml"
    mine = '\n# My handles.\n[profiles]\n# leetcode = "your-handle"\natcoder = "old"  # contests\n'
    settings.write_text(CONFIG + mine)

    assert client.put("/api/progress/coding", json={"leetcode": "@alice", "atcoder": ""}).is_success
    assert settings.read_text() == (
        CONFIG + '\n# My handles.\n[profiles]\n# leetcode = "your-handle"\nleetcode = "alice"\n'
    )

    # A username that hasn't changed isn't looked up again, and a link to the wrong site is
    # refused before any site is asked.
    asked = len(sites)
    refused = client.put(
        "/api/progress/coding", json={"leetcode": "alice", "codeforces": "leetcode.com/u/alice"}
    )
    assert refused.json()["fields"] == {"codeforces": "That isn't a link to a Codeforces profile."}
    assert len(sites) == asked
