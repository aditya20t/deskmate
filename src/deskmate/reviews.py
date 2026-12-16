"""Changes to the deck: rating cards (with a log, so the last rating can be undone), and
adding or removing the cards the tutor writes."""

from __future__ import annotations

import json
import re
import threading
from datetime import date, datetime, timedelta
from typing import Any

from .cards import (
    Card,
    append_cards,
    card_text,
    next_ids,
    next_schedule,
    parse_deck,
    remove_card,
    replace_schedule,
)
from .config import Config
from .files import StudyFileError, read_text, write_text

_lock = threading.Lock()
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class ReviewConflict(Exception):
    """The deck changed since the learner saw the card."""


def add(config: Config, cards: list[dict[str, str]], today: date) -> list[dict[str, Any]]:
    """Add new cards to the deck, first due after the first interval, and return them."""
    with _lock:
        text = read_text(config.deck.path)
        due = today + timedelta(days=config.deck.intervals[0])
        schedule = f"Box: 1 | Due: {due.isoformat()}"
        ids = next_ids(parse_deck(text), len(cards))
        blocks = [
            card_text(card_id, c["track"], c["topic"], c["question"], c["answer"], schedule)
            for card_id, c in zip(ids, cards, strict=True)
        ]
        new_text = append_cards(text, blocks)
        added = {card.id: card for card in parse_deck(new_text).cards}
        if not all(card_id in added for card_id in ids):
            raise StudyFileError(
                f"Could not add cards to {config.deck.path}: the deck has a problem."
            )
        write_text(config.deck.path, new_text)
        return [_view(added[card_id]) for card_id in ids]


def remove(config: Config, card_id: str, schedule: str) -> None:
    """Take out a card the tutor added, as long as it hasn't been reviewed since."""
    with _lock:
        text = read_text(config.deck.path)
        card = parse_deck(text).find(card_id)
        if card is None:
            return
        if card.schedule != schedule:
            raise ReviewConflict(f"{card_id} has been reviewed since, so it stays in the deck.")
        write_text(config.deck.path, remove_card(text, card))


def _view(card: Card) -> dict[str, Any]:
    return {
        "id": card.id,
        "track": card.track,
        "topic": card.topic,
        "question": card.question,
        "answer": card.answer,
        "schedule": card.schedule,
    }


def rate(
    config: Config, card_id: str, seen: str, correct: bool, today: date, answer: str = ""
) -> None:
    """Reschedule one card. ``seen`` is the Box line the learner's screen was built from."""
    with _lock:
        text = read_text(config.deck.path)
        card = parse_deck(text).find(card_id)
        if card is None:
            raise ReviewConflict(f"{card_id} is no longer in the deck.")
        if card.schedule != seen or card.box is None or card.due is None or card.due > today:
            raise ReviewConflict(f"{card_id} was already reviewed somewhere else.")
        schedule = next_schedule(card.box, correct, today, config.deck.intervals)
        write_text(config.deck.path, replace_schedule(text, card, schedule))
        entry = _entry(card, "right" if correct else "missed", schedule)
        _append(config, entry | {"answer": answer} if answer else entry)


def undo(config: Config) -> str:
    """Put the last rated card back as it was, and return its ID."""
    with _lock:
        entry = _last_rating(config)
        if entry is None:
            raise ReviewConflict("There is no rating to undo.")
        text = read_text(config.deck.path)
        card = parse_deck(text).find(entry["card"])
        if card is None or card.schedule != entry["after"]:
            raise ReviewConflict(f"{entry['card']} has changed since, so it can't be undone here.")
        write_text(config.deck.path, replace_schedule(text, card, entry["before"]))
        _append(config, _entry(card, "undo", entry["before"]))
        return card.id


def misses(config: Config, since: date | None = None) -> list[dict[str, Any]]:
    """Cards whose latest rating was a miss (since that day, if given), most missed first.

    Each has the card's ID, how many times it was missed, and the learner's last answer.
    """
    latest: dict[str, dict[str, str]] = {}
    missed: dict[str, int] = {}
    for entry in ratings(config):
        latest[entry["card"]] = entry
        if entry["result"] == "missed":
            missed[entry["card"]] = missed.get(entry["card"], 0) + 1
    found = [
        entry
        for entry in latest.values()
        if entry["result"] == "missed" and (since is None or entry["at"][:10] >= since.isoformat())
    ]
    found.sort(key=lambda entry: entry["at"], reverse=True)
    found.sort(key=lambda entry: missed[entry["card"]], reverse=True)
    return [
        {
            "card": entry["card"],
            "times": missed[entry["card"]],
            "answer": entry.get("answer", ""),
            "at": entry["at"],
        }
        for entry in found
    ]


def ratings(config: Config) -> list[dict[str, str]]:
    """Every rating still in effect, oldest first: an undo takes back the one before it."""
    try:
        lines = config.review_log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []  # no reviews yet, or a log that can't be read: nothing to go on
    kept: list[dict[str, str]] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("card"), str):
            continue
        if entry.get("result") == "undo":
            if kept:
                kept.pop()
        elif entry.get("result") in {"right", "missed"} and _DAY.match(str(entry.get("at"))):
            kept.append(entry)
    return kept


def _entry(card: Card, result: str, after: str) -> dict[str, str]:
    return {
        "at": _now().isoformat(timespec="seconds"),
        "card": card.id,
        "track": card.track,
        "topic": card.topic,
        "result": result,
        "before": card.schedule,
        "after": after,
    }


def _now() -> datetime:
    return datetime.now().astimezone()


def _append(config: Config, entry: dict[str, str]) -> None:
    try:
        config.review_log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with config.review_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise StudyFileError(f"Could not save {config.review_log}: {exc}") from exc


def _last_rating(config: Config) -> dict[str, str] | None:
    """Walk back over the log, pairing each undo with the rating it reversed."""
    try:
        lines = config.review_log.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StudyFileError(f"Could not read {config.review_log}: {exc}") from exc
    undone = 0
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("result") == "undo":
            undone += 1
        elif undone:
            undone -= 1
        else:
            return entry
    return None
