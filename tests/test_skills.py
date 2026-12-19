"""The skill map, built from reviews, interviews and Buddy's notes."""

import json
from datetime import date, datetime, timedelta

import pytest

from deskmate import skills
from deskmate.chats import Chat, ChatStore
from deskmate.config import load_config

WHEN = datetime(2026, 12, 16, 12, 0).astimezone()

PLAN = """# Plan

## Concepts

### Week 1

- [x] W1-K1 Self-attention: Q, K and V
- [x] W1-K2 [Tokenization](https://example.com/bpe)
- [ ] W1-K3 KV cache: memory
- [x] W1-K4 Tokenization: again, by hand

### Week 2

- [ ] W2-K1 Mixture of experts: routing
"""

CONFIG = """
[[lanes]]
id = "concepts"
name = "Concepts"
file = "plan.md"
section = "Concepts"
"""


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".deskmate").mkdir()
    (tmp_path / ".deskmate" / "config.toml").write_text(CONFIG)
    (tmp_path / "plan.md").write_text(PLAN)
    return tmp_path


def notes(home, *entries):
    """Buddy's notes, each as (skill, verdict, day in December, extra fields)."""
    lines = [
        json.dumps({"at": f"2026-12-{day:02d}T09:00:00", "skill": name, "verdict": verdict} | extra)
        for name, verdict, day, extra in entries
    ]
    (home / ".deskmate" / "skills.jsonl").write_text("\n".join([*lines, "not json"]) + "\n")


def chat(home, title="A chat", day=15, said=True, kind="chat", **meta) -> Chat:
    """A chat; ``said`` says whether the learner wrote something of their own in it."""
    chat = Chat.new(title, kind, meta)
    at = f"2026-12-{day:02d}T09:00:00"
    chat.messages = [{"role": "learner", "text": "Let's go.", "prompted": True, "at": at}]
    if said:
        chat.messages.append({"role": "learner", "text": "What is it?", "at": at})
    ChatStore(load_config(home).chats).save(chat)
    return chat


def item_chat(home, code: str, **more) -> Chat:
    item = {"lane": "concepts", "key": "", "code": code}
    return chat(home, f"Studying {code}", item=item, **more)


def interview(home, *topics, day=14, **meta) -> Chat:
    """A finished concept interview, with each topic as (topic, verdict, note)."""
    mock = Chat.new("Attention", "mock", {"type": "concept", "state": "done"} | meta)
    mock.meta["finished"] = f"2026-12-{day:02d}T18:00:00"
    mock.meta["notes"] = [{"topic": t, "verdict": v, "note": n} for t, v, n in topics]
    ChatStore(load_config(home).chats).save(mock)
    return mock


def built(home, when=WHEN):
    return skills.build(load_config(home), when)


def skill_map(home, when=WHEN):
    return skills.skill_map(built(home, when), when)


def by_id(data):
    return {skill["id"]: skill for skill in data["skills"]}


def units(data):
    return {
        unit["code"] or unit["title"]: unit
        for area in data["areas"]
        for group in area["groups"]
        for unit in group["units"]
    }


def test_a_skill_is_one_however_its_name_is_written():
    assert skills.skill_id("KV cache") == skills.skill_id(" kv-Cache ") == "kv-cache"
    assert skills.skill_id("Self_attention") == "self-attention"
    assert skills.skill_id("C++ templates") == "c++-templates"
    assert skills.skill_id("--") == ""


def test_the_state_follows_the_latest_checks_and_fades_with_time(home):
    review = chat(home, kind="review")
    asked = {"chat": review.id, "topic": 1, "question": "What does it store?"}
    notes(
        home,
        ("Self-attention", "strong", 14, {}),  # two days ago: still remembered
        ("KV cache memory", "gap", 15, asked | {"note": "Only the keys."}),
        ("Bayes rule", "strong", 10, {}),  # six days ago, once: likely slipping
        ("Least squares", "studied", 13, {}),
    )
    found = by_id(skill_map(home))
    assert {key: skill["state"] for key, skill in found.items()} == {
        "self-attention": "solid",
        "kv-cache-memory": "gap",
        "bayes-rule": "fading",
        "least-squares": "new",
    }
    assert found["kv-cache-memory"]["why"] == "Gap in your review yesterday. Only the keys."
    assert found["kv-cache-memory"]["evidence"] == [
        {
            "at": "2026-12-15",
            "source": "review",
            "verdict": "gap",
            "what": "Review",
            "note": "Only the keys.",
            "link": f"/review/{review.id}",
        }
    ]
    assert found["self-attention"]["why"] == "Right 2 days ago, its only check so far."
    assert found["bayes-rule"]["why"] == (
        "Right 6 days ago and not checked since, so it's likely slipping."
    )
    assert found["least-squares"] | {"evidence": None} == {
        "id": "least-squares",
        "name": "Least squares",
        "state": "new",
        "place": "review",
        "checks": 0,
        "why": "Studied 3 days ago, not checked yet.",
        "last": "2026-12-13",
        "evidence": None,
    }


@pytest.mark.parametrize(
    ("verdicts", "state", "why"),
    [
        (["gap", "strong"], "shaky", "Right today, but not the check before. One more right"),
        (["strong", "gap"], "shaky", "Gap when Buddy checked it today."),
        (["gap", "gap"], "gap", "Gap when Buddy checked it today."),
        (["gap", "strong", "strong"], "solid", "Right in 2 of 3 checks, the last today."),
        (["shaky"], "shaky", "Shaky when Buddy checked it today."),
        (["strong", "shaky"], "shaky", "Shaky when Buddy checked it today."),
        (["shaky", "strong"], "shaky", "Right today, but not the check before."),
    ],
)
def test_one_check_after_a_miss_or_a_miss_after_right_answers_is_shaky(home, verdicts, state, why):
    days = range(16 - len(verdicts) + 1, 17)
    notes(home, *[("Heads", v, day, {}) for v, day in zip(verdicts, days, strict=True)])
    skill = by_id(skill_map(home))["heads"]
    assert skill["state"] == state
    assert skill["why"].startswith(why)
    assert skill["checks"] == len(verdicts)


def test_buddys_notes_and_interviews_are_checks_too(home):
    study = item_chat(home, "W1-K3")
    notes(
        home,
        ("KV cache", "studied", 12, {"chat": study.id, "note": "Walked through it."}),
        ("KV-cache", "shaky", 15, {"chat": study.id, "note": "Forgot that V is cached too."}),
        ("Positional encoding", "studied", 13, {"chat": "gone", "track": "nlp"}),
        ("Broken", "great", 14, {}),  # not a verdict, so skipped
    )
    mock = interview(home, ("kv cache", "strong", "Sized it right."), **{"from": study.id})
    running = Chat.new("Later", "mock", {"type": "coding", "state": "running"})
    running.meta["notes"] = [{"topic": "Two pointers", "verdict": "gap", "note": "Hidden."}]
    ChatStore(load_config(home).chats).save(running)

    data = skill_map(home)
    found = by_id(data)
    assert "two-pointers" not in found  # an interview's notes stay hidden until it is over
    cache = found["kv-cache"]
    assert (cache["name"], cache["state"], cache["checks"]) == ("KV cache", "shaky", 2)
    assert cache["why"] == "Shaky when Buddy checked it yesterday. Forgot that V is cached too."
    assert [
        (e["at"], e["source"], e["verdict"], e["what"], e["link"]) for e in cache["evidence"]
    ] == [
        ("2026-12-15", "chat", "shaky", "Studying W1-K3", f"/buddy/{study.id}"),
        ("2026-12-14", "interview", "strong", "Concept interview", f"/interviews/{mock.id}"),
        ("2026-12-12", "chat", "studied", "Studying W1-K3", f"/buddy/{study.id}"),
    ]
    # an interview set up from the item's chat belongs to the item, like the chat itself
    assert units(data)["W1-K3"]["skills"] == ["kv-cache"]
    studied = found["positional-encoding"]
    assert (studied["state"], studied["why"]) == ("new", "Studied 3 days ago, not checked yet.")
    assert studied["evidence"][0]["what"] == "A chat with Buddy"
    assert studied["evidence"][0]["link"] is None


def test_a_review_topic_finished_again_keeps_the_last_word(home):
    review = {"chat": "r", "topic": 2}
    notes(
        home,
        ("KV cache", "gap", 15, review),
        ("Heads", "strong", 15, {"chat": "r", "topic": 1}),
        ("KV cache", "strong", 15, review | {"note": "Fair point."}),
        ("Routing", "gap", 15, {"chat": "r", "topic": 3}),
        ("Routing", "skipped", 15, {"chat": "r", "topic": 3}),
    )
    found = by_id(skill_map(home))
    assert (found["kv-cache"]["checks"], found["kv-cache"]["state"]) == (1, "solid")
    assert "routing" not in found  # left for another day in the end, so nothing was checked


def test_review_asks_only_about_what_was_studied(home):
    interview(
        home,
        ("Beam search", "gap", "Never heard of it."),  # weak, and never studied
        ("Softmax", "strong", "Solid."),  # strong, so it must have been studied
        ("Self-attention", "shaky", "Vague."),  # a plan item that is done
        ("KV cache", "gap", "Blank."),  # a plan item studied with Buddy, not ticked yet
        ("Rotary embeddings", "gap", "Blank."),  # a chat was held to learn it since
        ("Routing", "gap", "Blank."),  # a chat to learn it was opened, but nothing was said
    )
    item_chat(home, "W1-K3")
    chat(home, skill={"id": "rotary-embeddings", "name": "Rotary embeddings"})
    chat(home, said=False, skill={"id": "routing", "name": "Routing"})
    places = {key: status.place for key, status in built(home).status.items()}
    assert places == {
        "beam-search": "learn",
        "softmax": "review",
        "self-attention": "review",
        "kv-cache": "review",
        "rotary-embeddings": "review",
        "routing": "learn",
    }
    assert built(home).status["beam-search"].due is None


def test_what_the_learner_says_about_a_skill_stands_until_they_study_it(home):
    marked = (
        ("Self-attention", "unstudied", 13, {"topic": 1, "chat": "r"}),  # though its item is ticked
        ("Diagnostic", "dropped", 13, {"topic": 2, "chat": "r"}),
    )
    notes(home, *marked)
    found = by_id(skill_map(home))
    assert (found["self-attention"]["place"], found["self-attention"]["why"]) == (
        "learn",
        "You said you haven't studied it yet.",
    )
    assert (found["diagnostic"]["place"], found["diagnostic"]["why"]) == (
        "out",
        "Left out of Review, as you asked.",
    )
    notes(home, *marked, ("Self-attention", "studied", 15, {}), ("Diagnostic", "shaky", 15, {}))
    assert {skill["place"] for skill in skill_map(home)["skills"]} == {"review"}
    interview(home, ("Diagnostic", "gap", ""), day=14)
    notes(home, *marked)
    assert by_id(skill_map(home))["diagnostic"]["place"] == "learn"  # weak again since


def test_a_topic_is_first_asked_the_day_after_it_was_studied(home):
    notes(home, ("Heads", "studied", 15, {}), ("Masks", "studied", 16, {}))
    status = built(home).status
    assert (status["heads"].due, status["masks"].due) == (date(2026, 12, 16), date(2026, 12, 17))
    # A gap is due the next day, but not on the very day it was taught again.
    notes(home, ("Heads", "gap", 10, {}), ("Heads", "studied", 16, {}))
    assert built(home).status["heads"].due == date(2026, 12, 17)


def test_skills_belong_to_the_plan_items_they_came_from(home):
    study = item_chat(home, "W1-K3", said=False)
    w1k3 = {"chat": study.id, "unit": {"lane": "concepts", "code": "W1-K3"}}
    notes(
        home,
        ("Routing", "gap", 15, {"chat": "x", "unit": {"lane": "concepts", "code": "W2-K1"}}),
        # checked in the chat for W1-K3, but named like W1-K1, so filed under W1-K1
        ("Self-attention", "strong", 15, w1k3),
        ("Cache size", "studied", 15, w1k3),
        ("Bayes rule", "gap", 15, {"track": "math"}),
        ("Least squares", "studied", 15, {"track": "math"}),
    )

    data = skill_map(home)
    concepts, outside = data["areas"]
    assert concepts["name"] == "Concepts"
    assert concepts["lane"] == "concepts"
    assert [group["name"] for group in concepts["groups"]] == ["Week 1", "Week 2"]
    found = units(data)
    assert found["W1-K1"] | {"key": None, "item": None} == {
        "key": None,
        "lane": "concepts",
        "item": None,
        "code": "W1-K1",
        "title": "Self-attention",
        "done": True,
        "state": "solid",
        "skills": ["self-attention"],
    }
    assert found["W1-K2"]["title"] == "Tokenization"  # a link is shown as its words
    assert (found["W1-K2"]["state"], found["W1-K2"]["skills"]) == ("new", [])  # done, never checked
    assert (found["W1-K3"]["state"], found["W1-K3"]["skills"]) == ("new", ["cache-size"])
    assert (found["W2-K1"]["state"], found["W2-K1"]["skills"]) == ("gap", ["routing"])
    assert outside["name"] == "Outside your plan"
    assert outside["lane"] is None
    assert [
        (group["name"], [(unit["title"], unit["state"], unit["done"]) for unit in group["units"]])
        for group in outside["groups"]
    ] == [("math", [("Bayes rule", "gap", None), ("Least squares", "new", None)])]
    assert outside["groups"][0]["units"][0]["key"] == "skill:bayes-rule"


def test_an_item_studied_in_its_chat_is_started_and_one_only_opened_is_not(home):
    item_chat(home, "W1-K3", said=False)
    assert units(skill_map(home))["W1-K3"]["state"] == "none"
    item_chat(home, "W2-K1")
    assert units(skill_map(home))["W2-K1"]["state"] == "new"


def test_this_week_says_what_got_solid_started_fading_or_turned_out_weak(home):
    notes(
        home,
        ("Self-attention", "strong", 8, {}),  # solid a week ago, fading now
        ("KV cache", "strong", 14, {}),  # new a week ago, solid now
        ("Bayes rule", "strong", 5, {}),
        ("Bayes rule", "gap", 15, {}),  # fading a week ago, now shaky after a miss
    )
    assert skill_map(home)["week"] == [
        {"id": "bayes-rule", "from": "fading", "to": "shaky"},
        {"id": "kv-cache", "from": "new", "to": "solid"},
        {"id": "self-attention", "from": "solid", "to": "fading"},
    ]


def test_with_no_plan_every_skill_is_shown_by_subject(home):
    (home / ".deskmate" / "config.toml").write_text("")
    notes(home, ("Heads", "strong", 15, {"track": "nlp"}), ("Bayes", "gap", 15, {"track": "Math"}))
    data = skill_map(home)
    assert [area["name"] for area in data["areas"]] == ["Your skills"]
    assert [group["name"] for group in data["areas"][0]["groups"]] == ["math", "nlp"]


def test_buddys_note_is_filed_under_the_item_its_chat_or_unit_names(home):
    config = load_config(home)
    study = item_chat(home, "W1-K3")
    assert skills.note(config, study, "KV cache", "gap", "Forgot V.") == "W1-K3"
    other = Chat.new("Free chat")
    assert skills.note(config, other, "Routing", "strong", "Good.", unit="mixture of experts") == (
        "W2-K1"
    )
    assert skills.note(config, other, "Bayes rule", "studied", "", track="math") == ""
    paper = Chat.new("A paper", "paper", {"paper": "2106.09685"})
    assert skills.note(config, paper, "Low-rank updates", "strong", "") == ""
    saved = [json.loads(line) for line in config.skill_log.read_text().splitlines()]
    assert [{k: v for k, v in entry.items() if k != "at"} for entry in saved] == [
        {
            "skill": "KV cache",
            "verdict": "gap",
            "note": "Forgot V.",
            "chat": study.id,
            "unit": {"lane": "concepts", "key": saved[0]["unit"]["key"], "code": "W1-K3"},
        },
        {
            "skill": "Routing",
            "verdict": "strong",
            "note": "Good.",
            "chat": other.id,
            "unit": {"lane": "concepts", "key": saved[1]["unit"]["key"], "code": "W2-K1"},
        },
        {
            "skill": "Bayes rule",
            "verdict": "studied",
            "note": "",
            "chat": other.id,
            "track": "math",
        },
        {
            "skill": "Low-rank updates",
            "verdict": "strong",
            "note": "",
            "chat": paper.id,
            "paper": "2106.09685",
        },
    ]
    with pytest.raises(skills.SkillError, match='No plan item is called "W9"'):
        skills.note(config, other, "Routing", "gap", "", unit="W9")
    with pytest.raises(skills.SkillError, match="Name the skill in a few words"):
        skills.note(config, other, " - ", "gap", "")
    with pytest.raises(skills.SkillError, match="The verdict must be one of"):
        skills.note(config, other, "Routing", "great", "")


def test_buddy_sees_the_map_by_state_and_the_items_never_checked(home):
    notes(
        home,
        ("KV cache memory", "gap", 15, {}),
        ("Self-attention", "strong", 15, {}),
        ("Least squares", "studied", 15, {}),
    )
    assert skills.describe(built(home), WHEN) == [
        "Skill map, from reviews, interviews and your notes (reuse these names):",
        "- Gaps: KV cache memory.",
        "- Not checked yet: Least squares.",
        "- Solid: Self-attention.",
        "- Plan items done but never checked: W1-K2 Tokenization; W1-K4 Tokenization.",
    ]


def test_a_broken_plan_leaves_the_rest_of_the_map(home):
    (home / "plan.md").write_text("# Nothing here\n")
    notes(home, ("Routing", "gap", 15, {}))
    data = skill_map(home)
    assert [area["name"] for area in data["areas"]] == ["Your skills"]
    assert data["skills"][0]["state"] == "gap"


def test_the_map_at_a_time_ignores_later_checks(home):
    notes(home, ("Self-attention", "strong", 15, {}))
    earlier = skill_map(home, WHEN - timedelta(days=3))
    assert by_id(earlier)["self-attention"]["state"] == "new"
