from datetime import date, datetime, timedelta

from deskmate import memory

WHEN = datetime(2026, 12, 10, 21, 30).astimezone()


def checks(*verdicts, every=1):
    """Checks ``every`` so many days apart, the last of them at WHEN."""
    first = len(verdicts) - 1
    return [(WHEN - timedelta(days=(first - n) * every), v) for n, v in enumerate(verdicts)]


def test_a_better_answer_comes_back_later():
    due = {v: memory.due(memory.after(checks(v)), WHEN) for v in ("gap", "shaky", "strong")}
    assert date(2026, 12, 11) <= due["gap"] <= due["shaky"] < due["strong"]


def test_each_right_answer_waits_longer_and_a_miss_starts_over():
    once = memory.after([(WHEN, "strong")])
    later = datetime.combine(memory.due(once, WHEN), WHEN.time()).astimezone()
    twice = memory.after([(WHEN, "strong"), (later, "strong")])
    assert memory.due(twice, WHEN) - later.date() > later.date() - WHEN.date()
    missed = memory.after([(WHEN, "strong"), (later, "gap")])
    assert memory.due(missed, WHEN) <= later.date() + timedelta(days=2)
    assert missed.stability < once.stability


def test_a_shaky_answer_comes_back_within_a_week_however_well_it_was_known():
    known = checks("strong", "strong", "strong", "shaky", every=20)
    assert memory.due(memory.after(known), WHEN) == WHEN.date() + timedelta(days=7)
    later = WHEN + timedelta(days=7)
    again = memory.after([*known, (later, "strong")])
    assert memory.due(again, later) > later.date() + timedelta(days=7)


def test_a_gap_comes_back_the_next_day_however_well_it_was_known():
    known = checks("strong", "strong", "strong", "gap", every=20)
    assert memory.due(memory.after(known), WHEN) == WHEN.date() + timedelta(days=1)


def test_the_chance_of_recall_falls_to_the_target_by_the_day_it_is_due():
    kept = memory.after(checks("strong", "strong", every=3))
    assert memory.chance(kept, WHEN) > 0.99
    due = datetime.combine(memory.due(kept, WHEN), WHEN.time()).astimezone()
    assert abs(memory.chance(kept, due) - memory.RETENTION) < 0.02
