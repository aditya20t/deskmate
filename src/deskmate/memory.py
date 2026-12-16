"""When a card comes back, by the FSRS memory model (https://github.com/open-spaced-repetition).

A card's memory is its stability, the days until the chance of recalling it falls to 90%, and its
difficulty. Each rating in the review log keeps the memory it left, and the next rating starts
from there, so a card comes back just before it would likely be forgotten. A card last rated
before FSRS starts from its Leitner box, as if the box's wait had been just right.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fsrs import Card as Memory
from fsrs import Rating, Scheduler, State

from .cards import Card

# What the learner did: missed it, got part of it, or got it.
GRADES = {"missed": Rating.Again, "partly": Rating.Hard, "right": Rating.Good}
_LEITNER = (1, 3, 7, 16, 35)  # the days each box waited, before FSRS
_START_DIFFICULTY = 5.0  # the middle of FSRS's 1 to 10, for a card from the boxes
# Reviews are by the day, so no reviews minutes apart, and no random spread of the days.
_SCHEDULER = Scheduler(learning_steps=(), relearning_steps=(), enable_fuzzing=False)


def recall(card: Card, last: dict[str, Any] | None, when: datetime) -> Memory:
    """The card's memory at ``when``, from its last rating in the log (``last``), else its box."""
    kept = last.get("memory") if last else None
    if last and isinstance(kept, dict):
        try:
            return Memory(
                state=State.Review,
                stability=float(kept["stability"]),
                difficulty=float(kept["difficulty"]),
                last_review=min(datetime.fromisoformat(last["at"]), when).astimezone(UTC),
            )
        except (KeyError, TypeError, ValueError):
            pass  # a log line written by hand: go by the card itself
    if card.box is not None and card.due is not None:
        wait = _LEITNER[min(max(card.box, 1), len(_LEITNER)) - 1]
        reviewed = datetime.combine(card.due - timedelta(days=wait), time(12), when.tzinfo)
        return Memory(
            state=State.Review,
            stability=float(wait),
            difficulty=_START_DIFFICULTY,
            last_review=min(reviewed, when).astimezone(UTC),
        )
    return Memory()  # never rated: FSRS starts it from the first grade


def review(memory: Memory, grade: str, when: datetime) -> tuple[date, dict[str, float]]:
    """The day the card comes back after ``grade`` at ``when``, and the memory to log."""
    after, _ = _SCHEDULER.review_card(memory, GRADES[grade], when.astimezone(UTC))
    kept = {
        "stability": round(after.stability or 0.0, 4),
        "difficulty": round(after.difficulty or _START_DIFFICULTY, 4),
    }
    return after.due.astimezone(when.tzinfo).date(), kept


def waits(memory: Memory, when: datetime) -> dict[str, int]:
    """Days until the card comes back after each grade, to show on its buttons."""
    return {grade: (review(memory, grade, when)[0] - when.date()).days for grade in GRADES}
