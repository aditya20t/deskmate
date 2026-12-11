import json
from datetime import date, timedelta

import pytest

from study_app import days
from study_app.chats import Chat, ChatStore
from study_app.config import load_config

TODAY = date(2026, 12, 11)  # a Friday

CONFIG = """
[deck]
file = "cards.md"

[[lanes]]
id = "dsa"
name = "DSA"
file = "plan.md"
section = "DSA"
read_only = true

[[lanes]]
id = "nlp"
name = "NLP"
file = "nlp.md"

[activity]
journal = "journal"
logs = ["log.md"]

[profiles]
leetcode = "alice"
"""

PLAN = """# Plan

## DSA

- [x] C1-D6 Two pointers: [Two Sum II](https://leetcode.com/problems/two-sum-ii/) (M)
- [ ] C1-D7 Sliding window: [Longest](https://leetcode.com/problems/longest-substring/) (M)
- [ ] C1-D8 Stack: [Valid Parentheses](https://leetcode.com/problems/valid-parentheses/) (E)
"""

NLP = """# NLP

- [ ] Karpathy: the GPT tokenizer video
- [ ] BPE from scratch
"""


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".study-app").mkdir()
    (tmp_path / ".study-app" / "config.toml").write_text(CONFIG)
    (tmp_path / "cards.md").write_text("# Deck\n")
    (tmp_path / "plan.md").write_text(PLAN)
    (tmp_path / "nlp.md").write_text(NLP)
    (tmp_path / "journal").mkdir()
    (tmp_path / "log.md").write_text("| Date | Done |\n|---|---|\n")
    return tmp_path


def config(home):
    return load_config(home)


def day(back: int) -> date:
    return TODAY - timedelta(days=back)


def rate(home, when: date, times: int = 1) -> None:
    lines = [
        json.dumps({"at": f"{when}T09:00:00+05:30", "card": f"C{n}", "result": "right"})
        for n in range(times)
    ]
    with (home / ".study-app" / "reviews.jsonl").open("a") as log:
        log.write("".join(line + "\n" for line in lines))


def chat(home, when: date, **meta) -> None:
    message = {"role": "learner", "text": "hi", "at": f"{when}T20:00:00+05:30"}
    record = Chat.new("A chat", meta=meta)
    record.messages.append(message)
    ChatStore(home / ".study-app" / "chats").save(record)


def leetcode_cache(home, daily: dict[str, int], accepted: list[str] = ()) -> None:
    folder = home / ".study-app" / "cache" / "profiles"
    folder.mkdir(parents=True, exist_ok=True)
    entry = {"fetchedAt": "2026-12-11T08:00:00+05:30", "daily": daily, "accepted": list(accepted)}
    (folder / "leetcode-alice.json").write_text(json.dumps(entry))


def test_a_quiet_week(home):
    check = days.check_in(config(home), TODAY)
    assert check["yesterday"] == {"date": "2026-12-10", "studied": False}
    assert (check["lastStudied"], check["streak"], check["studiedToday"]) == (None, 0, False)
    assert [entry["date"] for entry in check["week"]] == [str(day(n)) for n in range(6, -1, -1)]
    assert not any(entry["studied"] for entry in check["week"])
    assert (check["plan"], check["previous"], check["recent"]) == (None, None, [])


def test_every_kind_of_study_counts_but_planning_does_not(home):
    rate(home, day(1))
    chat(home, day(2))
    (home / "journal" / f"{day(3)}-attention.md").write_text("notes")
    (home / "log.md").write_text(f"| Date | Done |\n|---|---|\n| {day(5)} | C1-D6 |\n")
    leetcode_cache(home, {str(day(6)): 2, str(day(4)): 0})
    chat(home, TODAY, checkIn=True)  # talking about the plan is not studying

    check = days.check_in(config(home), TODAY)
    studied = [entry["studied"] for entry in check["week"]]
    assert studied == [True, True, False, True, True, True, False]
    assert check["yesterday"]["studied"] and not check["studiedToday"]
    assert (check["lastStudied"], check["streak"]) == (str(day(1)), 3)


def test_the_streak_includes_today_once_studied(home):
    rate(home, day(1))
    rate(home, TODAY)
    assert days.check_in(config(home), TODAY)["streak"] == 2


def test_a_plan_finds_lane_items_by_code_title_or_lane_name(home):
    plan = days.save_plan(
        config(home),
        TODAY,
        [
            {"kind": "lane", "lane": "DSA", "item": "c1-d7", "minutes": 40},
            {"kind": "lane", "lane": "nlp", "item": "karpathy: the gpt tokenizer video"},
            {"kind": "reviews", "cards": 12, "minutes": 15},
            {"kind": "task", "text": "  Read   the BPE section  ", "minutes": 500},
        ],
        start="8 pm",
        note="C1-D8 moves to tomorrow.",
        chat="abc",
    )
    assert [item["text"] for item in plan["items"]] == [
        "DSA: C1-D7 Sliding window",
        "NLP: Karpathy: the GPT tokenizer video",
        "Review 12 cards",
        "Read the BPE section",
    ]
    assert [item["minutes"] for item in plan["items"]] == [40, 30, 15, days.MAX_MINUTES]
    assert (plan["done"], plan["total"], plan["minutes"]) == (0, 4, 325)
    assert (plan["start"], plan["note"], plan["chat"]) == (
        "8 pm",
        "C1-D8 moves to tomorrow.",
        "abc",
    )
    saved = json.loads((home / ".study-app" / "days" / "2026-12-11.json").read_text())
    assert "done" not in saved["items"][0]  # worked out each time, never stored for lane items
    assert days.load_plan(config(home), TODAY)["items"][1]["lane"] == "nlp"


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"kind": "lane", "lane": "math", "item": "x"}, 'There is no lane "math". The lanes are'),
        ({"kind": "lane", "lane": "dsa", "item": "C9-D9"}, 'DSA has no item "C9-D9"'),
        ({"kind": "lane", "lane": "dsa", "item": "C1-D6"}, "C1-D6 Two pointers is already done"),
        ({"kind": "task", "text": " "}, "A task needs text"),
        ({"kind": "lecture"}, "An item's kind is one of lane, reviews, task"),
    ],
)
def test_a_plan_the_app_cannot_keep_is_refused(home, item, message):
    with pytest.raises(days.PlanError, match=message):
        days.save_plan(config(home), TODAY, [item])
    assert not (home / ".study-app" / "days").exists()


def test_a_plan_is_neither_empty_nor_endless(home):
    with pytest.raises(days.PlanError, match="at least one"):
        days.save_plan(config(home), TODAY, [])
    with pytest.raises(days.PlanError, match="8 items at most"):
        days.save_plan(config(home), TODAY, [{"kind": "task", "text": "x"}] * 9)


def test_items_tick_themselves_as_the_work_gets_done(home):
    items = [
        {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 40},
        {"kind": "lane", "lane": "dsa", "item": "C1-D8", "minutes": 20},
        {"kind": "reviews", "cards": 2, "minutes": 10},
        {"kind": "task", "text": "Watch 20 minutes", "minutes": 20},
    ]
    days.save_plan(config(home), TODAY, items)
    rate(home, day(1), times=5)  # yesterday's reviews don't count for today
    rate(home, TODAY)
    (home / "plan.md").write_text(PLAN.replace("- [ ] C1-D7", "- [x] C1-D7"))
    leetcode_cache(home, {}, ["https://leetcode.com/problems/valid-parentheses/"])

    plan = days.check_in(config(home), TODAY)["plan"]
    assert [item["done"] for item in plan["items"]] == [True, True, False, False]

    rate(home, TODAY)
    plan = days.set_task_done(config(home), TODAY, 3, True)
    assert [item["done"] for item in plan["items"]] == [True, True, True, True]
    assert plan["done"] == 4
    with pytest.raises(days.PlanError, match="ticks itself"):
        days.set_task_done(config(home), TODAY, 0, True)
    with pytest.raises(days.PlanError, match="no plan"):
        days.set_task_done(config(home), day(1), 0, True)


def test_a_new_plan_carries_over_what_was_left_without_piling_up(home):
    days.save_plan(
        config(home),
        day(3),
        [
            {"kind": "lane", "lane": "dsa", "item": "C1-D7"},
            {"kind": "task", "text": "Watch the tokenizer video"},
            {"kind": "reviews", "cards": 10},
        ],
    )
    days.save_plan(
        config(home),
        day(1),
        [
            {"kind": "lane", "lane": "dsa", "item": "C1-D7"},
            {"kind": "task", "text": "Watch the tokenizer video"},
            {"kind": "task", "text": "Read a blog post"},
        ],
    )
    days.set_task_done(config(home), day(1), 1, True)

    plan = days.save_plan(
        config(home),
        TODAY,
        [
            {"kind": "lane", "lane": "dsa", "item": "C1-D7"},
            {"kind": "task", "text": "watch the tokenizer video"},
            {"kind": "task", "text": "Read a blog post"},
            {"kind": "reviews", "cards": 10},
        ],
    )
    carried = [item.get("carried") for item in plan["items"]]
    # C1-D7 was first planned three days ago; the video was done yesterday; reviews never carry.
    assert carried == [str(day(3)), None, str(day(1)), None]


def test_remaking_todays_plan_keeps_ticked_tasks(home):
    days.save_plan(config(home), TODAY, [{"kind": "task", "text": "Warm up"}])
    days.set_task_done(config(home), TODAY, 0, True)
    plan = days.save_plan(
        config(home),
        TODAY,
        [{"kind": "task", "text": "Warm up"}, {"kind": "task", "text": "Deep work"}],
    )
    assert [item["done"] for item in plan["items"]] == [True, False]


def test_a_damaged_plan_reads_as_none(home):
    folder = home / ".study-app" / "days"
    folder.mkdir(parents=True)
    (folder / f"{TODAY}.json").write_text("{not json")
    (folder / f"{day(1)}.json").write_text(json.dumps({"items": "nope"}))
    check = days.check_in(config(home), TODAY)
    assert (check["plan"], check["previous"]) == (None, None)


def test_the_tutor_reads_the_check_in_in_a_few_lines(home):
    rate(home, day(4))
    days.save_plan(
        config(home),
        day(2),
        [
            {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 40},
            {"kind": "task", "text": "Watch the video", "minutes": 20},
        ],
        start="7 pm",
    )
    lines = days.describe(days.check_in(config(home), TODAY))
    assert lines == [
        "Study days: studied on 1 of the last 6 days (Mon 12-07). Nothing logged for 3 days, "
        "since Mon 12-07. Today: nothing logged yet.",
        "No plan for today yet.",
        "Plans made in the last 6 days (1): Wed 12-09 (start 7 pm): 0 of 2 done, nothing logged "
        "that day.",
        "Left from the last plan (Wed 12-09): DSA: C1-D7 Sliding window; Watch the video.",
    ]

    rate(home, day(1))
    days.save_plan(
        config(home),
        TODAY,
        [{"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 30}],
        start="9 am",
        note="Dropped the video.",
    )
    lines = days.describe(days.check_in(config(home), TODAY))
    assert lines[0].endswith("Studied yesterday. Today: nothing logged yet.")
    assert lines[1] == (
        "Today's plan (start 9 am): 0 of 1 done, about 30 min. [ ] DSA: C1-D7 Sliding window "
        "(30 min, carried over from Wed 12-09). Note: Dropped the video."
    )


def test_the_tutor_sees_how_long_an_item_has_slipped(home):
    items = [
        {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 40},
        {"kind": "task", "text": "Watch the video", "minutes": 20},
    ]
    days.save_plan(config(home), day(2), items, start="8 pm")
    days.save_plan(config(home), day(1), items[:1], start="8 pm")
    days.save_plan(config(home), day(6), items[1:], start="7 pm")
    rate(home, day(6))
    days.save_plan(config(home), day(9), items[1:], start="7 pm")  # more than a week ago
    lines = days.describe(days.check_in(config(home), TODAY))
    assert lines[2:] == [
        "Plans made in the last 6 days (3): Sat 12-05 (start 7 pm): 0 of 1 done; "
        "Wed 12-09 (start 8 pm): 0 of 2 done, nothing logged that day; "
        "Thu 12-10 (start 8 pm): 0 of 1 done, nothing logged that day.",
        "Left from the last plan (Thu 12-10): DSA: C1-D7 Sliding window (first planned Wed 12-09).",
    ]
