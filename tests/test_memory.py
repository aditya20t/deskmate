from datetime import date, datetime, timedelta

from deskmate import memory
from deskmate.cards import parse_deck

WHEN = datetime(2026, 12, 10, 21, 30).astimezone()


def card(schedule):
    return parse_deck(f"### C1 | nlp | heads\nQ: q\nA: a\n{schedule}\n").cards[0]


def test_a_new_card_starts_from_its_first_grade():
    new = memory.recall(card("Due: 2026-12-10"), None, WHEN)
    assert new.stability is None
    waits = memory.waits(new, WHEN)
    assert waits["missed"] == 1
    assert waits["missed"] <= waits["partly"] <= waits["right"]


def test_a_card_from_the_boxes_starts_as_known_for_its_boxs_wait():
    early = memory.recall(card("Box: 1 | Due: 2026-12-10"), None, WHEN)
    late = memory.recall(card("Box: 5 | Due: 2026-12-10"), None, WHEN)
    assert (early.stability, late.stability) == (1.0, 35.0)
    assert late.last_review.date() == date(2026, 11, 5)
    assert memory.waits(late, WHEN)["right"] > memory.waits(early, WHEN)["right"]
    # a box past the last one counts as the last one
    assert memory.recall(card("Box: 9 | Due: 2026-12-10"), None, WHEN).stability == 35.0


def test_each_review_starts_from_the_memory_the_last_one_left():
    first = memory.recall(card("Due: 2026-12-10"), None, WHEN)
    due, kept = memory.review(first, "right", WHEN)
    assert due > WHEN.date()
    last = {"at": WHEN.isoformat(), "memory": kept}
    later = datetime.combine(due, WHEN.time(), WHEN.tzinfo)
    again = memory.recall(card(f"Due: {due}"), last, later)
    assert again.stability == kept["stability"]
    second, _ = memory.review(again, "right", later)
    assert (second - due) > (due - WHEN.date())  # each right answer waits longer
    missed, after_miss = memory.review(again, "missed", later)
    assert missed == due + timedelta(days=1)
    assert after_miss["stability"] < kept["stability"]


def test_a_broken_log_line_falls_back_to_the_card():
    broken = {"at": "not a time", "memory": {"stability": 4}}
    boxed = memory.recall(card("Box: 3 | Due: 2026-12-10"), broken, WHEN)
    assert boxed.stability == 7.0
    assert memory.recall(card("Due: 2026-12-10"), broken, WHEN).stability is None


def test_a_rating_logged_later_than_now_counts_as_now():
    future = {
        "at": (WHEN + timedelta(days=3)).isoformat(),
        "memory": {"stability": 3, "difficulty": 5},
    }
    recalled = memory.recall(card("Due: 2026-12-10"), future, WHEN)
    assert recalled.last_review == WHEN
    assert memory.waits(recalled, WHEN)["missed"] == 1
