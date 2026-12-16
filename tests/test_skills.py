"""The skill map, built from cards, interviews and Buddy's notes."""

import json
from datetime import datetime, timedelta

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

CARDS = """# Deck

### C1 | nlp | Self-attention
Q: Why scale by the square root of d_k?
A: To keep the softmax out of saturation.
Box: 2 | Due: 2026-12-20

### C2 | nlp | KV cache memory
Q: What does the KV cache store?
A: Keys and values of past tokens.
Box: 1 | Due: 2026-12-17

### C3 | math | Bayes rule
Q: State Bayes' rule.
A: P(A|B) = P(B|A)P(A)/P(B).
Box: 1 | Due: 2026-12-17

### C4 | math | Least squares
Q: Solve min ||Ax - b||.
A: The normal equations.
Box: 1 | Due: 2026-12-30
"""

CONFIG = """
[deck]
file = "cards.md"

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
    (tmp_path / "cards.md").write_text(CARDS)
    (tmp_path / "plan.md").write_text(PLAN)
    return tmp_path


def rate(home, *ratings):
    """Card ratings, each as (card, "right" or "missed", day in December, answer)."""
    lines = [
        json.dumps(
            {"at": f"2026-12-{day:02d}T10:00:00", "card": card, "track": "nlp", "result": result}
            | ({"answer": answer} if answer else {})
        )
        for card, result, day, answer in ratings
    ]
    (home / ".deskmate" / "reviews.jsonl").write_text("\n".join(lines) + "\n")


def notes(home, *entries):
    """Buddy's notes, each as (skill, verdict, day in December, extra fields)."""
    lines = [
        json.dumps({"at": f"2026-12-{day:02d}T09:00:00", "skill": name, "verdict": verdict} | extra)
        for name, verdict, day, extra in entries
    ]
    (home / ".deskmate" / "skills.jsonl").write_text("\n".join([*lines, "not json"]) + "\n")


def item_chat(home, code: str, key: str = "", said: bool = True) -> Chat:
    """A chat started for a plan item; ``said`` says the learner wrote in it."""
    chat = Chat.new(
        f"Studying {code}", meta={"item": {"lane": "concepts", "key": key, "code": code}}
    )
    chat.messages = [{"role": "learner", "text": f"Let's study {code}.", "prompted": True}]
    if said:
        chat.messages.append({"role": "learner", "text": "What is it?"})
    ChatStore(load_config(home).chats).save(chat)
    return chat


def skill_map(home, when=WHEN):
    return skills.skill_map(load_config(home), when)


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
    rate(
        home,
        ("C1", "right", 14, ""),  # two days ago: still remembered
        ("C2", "missed", 15, "Only the keys"),
        ("C3", "right", 10, ""),  # six days ago, once: likely slipping
    )
    found = by_id(skill_map(home))
    assert {key: skill["state"] for key, skill in found.items()} == {
        "self-attention": "solid",
        "kv-cache-memory": "gap",
        "bayes-rule": "fading",
        "least-squares": "new",  # in the deck, never reviewed
    }
    assert found["kv-cache-memory"]["why"] == (
        'Missed card C2 yesterday. You answered: "Only the keys"'
    )
    assert found["kv-cache-memory"]["evidence"] == [
        {
            "at": "2026-12-15",
            "source": "card",
            "verdict": "gap",
            "what": "Card C2",
            "note": 'You answered: "Only the keys"',
            "link": None,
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
        "checks": 0,
        "why": "Card C4 is in your deck, not reviewed yet.",
        "last": None,
        "evidence": None,
    }


@pytest.mark.parametrize(
    ("results", "state", "why"),
    [
        (["missed", "right"], "shaky", "Right today, but not the check before. One more right"),
        (["right", "missed"], "shaky", "Missed card C1 today."),
        (["missed", "missed"], "gap", "Missed card C1 today."),
        (["missed", "right", "right"], "solid", "Right in 2 of 3 checks, the last today."),
        (["partly"], "shaky", "Partly right on card C1 today."),
        (["right", "partly"], "shaky", "Partly right on card C1 today."),
    ],
)
def test_one_check_after_a_miss_or_a_miss_after_right_answers_is_shaky(home, results, state, why):
    days = range(16 - len(results) + 1, 17)
    rate(home, *[("C1", result, day, "") for result, day in zip(results, days, strict=True)])
    skill = by_id(skill_map(home))["self-attention"]
    assert skill["state"] == state
    assert skill["why"].startswith(why)
    assert skill["checks"] == len(results)


def test_one_right_answer_after_a_shaky_one_is_still_shaky(home):
    notes(home, ("Self-attention", "shaky", 14, {}))
    rate(home, ("C1", "right", 15, ""))
    assert by_id(skill_map(home))["self-attention"]["state"] == "shaky"
    rate(home, ("C1", "right", 15, ""), ("C1", "right", 16, ""))
    assert by_id(skill_map(home))["self-attention"]["state"] == "solid"


def test_buddys_notes_and_interviews_are_checks_too(home):
    chat = item_chat(home, "W1-K3")
    notes(
        home,
        ("KV cache", "studied", 12, {"chat": chat.id, "note": "Walked through it."}),
        ("KV-cache", "shaky", 15, {"chat": chat.id, "note": "Forgot that V is cached too."}),
        ("Positional encoding", "studied", 13, {"chat": "gone", "track": "nlp"}),
        ("Broken", "great", 14, {}),  # not a verdict, so skipped
    )
    mock = Chat.new("Attention", kind="mock", meta={"type": "concept", "state": "done"})
    mock.meta |= {
        "from": chat.id,
        "finished": "2026-12-14T18:00:00",
        "notes": [{"topic": "kv cache", "verdict": "strong", "note": "Sized it right."}],
    }
    running = Chat.new("Later", kind="mock", meta={"type": "coding", "state": "running"})
    running.meta["notes"] = [{"topic": "Two pointers", "verdict": "gap", "note": "Hidden."}]
    store = ChatStore(load_config(home).chats)
    store.save(mock)
    store.save(running)

    data = skill_map(home)
    found = by_id(data)
    assert "two-pointers" not in found  # an interview's notes stay hidden until it is over
    cache = found["kv-cache"]
    assert (cache["name"], cache["state"], cache["checks"]) == ("KV cache", "shaky", 2)
    assert cache["why"] == "Shaky when Buddy checked it yesterday. Forgot that V is cached too."
    assert [
        (e["at"], e["source"], e["verdict"], e["what"], e["link"]) for e in cache["evidence"]
    ] == [
        ("2026-12-15", "chat", "shaky", "Studying W1-K3", f"/buddy/{chat.id}"),
        ("2026-12-14", "interview", "strong", "Concept interview", f"/interviews/{mock.id}"),
        ("2026-12-12", "chat", "studied", "Studying W1-K3", f"/buddy/{chat.id}"),
    ]
    # an interview set up from the item's chat belongs to the item, like the chat itself
    assert units(data)["W1-K3"]["skills"] == ["kv-cache"]
    studied = found["positional-encoding"]
    assert (studied["state"], studied["why"]) == ("new", "Studied 3 days ago, not checked yet.")
    assert studied["evidence"][0]["what"] == "A chat with Buddy"
    assert studied["evidence"][0]["link"] is None


def test_skills_belong_to_the_plan_items_they_came_from(home):
    chat = item_chat(home, "W1-K3", said=False)
    chat.messages.append(
        {
            "role": "tutor",
            "parts": [
                {"kind": "cards", "cards": [{"id": "C2", "removed": False}]},
                {"kind": "cards", "cards": [{"id": "C3", "removed": True}]},
            ],
        }
    )
    ChatStore(load_config(home).chats).save(chat)
    w1k3 = {"chat": chat.id, "unit": {"lane": "concepts", "code": "W1-K3"}}
    notes(
        home,
        ("Routing", "gap", 15, {"chat": "x", "unit": {"lane": "concepts", "code": "W2-K1"}}),
        # checked in the chat for W1-K3, but named like W1-K1, so filed under W1-K1
        ("Self-attention", "strong", 15, w1k3),
    )
    rate(home, ("C1", "right", 15, ""), ("C3", "missed", 15, ""))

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
        "title": "Self-attention",  # a card named like an item belongs to it
        "done": True,
        "state": "solid",
        "skills": ["self-attention"],
    }
    assert found["W1-K2"]["title"] == "Tokenization"  # a link is shown as its words
    assert (found["W1-K2"]["state"], found["W1-K2"]["skills"]) == ("new", [])  # done, never checked
    assert (found["W1-K3"]["state"], found["W1-K3"]["skills"]) == ("new", ["kv-cache-memory"])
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


def test_next_up_is_the_weakest_then_items_done_but_never_checked(home):
    rate(home, ("C2", "missed", 15, ""), ("C3", "right", 1, ""), ("C1", "right", 15, ""))
    data = skill_map(home)
    tokenization = units(data)["W1-K2"]["key"]
    assert data["next"] == {
        "skills": ["kv-cache-memory", "bayes-rule"],  # the gap, then the one fading
        "units": [tokenization],  # done but never checked
        "minutes": 15,
    }
    # practising them goes in the same order, whatever order the page sends them in
    picked = skills.practice(load_config(home), WHEN, data["next"]["skills"][::-1], [tokenization])
    assert (picked.skills, picked.units) == (data["next"]["skills"], [tokenization])
    # W1-K4 is also done and never checked, but has the same title, so it waits its turn
    rate(home, ("C1", "right", 15, ""))
    assert skill_map(home)["next"] == {"skills": [], "units": [tokenization], "minutes": 5}


def test_this_week_says_what_got_solid_started_fading_or_turned_out_weak(home):
    rate(
        home,
        ("C1", "right", 8, ""),  # solid a week ago, fading now
        ("C2", "right", 14, ""),  # new a week ago, solid now
        ("C3", "right", 5, ""),
        ("C3", "missed", 15, ""),  # fading a week ago, now shaky after a miss
    )
    assert skill_map(home)["week"] == [
        {"id": "bayes-rule", "from": "fading", "to": "shaky"},
        {"id": "kv-cache-memory", "from": "new", "to": "solid"},
        {"id": "self-attention", "from": "solid", "to": "fading"},
    ]


def test_with_no_plan_every_skill_is_shown_by_subject(home):
    (home / ".deskmate" / "config.toml").write_text('[deck]\nfile = "cards.md"\n')
    data = skill_map(home)
    assert [area["name"] for area in data["areas"]] == ["Your skills"]
    assert [group["name"] for group in data["areas"][0]["groups"]] == ["math", "nlp"]


def test_buddys_note_is_filed_under_the_item_its_chat_or_unit_names(home):
    config = load_config(home)
    chat = item_chat(home, "W1-K3")
    assert skills.note(config, chat, "KV cache", "gap", "Forgot V.") == "W1-K3"
    other = Chat.new("Free chat")
    assert skills.note(config, other, "Routing", "strong", "Good.", unit="mixture of experts") == (
        "W2-K1"
    )
    assert skills.note(config, other, "Bayes rule", "studied", "", track="math") == ""
    saved = [json.loads(line) for line in config.skill_log.read_text().splitlines()]
    assert [{k: v for k, v in entry.items() if k != "at"} for entry in saved] == [
        {
            "skill": "KV cache",
            "verdict": "gap",
            "note": "Forgot V.",
            "chat": chat.id,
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
    ]
    with pytest.raises(skills.SkillError, match='No plan item is called "W9"'):
        skills.note(config, other, "Routing", "gap", "", unit="W9")
    with pytest.raises(skills.SkillError, match="Name the skill in a few words"):
        skills.note(config, other, " - ", "gap", "")
    with pytest.raises(skills.SkillError, match="The verdict must be one of"):
        skills.note(config, other, "Routing", "great", "")


def test_buddy_sees_the_map_by_state_and_the_items_never_checked(home):
    rate(home, ("C2", "missed", 15, ""), ("C1", "right", 15, ""))
    assert skills.describe(load_config(home), WHEN) == [
        "Skill map, from cards, interviews and your notes (reuse these names):",
        "- Gaps: KV cache memory.",
        "- Not checked yet: Bayes rule; Least squares.",
        "- Solid: Self-attention.",
        "- Plan items done but never checked: W1-K2 Tokenization; W1-K4 Tokenization.",
    ]


def test_practice_takes_the_skills_and_items_still_on_the_map_weakest_first(home):
    rate(home, ("C1", "right", 1, ""), ("C2", "missed", 15, "the queries"))
    config = load_config(home)
    data = skills.skill_map(config, WHEN)
    tokenization = next(key for key, unit in _keys(data) if unit["code"] == "W1-K2")
    picked = skills.practice(
        config, WHEN, ["self-attention", "gone", "kv-cache-memory"], [tokenization, "nope"]
    )
    assert picked == skills.Practice(
        ["kv-cache-memory", "self-attention"],
        [tokenization],
        ["KV cache memory", "Self-attention", "Tokenization"],
    )
    brief = skills.practice_brief(config, WHEN, {"skills": picked.skills, "units": picked.units})
    assert brief.splitlines() == [
        '- KV cache memory: a gap, from 1 check. Missed card C2 yesterday. You answered: "the '
        'queries"',
        '  - 2026-12-15, Card C2: gap. You answered: "the queries"',
        '  - Its card C2 asks: "What does the KV cache store?"',
        "- Self-attention: fading, from 1 check. Right 2 weeks ago and not checked since, so it's "
        "likely slipping.",
        "  - 2026-12-01, Card C1: strong.",
        '  - Its card C1 asks: "Why scale by the square root of d_k?"',
        "- Plan item W1-K2 Tokenization: done, never checked. Note what you check here with unit "
        '"W1-K2".',
    ]


def _keys(data):
    return [
        (unit["key"], unit)
        for area in data["areas"]
        for group in area["groups"]
        for unit in group["units"]
    ]


def test_a_broken_deck_or_plan_leaves_the_rest_of_the_map(home):
    (home / "cards.md").unlink()
    (home / "plan.md").write_text("# Nothing here\n")
    notes(home, ("Routing", "gap", 15, {}))
    data = skill_map(home)
    assert [area["name"] for area in data["areas"]] == ["Your skills"]
    assert data["skills"][0]["state"] == "gap"


def test_ratings_remember_the_card_topic_after_the_card_is_gone(home):
    rate(home, ("C9", "missed", 15, ""))
    assert "c9" not in json.dumps(skill_map(home)["skills"]).lower()
    log = home / ".deskmate" / "reviews.jsonl"
    entry = {"at": "2026-12-15T10:00:00", "card": "C9", "topic": "Old idea", "result": "missed"}
    log.write_text(json.dumps(entry) + "\n")
    assert by_id(skill_map(home))["old-idea"]["state"] == "gap"


def test_the_map_at_a_time_ignores_later_checks(home):
    rate(home, ("C1", "right", 15, ""))
    earlier = skill_map(home, WHEN - timedelta(days=3))
    assert by_id(earlier)["self-attention"]["state"] == "new"
