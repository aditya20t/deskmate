"""How well something is remembered, by the FSRS memory model
(https://github.com/open-spaced-repetition).

A memory is its stability, the days until the chance of recalling it falls to 90%, and its
difficulty. Both are worked out from every check so far, so nothing but the checks is kept, and
each topic comes back just before it would likely be forgotten.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

from fsrs import Card as Memory
from fsrs import Rating, Scheduler

# How a check went: right without help, partly or with a hint, or not at all.
RATINGS = {"strong": Rating.Good, "shaky": Rating.Hard, "gap": Rating.Again}
# Reviews are by the day, so no reviews minutes apart, and no random spread of the days.
_SCHEDULER = Scheduler(learning_steps=(), relearning_steps=(), enable_fuzzing=False)
RETENTION = _SCHEDULER.desired_retention  # below this chance of recall, it is slipping
# The most days a weak answer counts as remembered. On something known for months, FSRS would wait
# over a week after a miss, and a month after "hard", which it takes as recalled. Here a gap was
# taught on the spot and needs to stick, and a shaky answer was only partly right or needed a hint.
_AT_MOST = {"gap": 1.0, "shaky": 7.0}


def after(checks: Iterable[tuple[datetime, str]]) -> Memory:
    """The memory these checks leave, each a time and one of RATINGS, oldest first."""
    memory = Memory()
    for at, verdict in checks:
        memory, _ = _SCHEDULER.review_card(memory, RATINGS[verdict], at.astimezone(UTC))
        if most := _AT_MOST.get(verdict):
            memory.stability = min(memory.stability or most, most)
    return memory


def chance(memory: Memory, when: datetime) -> float:
    """How likely it is recalled at ``when``."""
    return _SCHEDULER.get_card_retrievability(memory, when.astimezone(UTC))


def due(memory: Memory, when: datetime) -> date:
    """The day it comes back, in the time zone of ``when``: when the chance of recalling it falls
    to RETENTION, which is what stability counts, and never the same day."""
    last = memory.last_review or when
    wait = timedelta(days=max(1, round(memory.stability or 0)))
    return last.astimezone(when.tzinfo).date() + wait
