import json
import re
from datetime import date, timedelta

import pytest

from deskmate import days
from deskmate.chats import Chat, ChatStore
from deskmate.config import ConfigError, load_config
from deskmate.views import lane_view

TODAY = date(2026, 12, 11)  # a Friday

CONFIG = """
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

[[lanes]]
id = "lessons"
name = "Lessons"
file = "lessons.md"
lessons = true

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
    (tmp_path / ".deskmate").mkdir()
    (tmp_path / ".deskmate" / "config.toml").write_text(CONFIG)
    (tmp_path / "plan.md").write_text(PLAN)
    (tmp_path / "nlp.md").write_text(NLP)
    (tmp_path / "journal").mkdir()
    (tmp_path / "log.md").write_text("| Date | Done |\n|---|---|\n")
    return tmp_path


def config(home):
    return load_config(home)


def day(back: int) -> date:
    return TODAY - timedelta(days=back)


def reviewed(home, when: date, *, whole: bool = True) -> None:
    """A review of that day with two topics, both finished, or only the first."""
    topics = [{"key": f"skill:s{n}", "name": f"S{n}", "where": "a chat"} for n in (1, 2)]
    for number, topic in enumerate(topics[: 2 if whole else 1], start=1):
        topic["verdict"] = "strong"
        entry = {"at": f"{when}T09:00:00", "skill": topic["name"], "verdict": "strong"}
        entry |= {"chat": f"review-{when}", "topic": number}
        with (home / ".deskmate" / "skills.jsonl").open("a") as log:
            log.write(json.dumps(entry) + "\n")
    plan = {"day": str(when), "due": True, "topics": topics}
    ChatStore(home / ".deskmate" / "chats").save(Chat.new("Review", "review", {"review": plan}))


def chat(home, when: date, **meta) -> None:
    message = {"role": "learner", "text": "hi", "at": f"{when}T20:00:00+05:30"}
    record = Chat.new("A chat", meta=meta)
    record.messages.append(message)
    ChatStore(home / ".deskmate" / "chats").save(record)


def leetcode_cache(home, daily: dict[str, int], accepted: list[str] = ()) -> None:
    folder = home / ".deskmate" / "cache" / "profiles"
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
    reviewed(home, day(1))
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
    reviewed(home, day(1))
    reviewed(home, TODAY)
    assert days.check_in(config(home), TODAY)["streak"] == 2


def test_a_plan_finds_lane_items_by_code_title_or_lane_name(home):
    plan = days.save_plan(
        config(home),
        TODAY,
        [
            {"kind": "lane", "lane": "DSA", "item": "c1-d7", "minutes": 40},
            {"kind": "lane", "lane": "nlp", "item": "karpathy: the gpt tokenizer video"},
            {"kind": "reviews", "minutes": 15},
            {"kind": "task", "text": "  Read   the BPE section  ", "minutes": 500},
        ],
        start="8 pm",
        note="C1-D8 moves to tomorrow.",
        chat="abc",
    )
    assert [item["text"] for item in plan["items"]] == [
        "DSA: C1-D7 Sliding window",
        "NLP: Karpathy: the GPT tokenizer video",
        "Review 1 topic",  # C1-D6 is done, and was never checked
        "Read the BPE section",
    ]
    assert [item["minutes"] for item in plan["items"]] == [40, 30, 15, days.MAX_MINUTES]
    assert (plan["done"], plan["total"], plan["minutes"]) == (0, 4, 325)
    assert (plan["start"], plan["note"], plan["chat"]) == (
        "8 pm",
        "C1-D8 moves to tomorrow.",
        "abc",
    )
    saved = json.loads((home / ".deskmate" / "days" / "2026-12-11.json").read_text())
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
    assert not (home / ".deskmate" / "days").exists()


def test_a_plan_is_neither_empty_nor_endless(home):
    with pytest.raises(days.PlanError, match="at least one"):
        days.save_plan(config(home), TODAY, [])
    with pytest.raises(days.PlanError, match="8 items at most"):
        days.save_plan(config(home), TODAY, [{"kind": "task", "text": "x"}] * 9)


def test_items_tick_themselves_as_the_work_gets_done(home):
    items = [
        {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 40},
        {"kind": "lane", "lane": "dsa", "item": "C1-D8", "minutes": 20},
        {"kind": "reviews", "minutes": 10},
        {"kind": "task", "text": "Watch 20 minutes", "minutes": 20},
    ]
    days.save_plan(config(home), TODAY, items)
    reviewed(home, day(1))  # yesterday's review doesn't count for today
    reviewed(home, TODAY, whole=False)
    (home / "plan.md").write_text(PLAN.replace("- [ ] C1-D7", "- [x] C1-D7"))
    leetcode_cache(home, {}, ["https://leetcode.com/problems/valid-parentheses/"])

    plan = days.check_in(config(home), TODAY)["plan"]
    assert [item["done"] for item in plan["items"]] == [True, True, False, False]

    reviewed(home, TODAY)
    plan = days.set_task_done(config(home), TODAY, 3, True)
    assert [item["done"] for item in plan["items"]] == [True, True, True, True]
    assert plan["done"] == 4
    with pytest.raises(days.PlanError, match="ticks itself"):
        days.set_task_done(config(home), TODAY, 0, True)
    with pytest.raises(days.PlanError, match="no plan"):
        days.set_task_done(config(home), day(1), 0, True)


def test_review_is_planned_only_when_something_is_left_to_review(home):
    (home / "plan.md").write_text(PLAN.replace("[x]", "[ ]"))
    item = {"kind": "reviews", "minutes": 10}
    with pytest.raises(days.PlanError, match="Nothing is left to review today"):
        days.save_plan(config(home), TODAY, [item])
    # Once it is done, a plan remade later that day can still show it.
    reviewed(home, TODAY)
    (made,) = days.save_plan(config(home), TODAY, [item])["items"]
    assert (made["text"], made["done"]) == ("Review", True)


def test_a_new_plan_carries_over_what_was_left_without_piling_up(home):
    days.save_plan(
        config(home),
        day(3),
        [
            {"kind": "lane", "lane": "dsa", "item": "C1-D7"},
            {"kind": "task", "text": "Watch the tokenizer video"},
            {"kind": "reviews"},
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
            {"kind": "reviews"},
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
    folder = home / ".deskmate" / "days"
    folder.mkdir(parents=True)
    (folder / f"{TODAY}.json").write_text("{not json")
    (folder / f"{day(1)}.json").write_text(json.dumps({"items": "nope"}))
    check = days.check_in(config(home), TODAY)
    assert (check["plan"], check["previous"]) == (None, None)


def test_the_tutor_reads_the_check_in_in_a_few_lines(home):
    reviewed(home, day(4))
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

    reviewed(home, day(1))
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
    reviewed(home, day(6))
    days.save_plan(config(home), day(9), items[1:], start="7 pm")  # more than a week ago
    lines = days.describe(days.check_in(config(home), TODAY))
    assert lines[2:] == [
        "Plans made in the last 6 days (3): Sat 12-05 (start 7 pm): 0 of 1 done; "
        "Wed 12-09 (start 8 pm): 0 of 2 done, nothing logged that day; "
        "Thu 12-10 (start 8 pm): 0 of 1 done, nothing logged that day.",
        "Left from the last plan (Thu 12-10): DSA: C1-D7 Sliding window (first planned Wed 12-09).",
    ]


LESSONS = """# Lessons

## Transformers

- [x] Attention basics: queries, keys and values (about 45 min)
- [ ] Positional encodings: sinusoidal, learned, RoPE (about 45 min)
- [ ] The transformer block: residuals, pre-norm, SwiGLU (about 45 min)
"""


def test_the_next_lesson_can_be_planned_by_name_and_ticks_itself(home):
    (home / "lessons.md").write_text(LESSONS)
    item = {"kind": "lane", "lane": "Lessons", "item": "positional encodings", "minutes": 45}
    plan = days.save_plan(config(home), TODAY, [item])
    assert plan["items"][0]["text"] == "Lessons: Positional encodings"
    with pytest.raises(days.PlanError, match="Attention basics is already done in Lessons"):
        days.save_plan(config(home), TODAY, [item | {"item": "Attention basics"}])
    (home / "lessons.md").write_text(LESSONS.replace("- [ ] Positional", "- [x] Positional"))
    assert days.check_in(config(home), TODAY)["plan"]["items"][0]["done"] is True


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ('[[lanes]]\nid = "more"\nname = "More"\nfile = "more.md"\nlessons = true\n', "Only one"),
        (None, 'Lane "lessons" holds lessons Buddy adds, so it cannot be read_only.'),
    ],
)
def test_one_lessons_lane_that_the_tutor_can_write(home, extra, message):
    settings = home / ".deskmate" / "config.toml"
    text = settings.read_text()
    if extra:
        text = text.replace("[activity]", extra + "\n[activity]")
    else:
        text = text.replace("lessons = true", "lessons = true\nread_only = true")
    settings.write_text(text)
    with pytest.raises(ConfigError, match=re.escape(message)):
        load_config(home)


def test_an_item_starts_with_its_lane_item_as_it_is_now(home):
    items = [
        {"kind": "reviews", "minutes": 10},
        {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 30},
        {"kind": "task", "text": "Watch the first 20 minutes", "minutes": 20},
    ]
    days.save_plan(config(home), TODAY, items)
    saved = days.load_plan(config(home), TODAY)["items"][1]["key"]
    (home / "plan.md").write_text(PLAN.replace("Sliding window", "Sliding windows"))
    item = days.start_item(config(home), TODAY, 1)
    assert (item["label"], item["code"]) == ("C1-D7 Sliding windows", "C1-D7")
    assert item["key"] == lane_view(config(home).lane("dsa"), frozenset())["next"]["key"] != saved
    assert days.start_item(config(home), TODAY, 2)["text"] == "Watch the first 20 minutes"
    for index, message in ((0, "Review page"), (3, "no longer on today's plan")):
        with pytest.raises(days.PlanError, match=message):
            days.start_item(config(home), TODAY, index)


def test_an_item_keeps_its_chat_when_the_plan_is_remade(home):
    lane = {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 30}
    task = {"kind": "task", "text": "Warm up", "minutes": 10}
    days.save_plan(config(home), TODAY, [lane, task])
    item = days.start_item(config(home), TODAY, 0)
    days.remember_chat(config(home), TODAY, 0, item, "chat-1")
    remade = days.save_plan(config(home), TODAY, [task, lane])
    assert [item.get("chat") for item in remade["items"]] == [None, "chat-1"]
    days.remember_chat(config(home), TODAY, 0, item, "chat-2")  # that item has moved
    assert days.load_plan(config(home), TODAY)["items"][0].get("chat") is None


def test_the_tutor_ticks_a_task_by_its_text(home):
    items = [
        {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 30},
        {"kind": "task", "text": "Watch the first 20 minutes", "minutes": 20},
        {"kind": "task", "text": "Read section 3", "minutes": 20},
    ]
    days.save_plan(config(home), TODAY, items)
    plan = days.tick_task(config(home), TODAY, "watch the first 20 minutes", True)
    assert [item["done"] for item in plan["items"]] == [False, True, False]
    plan = days.tick_task(config(home), TODAY, "section 3", True)
    assert [item["done"] for item in plan["items"]] == [False, True, True]
    plan = days.tick_task(config(home), TODAY, "Read section 3", False)
    assert [item["done"] for item in plan["items"]] == [False, True, False]
    message = (
        'Today\'s plan has no task "C1-D7". Its tasks: Watch the first 20 minutes; Read section 3.'
        " Lane and review items tick themselves."
    )
    with pytest.raises(days.PlanError, match=re.escape(message)):
        days.tick_task(config(home), TODAY, "C1-D7", True)
    with pytest.raises(days.PlanError, match="no plan for today"):
        days.tick_task(config(home), TODAY + timedelta(days=1), "Read section 3", True)


def piece_done(home, when: date, code: str, *, lane: str = "dsa", total: int = 2) -> None:
    """A chat for a lane's item, with its first piece finished that day."""
    made = [{"text": f"Part {n}", "done": ""} for n in range(1, total + 1)]
    made[0]["done"] = str(when)
    chat(home, when, item={"lane": lane, "key": "", "code": code}, pieces=made)


def test_one_piece_of_an_item_ticks_once_a_piece_is_finished_that_day(home):
    piece_done(home, day(1), "C1-D7")
    items = [
        {"kind": "lane", "lane": "dsa", "item": "C1-D7", "minutes": 15, "piece": True},
        {"kind": "lane", "lane": "dsa", "item": "C1-D8", "minutes": 40},
    ]
    plan = days.save_plan(config(home), TODAY, items)
    assert plan["items"][0]["text"] == "One piece of DSA: C1-D7 Sliding window"
    # The piece finished yesterday doesn't count for today.
    assert [item["done"] for item in plan["items"]] == [False, False]
    piece_done(home, TODAY, "C1-D7")
    piece_done(home, TODAY, "C1-D8")
    # A plan to finish an item isn't done by a piece of it.
    again = days.check_in(config(home), TODAY)["plan"]
    assert [item["done"] for item in again["items"]] == [True, False]
    assert again["done"] == 1
    # It stays done the day after, so it isn't carried over as missed.
    previous = days.check_in(config(home), TODAY + timedelta(days=1))["previous"]
    assert [item["done"] for item in previous["items"]] == [True, False]


def short(home, plan=None):
    chats = ChatStore(home / ".deskmate" / "chats").list()
    return days.short_sitting(config(home), plan, chats, frozenset())


def test_a_short_sitting_goes_to_the_plan_then_to_what_was_studied_last(home):
    first = short(home)
    assert (first["lane"], first["name"], first["piece"], first["minutes"]) == (
        "dsa",
        "C1-D7 Sliding window",
        "",
        15,
    )
    # An item under way comes before one not started, with its next piece.
    piece_done(home, day(1), "C1-D8")
    assert (short(home)["name"], short(home)["piece"]) == ("C1-D8 Stack", "Part 2")
    # Today's plan comes before both. Reviews and tasks on it have their own way in.
    items = [
        {"kind": "task", "text": "Watch the video", "minutes": 20},
        {"kind": "lane", "lane": "nlp", "item": "BPE from scratch", "minutes": 40},
    ]
    plan = days.save_plan(config(home), TODAY, items)
    assert (short(home, plan)["lane"], short(home, plan)["name"]) == ("nlp", "BPE from scratch")
    # Once that is done, it goes on with what was studied last.
    (home / "nlp.md").write_text(NLP.replace("[ ] BPE", "[x] BPE"))
    plan = days.check_in(config(home), TODAY)["plan"]
    assert short(home, plan)["name"] == "C1-D8 Stack"


def test_a_short_sitting_skips_an_item_that_only_waits_for_its_tick(home):
    piece_done(home, day(1), "C1-D7", total=1)
    assert short(home)["name"] == "C1-D8 Stack"


def test_there_is_no_short_sitting_once_every_item_is_done(home):
    for name in ("plan.md", "nlp.md"):
        (home / name).write_text((home / name).read_text().replace("[ ]", "[x]"))
    chat(home, day(1), item={"lane": "gone", "key": "x", "code": "Z1"})
    assert short(home) is None
