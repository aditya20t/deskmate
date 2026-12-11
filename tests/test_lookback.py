import json
from datetime import date

import pytest

from deskmate import days, lookback
from deskmate.chats import Chat, ChatStore
from deskmate.config import load_config

CONFIG = """
[deck]
file = "cards.md"

[[phases]]
name = "Cycle 1"
start = 2026-11-30
end = 2026-12-13

[[phases]]
name = "Cycle 2"
start = 2026-12-14
end = 2026-12-27
"""


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".deskmate").mkdir()
    (tmp_path / ".deskmate" / "config.toml").write_text(CONFIG)
    (tmp_path / "cards.md").write_text("# Deck\n")
    return tmp_path


def config(home):
    return load_config(home)


def talk(name: str, *said: str) -> Chat:
    """A look-back chat: the app's opener, then whatever the learner said."""
    chat = Chat.new("Let's look back.", meta={"lookBack": name})
    chat.messages = [{"role": "learner", "text": "Let's look back.", "prompted": True}]
    chat.messages += [{"role": "learner", "text": text} for text in said]
    return chat


@pytest.mark.parametrize(
    ("today", "left"),
    [
        (date(2026, 12, 10), None),  # three days before the end: not yet
        (date(2026, 12, 11), 2),
        (date(2026, 12, 13), 0),
        (date(2026, 12, 19), -6),  # a weekend that slipped by still gets it
        (date(2026, 12, 20), None),
    ],
)
def test_a_look_back_is_offered_around_the_end_of_a_cycle(home, today, left):
    due = lookback.due(config(home), today, [])
    assert (due and due["daysLeft"]) == left
    if due:
        assert (due["name"], due["end"], due["next"], due["chat"]) == (
            "Cycle 1",
            "2026-12-13",
            "Cycle 2",
            "",
        )


def test_the_last_cycle_has_no_next_one(home):
    due = lookback.due(config(home), date(2026, 12, 26), [])
    assert (due["name"], due["next"]) == ("Cycle 2", "")


def test_it_continues_until_the_learner_has_talked_it_through(home):
    today = date(2026, 12, 12)
    started = talk("Cycle 1")
    assert lookback.due(config(home), today, [started])["chat"] == started.id
    assert lookback.due(config(home), today, [talk("Cycle 1", "Work got busy")]) is None
    assert lookback.due(config(home), today, [talk("Cycle 0", "Work got busy")]) is not None


def test_no_cycles_no_look_back(home):
    (home / ".deskmate" / "config.toml").write_text('[deck]\nfile = "cards.md"\n')
    assert lookback.due(config(home), date(2026, 12, 13), []) is None


def test_the_tutor_gets_the_cycle_in_numbers(home):
    log = [
        ("2026-12-01T21:00:00+05:30", "right"),
        ("2026-12-02T21:00:00+05:30", "missed"),
        ("2026-12-08T21:00:00+05:30", "right"),
        ("2026-11-20T21:00:00+05:30", "right"),  # before the cycle
    ]
    (home / ".deskmate" / "reviews.jsonl").write_text(
        "".join(json.dumps({"at": at, "card": "C1", "result": result}) + "\n" for at, result in log)
    )
    task = {"kind": "task", "text": "Warm up", "minutes": 10}
    days.save_plan(config(home), date(2026, 12, 8), [task])
    days.set_task_done(config(home), date(2026, 12, 8), 0, True)
    days.save_plan(config(home), date(2026, 12, 9), [task, task | {"text": "Read"}])
    mock = Chat.new("Attention", kind="mock", meta={"state": "done", "score": 6})
    mock.meta["finished"] = "2026-12-05T20:00:00+05:30"
    ChatStore(home / ".deskmate" / "chats").save(mock)
    assert lookback.describe(config(home), "Cycle 1", date(2026, 12, 11)) == [
        "Looking back at Cycle 1, Mon 11-30 to Sun 12-13 (14 days); 2 days are left.",
        "Next: Cycle 2, Mon 12-14 to Sun 12-27.",
        "Studied on 3 of the 12 days so far: Tue 12-01, Wed 12-02, Tue 12-08.",
        "Longest stretch without study: 5 days, Thu 12-03 to Mon 12-07.",
        "Day plans: 2 made, 1 fully done; 1 of 3 items done.",
        "Reviews: 3 cards rated, 2 right and 1 missed.",
        "Mock interviews finished: Attention (6/10).",
    ]
    after = lookback.describe(config(home), "Cycle 1", date(2026, 12, 15))
    assert after[0].endswith("(14 days); it ended 2 days ago.")
    assert lookback.describe(config(home), "Gone", date(2026, 12, 15)) == [
        'The cycle "Gone" is no longer in the settings.'
    ]


def test_looking_back_is_not_studying(home):
    store, day = ChatStore(home / ".deskmate" / "chats"), date(2026, 12, 9)
    for chat in (talk("Cycle 1", "Work got busy"), Chat.new("Explain RoPE")):
        chat.messages = [{"role": "learner", "text": "x", "at": "2026-12-09T20:00:00+05:30"}]
        store.save(chat)
        studied = days.studied_days(config(home), day, day)
        assert studied == (set() if chat.meta else {day})
