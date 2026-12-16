"""What Review, Today, Progress and Buddy show of the deck: the cards due, the ones waiting for
their plan item, and how long each is likely remembered."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from . import memory, reviews
from .cards import Card, Deck, parse_deck
from .config import Config
from .files import StudyFileError, read_text
from .skills import moment
from .units import Units

# How long cards are likely remembered, for Progress, as (key, fewer days than).
STRENGTHS = (("week", 7), ("month", 28), ("longer", None))


@dataclass(frozen=True)
class Loaded:
    deck: Deck
    units: Units

    def due(self, day: date) -> list[Card]:
        return self.deck.due(day, self.units.ready)

    def waiting(self) -> list[Card]:
        return self.deck.waiting(self.units.ready)


def load(config: Config) -> Loaded:
    return Loaded(parse_deck(read_text(config.deck.path)), Units(config))


def review_summary(config: Config, day: date) -> dict[str, Any]:
    try:
        loaded = load(config)
    except StudyFileError as exc:
        empty = {"due": 0, "total": 0, "waiting": 0, "oldestDays": 0, "nextDue": None}
        return empty | {"problems": [str(exc)]}
    due = loaded.due(day)
    upcoming = loaded.deck.next_due(day)
    return {
        "due": len(due),
        "total": len(loaded.deck.cards),
        "waiting": len(loaded.waiting()),
        "oldestDays": (day - due[0].due).days if due and due[0].due else 0,
        "nextDue": upcoming and upcoming.isoformat(),
        "problems": loaded.deck.problems,
    }


def review_session(config: Config, day: date) -> dict[str, Any]:
    """The cards to review now, a session's worth at most, and what the waiting cards wait for."""
    loaded = load(config)
    due = loaded.due(day)
    upcoming = loaded.deck.next_due(day)
    last = reviews.last_ratings(config)
    when = moment(day)
    return {
        "cards": [
            card_view(card, last.get(card.id), when) for card in due[: config.deck.session_limit]
        ],
        "due": len(due),
        "nextDue": upcoming and upcoming.isoformat(),
        "waiting": _waiting(loaded),
    }


def card_views(config: Config, ids: list[str], day: date) -> list[dict[str, Any]]:
    """These cards, as Review shows them."""
    deck = parse_deck(read_text(config.deck.path))
    last = reviews.last_ratings(config)
    cards = [card for card_id in ids if (card := deck.find(card_id))]
    return [card_view(card, last.get(card.id), moment(day)) for card in cards]


def card_view(card: Card, last: dict[str, Any] | None, when: datetime) -> dict[str, Any]:
    """A card to review: its text, the days until it comes back after each grade, and what the
    learner answered last time when they got it wrong."""
    before = None
    if last and last.get("result") != "right" and str(last.get("answer") or "").strip():
        before = {"result": last["result"], "answer": last["answer"], "date": last["at"][:10]}
    return {
        "id": card.id,
        "track": card.track,
        "topic": card.topic,
        "question": card.question,
        "answer": card.answer,
        "schedule": card.schedule,
        "version": card.version,
        "waits": memory.waits(memory.recall(card, last, when), when),
        "lastTime": before,
    }


def _waiting(loaded: Loaded) -> list[dict[str, Any]]:
    """The plan items cards wait for, in the deck's order, with how far along each is."""
    counts = Counter(card.after for card in loaded.waiting())
    found = []
    for name, cards in counts.items():
        unit = loaded.units.find(name)
        found.append(
            {
                "name": unit.name if unit else name,
                "cards": cards,
                "done": unit.done if unit else 0,
                "total": unit.total if unit else 0,
                "inPlan": unit is not None,
            }
        )
    return found


def deck_strength(config: Config, day: date) -> dict[str, Any]:
    """The deck by how long each card is likely remembered, for Progress."""
    try:
        loaded = load(config)
    except StudyFileError:
        return {"cards": 0, "due": 0, "strength": []}
    last = reviews.last_ratings(config)
    when = moment(day)
    counts: Counter[str] = Counter()
    for card in loaded.deck.cards:
        counts[_strength(loaded, card, last.get(card.id), when)] += 1
    keys = ["new", *(key for key, _ in STRENGTHS), "waiting", "retired"]
    return {
        "cards": len(loaded.deck.cards),
        "due": len(loaded.due(day)),
        "strength": [{"key": key, "count": counts[key]} for key in keys],
    }


def _strength(loaded: Loaded, card: Card, last: dict[str, Any] | None, when: datetime) -> str:
    if card.retired:
        return "retired"
    if card.after and not loaded.units.ready(card.after):
        return "waiting"
    days = memory.recall(card, last, when).stability
    if days is None:
        return "new"
    return next(key for key, below in STRENGTHS if below is None or days < below)
