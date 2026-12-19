"""What Review asks about, when, and what Buddy is told of it."""

import json
from datetime import date, datetime, timedelta

import pytest

from deskmate import review, skills
from deskmate.chats import Chat, ChatStore
from deskmate.config import load_config

WHEN = datetime(2026, 12, 16, 12, 0).astimezone()

CONFIG = """
[review]
topics_a_day = 3

[[lanes]]
id = "concepts"
name = "Concepts"
file = "plan.md"
section = "Concepts"
resources = "links.json"

[[lanes]]
id = "dsa"
name = "DSA"
file = "plan.md"
section = "DSA"
"""

PLAN = """# Plan

## Concepts

- [x] C1-K1 Self-attention: Q, K and V
- [x] C1-K2 Tokenization: BPE
- [ ] C1-K3 KV cache: memory

## DSA

- [x] C1-D1 Two pointers: pairs
- [x] C1-D2 Stack: brackets
- [x] C1-D3 Tokenization
"""


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".deskmate").mkdir()
    (tmp_path / ".deskmate" / "config.toml").write_text(CONFIG)
    (tmp_path / "plan.md").write_text(PLAN)
    (tmp_path / "links.json").write_text(
        json.dumps({"C1-K2": {"watch": [{"title": "BPE video", "url": "https://example.com/bpe"}]}})
    )
    return tmp_path


def days_done(config):
    return review.days_done(config, ChatStore(config.chats).list())


def notes(home, *entries):
    """Buddy's notes, each as (skill, verdict, day in December, extra fields)."""
    lines = [
        json.dumps({"at": f"2026-12-{day:02d}T09:00:00", "skill": name, "verdict": verdict} | extra)
        for name, verdict, day, extra in entries
    ]
    (home / ".deskmate" / "skills.jsonl").write_text("".join(line + "\n" for line in lines))


def save(home, chat, *messages, day=14):
    """Save a chat with these messages, each as (role, text)."""
    for role, text in messages:
        at = f"2026-12-{day:02d}T09:00:00"
        chat.messages.append(
            {"role": "learner", "text": text, "at": at}
            if role == "learner"
            else {"role": "tutor", "state": "done", "parts": [{"kind": "text", "text": text}]}
        )
    ChatStore(load_config(home).chats).save(chat)
    return chat


def built(home, when=WHEN):
    return skills.build(load_config(home), when)


def overview(home, when=WHEN):
    return review.overview(load_config(home), built(home, when), when)


def names(home, when=WHEN):
    return [topic["name"] for topic in overview(home, when)["topics"]]


def start(home, *keys, when=WHEN):
    """A review chat of these topics, or of what is due, as Buddy's start makes it."""
    config = load_config(home)
    topics = review.choose(config, built(home, when), when, keys)
    chat = Chat.new(
        "Review", "review", {"review": review.plan(topics, when.date(), is_due=not keys)}
    )
    ChatStore(config.chats).save(chat)
    return chat


def finish(home, chat, number, verdict, when=WHEN, **said):
    topic = review.finish(load_config(home), chat, number, verdict, when, **said)
    ChatStore(load_config(home).chats).save(chat)
    return topic


def test_weak_topics_come_first_and_one_never_checked_still_gets_a_place(home):
    notes(
        home,
        ("Heads", "strong", 1, {}),  # fading
        ("Masks", "gap", 14, {}),
        ("Routing", "shaky", 10, {}),
        ("Softmax", "strong", 15, {}),  # remembered, so not due
        ("Layer norm", "studied", 14, {}),
    )
    view = overview(home)
    assert [(t["name"], t["state"]) for t in view["topics"]] == [
        ("Masks", "gap"),
        ("Routing", "shaky"),
        ("Layer norm", "new"),  # Heads waits a day, so that new topics get in too
    ]
    assert (view["left"], view["minutes"], view["later"], view["more"]) == (3, 6, 5, 3)
    assert (view["chat"], view["done"]) == ("", [])
    assert view["nextDue"] == str(built(home).status["softmax"].due)


def test_done_plan_items_are_asked_latest_first_with_the_lanes_in_turn(home):
    (home / ".deskmate" / "config.toml").write_text(CONFIG.replace("= 3", "= 10"))
    view = overview(home)
    assert [(t["key"].split(":")[0], t["name"], t["where"]) for t in view["topics"]] == [
        (
            "item",
            "Tokenization",
            "C1-K2 in Concepts",
        ),  # C1-D3 has the same title, so it is asked once
        ("item", "Stack", "C1-D2 in DSA"),
        ("item", "Self-attention", "C1-K1 in Concepts"),
        ("item", "Two pointers", "C1-D1 in DSA"),
    ]
    assert view["topics"][0]["why"] == "Done in your plan, not checked yet."


def test_a_paper_read_with_buddy_is_asked_about_the_next_day(home):
    (home / "plan.md").write_text("")
    paper = Chat.new("LoRA", "paper", {"paper": "2106.09685", "title": "LoRA"})
    save(home, paper, ("learner", "Why low rank?"), ("buddy", "Because"), day=16)
    assert names(home) == []
    tomorrow = WHEN + timedelta(days=1)
    (topic,) = overview(home, tomorrow)["topics"]
    assert (topic["key"], topic["name"], topic["where"], topic["why"]) == (
        "paper:2106.09685",
        "LoRA",
        "a paper you read with Buddy",
        "Read yesterday, not checked yet.",
    )
    chat = start(home, when=tomorrow)
    finish(home, chat, 1, "strong", tomorrow, skill="Low-rank updates")
    status = built(home, tomorrow)
    assert status.skills["low-rank-updates"].papers == {"2106.09685"}
    later = overview(home, tomorrow + timedelta(days=30))["topics"]
    assert [(t["name"], t["where"]) for t in later] == [("Low-rank updates", "the paper LoRA")]


def test_what_was_never_studied_is_to_learn_and_never_asked(home):
    mock = Chat.new("Decoding", "mock", {"type": "concept", "state": "done"})
    mock.meta |= {
        "finished": "2026-12-15T18:00:00",
        "notes": [{"topic": "Beam search", "verdict": "gap", "note": "Not heard of it."}],
    }
    save(home, mock)
    view = overview(home)
    assert "Beam search" not in [t["name"] for t in view["topics"]]
    assert view["learn"] == [
        {
            "id": "beam-search",
            "name": "Beam search",
            "why": "Gap in your concept interview yesterday. Not heard of it.",
        }
    ]
    with_chat = save(
        home,
        Chat.new("Beam search", meta={"skill": {"id": "beam-search", "name": "Beam search"}}),
        ("learner", "What is it?"),
    )
    view = overview(home)
    assert view["learn"] == []
    topic = next(t for t in view["topics"] if t["name"] == "Beam search")
    assert topic["where"] == f"your chat {with_chat.title}"


def test_finishing_topics_moves_the_review_on_until_it_is_done(home):
    notes(home, ("Masks", "gap", 14, {}), ("Heads", "gap", 14, {}))
    chat = start(home)
    assert review.progress(chat).startswith("Topic 1 of 3 is open: Heads. ")
    first = finish(home, chat, 1, "strong", question="Why many?", note="Clear.")
    assert (first["verdict"], first["note"], first["skill"]) == ("strong", "Clear.", "Heads")
    assert date.fromisoformat(first["back"]) > WHEN.date()
    view = overview(home)
    assert (view["chat"], view["left"], view["minutes"]) == (chat.id, 2, 4)
    assert [t.get("verdict") for t in view["topics"]] == ["strong", None, None]
    assert [t["name"] for t in view["done"]] == ["Heads"]

    finish(home, chat, 2, "skipped")
    third = finish(home, chat, 3, "gap", skill="Byte pairs")
    assert third["back"] == str(WHEN.date() + timedelta(days=1))
    assert review.finished(chat)
    assert review.progress(chat) == "All 3 topics are finished."
    view = overview(home)
    assert (view["topics"], view["left"], view["chat"]) == ([], 0, "")
    # The rest is there if they want more, but not what they left for another day.
    assert view["later"] == view["more"] == 3
    assert "Masks" not in [t.name for t in review.due(built(home), WHEN)]
    assert "Masks" in names(home, WHEN + timedelta(days=1))
    assert days_done(load_config(home)) == {"2026-12-16"}


def test_a_topic_cannot_be_finished_before_the_ones_ahead_of_it(home):
    notes(home, ("Masks", "gap", 14, {}), ("Heads", "gap", 14, {}))
    chat = start(home)
    with pytest.raises(review.ReviewError, match=r"isn't open yet\. Topic 1 of 3 is open: Heads"):
        finish(home, chat, 2, "strong")
    assert not any(topic.get("verdict") for topic in chat.meta["review"]["topics"])


def test_a_verdict_can_be_changed_and_only_the_last_counts(home):
    notes(home, ("Masks", "strong", 12, {}))
    chat = start(home, "skill:masks")
    weak = finish(home, chat, 1, "gap")
    fair = finish(home, chat, 1, "strong")
    assert fair["back"] > weak["back"]
    assert len(built(home).status["masks"].checks) == 2  # the 12th's, and one today


def test_an_item_becomes_the_skill_it_was_checked_on(home):
    chat = start(home)
    name = chat.meta["review"]["topics"][0]["name"]
    with pytest.raises(review.ReviewError, match=f'Give the skill you checked on "{name}"'):
        finish(home, chat, 1, "strong")
    topic = finish(home, chat, 1, "shaky", skill="Byte pair merges", question="What merges?")
    assert (topic["name"], topic["skill"]) == ("Tokenization", "Byte pair merges")
    (skill,) = built(home).skills.values()
    assert (skill.name, len(skill.units)) == ("Byte pair merges", 1)
    assert skill.evidence[0].question == "What merges?"
    ahead = WHEN + timedelta(days=20)
    due = review.due(built(home, ahead), ahead)
    assert due[0].where == "C1-K2 in Concepts"
    assert "Tokenization" not in [t.name for t in due if t.key.startswith("item:concepts")]


@pytest.mark.parametrize(("verdict", "place"), [("unstudied", "learn"), ("dropped", "out")])
def test_a_topic_they_have_not_studied_or_do_not_want_leaves_review(home, verdict, place):
    chat = start(home)
    topic = finish(home, chat, 1, verdict)
    assert topic["back"] is None
    (status,) = built(home).status.values()
    assert status.place == place
    later = WHEN + timedelta(days=60)
    assert "C1-K2 in Concepts" not in [t.where for t in review.due(built(home, later), later)]
    assert [t["name"] for t in overview(home)["learn"]] == (
        ["Tokenization"] if place == "learn" else []
    )


def test_a_wrong_number_or_verdict_is_explained(home):
    chat = start(home)
    with pytest.raises(review.ReviewError, match="topics 1 to 3"):
        finish(home, chat, 4, "gap")
    with pytest.raises(review.ReviewError, match="The verdict must be one of: strong, shaky, gap"):
        finish(home, chat, 1, "great")


def test_chosen_topics_are_reviewed_whether_due_or_not(home):
    notes(home, ("Masks", "strong", 15, {}), ("Heads", "gap", 14, {}))
    chosen = review.choose(load_config(home), built(home), WHEN, ["skill:masks", "skill:gone"])
    assert [t.name for t in chosen] == ["Masks"]
    chat = start(home, "skill:masks")
    store = ChatStore(load_config(home).chats)
    assert review.current(store.list(), WHEN.date(), ["skill:masks"]).id == chat.id
    assert review.current(store.list(), WHEN.date()) is None  # it isn't the day's review
    assert overview(home)["chat"] == ""
    finish(home, chat, 1, "strong")
    assert days_done(load_config(home)) == set()
    assert review.current(store.list(), WHEN.date(), ["skill:masks"]) is None


def test_yesterdays_unfinished_review_starts_over_today(home):
    chat = start(home, when=WHEN - timedelta(days=1))
    assert overview(home)["chat"] == ""
    chats = ChatStore(load_config(home).chats).list()
    assert review.current(chats, WHEN.date()) is None
    assert review.current(chats, WHEN.date() - timedelta(days=1)).id == chat.id


def test_buddy_gets_the_material_behind_each_topic(home):
    study = Chat.new(
        "Studying C1-K3", meta={"item": {"lane": "concepts", "key": "", "code": "C1-K3"}}
    )
    save(
        home,
        study,
        ("learner", "Why cache keys?"),
        ("buddy", "Each new token looks back at every earlier key."),
        ("learner", "So V as well?"),
    )
    unit = {"lane": "concepts", "code": "C1-K3"}
    earlier = {"chat": study.id, "unit": unit, "topic": 1, "question": "What does it store?"}
    notes(home, ("KV cache", "gap", 14, {**earlier, "note": "Only keys."}))
    chat = start(home)
    brief = review.brief(load_config(home), built(home), chat, WHEN)
    assert brief.splitlines()[:4] == [
        "1. KV cache (studied in: C1-K3 in Concepts)",
        "   Ask: the central idea, as one plain why, how or what question. No twist, no what-if.",
        "   How it stands: gap. Gap in your review 2 days ago. Only keys.",
        '   - 2026-12-14, Review: gap. Only keys. You asked: "What does it store?"',
    ]
    assert f"Plan item C1-K3 KV cache: memory (in {home / 'plan.md'})" in brief
    assert "Tokenization" not in brief  # Buddy gets the next topic once this one is finished

    finish(home, chat, 1, "strong")
    tokens = review.brief(load_config(home), built(home), chat, WHEN)
    assert tokens.splitlines()[0] == "2. Tokenization (studied in: C1-K2 in Concepts)"
    assert "Watch: BPE video (https://example.com/bpe)" in tokens
    finish(home, chat, 2, "skipped")
    finish(home, chat, 3, "skipped")
    assert review.brief(load_config(home), built(home), chat, WHEN) == ""


def test_buddy_asks_a_new_angle_only_on_what_they_know(home):
    notes(home, ("KV cache", "strong", 12, {}), ("Masks", "shaky", 12, {}))
    chat = start(home, "skill:kv-cache", "skill:masks")
    masks = review.brief(load_config(home), built(home), chat, WHEN)
    finish(home, chat, 1, "strong")
    cache = review.brief(load_config(home), built(home), chat, WHEN)
    assert cache.splitlines()[1].startswith("   Ask: a new angle on it")
    assert masks.splitlines()[1].startswith("   Ask: the central idea")


def test_buddy_sees_the_end_of_the_lesson_a_topic_came_from(home):
    item = {"lane": "concepts", "key": "", "code": "C1-K2"}
    lesson = Chat.new("Studying C1-K2", meta={"item": item})
    save(
        home,
        lesson,
        ("learner", "How does BPE start?"),
        ("buddy", "x" * 2_000 + " From single bytes."),
        ("learner", "Then it merges the commonest pair."),
    )
    chat = start(home)
    brief = review.brief(load_config(home), built(home), chat, WHEN)
    excerpt = brief.split("<lesson>\n")[1].split("\n   </lesson>")[0]
    assert excerpt.endswith("From single bytes.\nLearner: Then it merges the commonest pair.")
    assert len(excerpt) <= 1_500
    assert 'in the chat "Studying C1-K2"' in brief


def test_the_snapshot_says_what_is_due_weak_and_to_learn(home):
    notes(
        home,
        ("Masks", "gap", 14, {"note": "Mixed up the axis."}),
        ("Old", "gap", 1, {}),
        ("Beams", "unstudied", 15, {"chat": "r", "topic": 1}),
    )
    lines = review.describe(load_config(home), built(home), WHEN)
    assert lines == [
        "Today's review: 3 topics left, about 6 minutes, not started: Old; Masks; Tokenization.",
        "Weak lately, weakest first:",
        "- Old: Gap when Buddy checked it 2 weeks ago.",
        "- Masks: Gap when Buddy checked it 2 days ago. Mixed up the axis.",
        "To learn first (not studied yet, so Review doesn't ask about them):",
        "- Beams: You said you haven't studied it yet.",
    ]


def test_progress_counts_checks_and_the_cards_rated_before(home):
    cards = [
        {"at": "2026-12-01T09:00:00+05:30", "card": "C1", "result": "right"},
        {"at": "2026-12-01T09:01:00+05:30", "card": "C2", "result": "missed"},
        {"at": "2026-12-01T09:02:00+05:30", "card": "C2", "result": "undo"},
        {"at": "2026-12-02T09:00:00+05:30", "card": "C2", "result": "partly"},
        {"at": "2026-12-03T09:00:00+05:30", "card": "C2", "result": "retired"},
    ]
    log = "".join(json.dumps(entry) + "\n" for entry in cards)
    (home / ".deskmate" / "reviews.jsonl").write_text(log + "broken\n")
    notes(
        home,
        ("Masks", "strong", 14, {"chat": "r", "topic": 1}),
        ("Heads", "gap", 14, {}),  # checked while studying, so not a review
        ("Beams", "unstudied", 14, {"chat": "r", "topic": 2}),
    )
    config = load_config(home)
    assert review.checks(config) == [
        {"day": "2026-12-01", "right": True},
        {"day": "2026-12-02", "right": False},
        {"day": "2026-12-14", "right": True},
    ]
    assert days_done(config) == {"2026-12-01", "2026-12-02"}
    strength = {each["key"]: each["count"] for each in review.strength(built(home), WHEN)}
    assert strength == {"new": 4, "week": 2, "month": 0, "longer": 0, "learn": 1}
