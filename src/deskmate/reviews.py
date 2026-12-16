"""Changes to the deck: rating cards (with a log, so the last rating can be undone), adding or
removing the cards Buddy writes, and the learner's own edits to a card."""

from __future__ import annotations

import json
import re
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from . import memory
from .cards import (
    RETIRED,
    Card,
    Deck,
    after_line,
    append_cards,
    card_text,
    due_line,
    next_ids,
    parse_deck,
    remove_card,
    replace_card,
    replace_schedule,
)
from .config import Config
from .files import StudyFileError, read_text, write_text
from .units import Units

GRADES = tuple(memory.GRADES)  # missed, partly, right
_lock = threading.Lock()
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


class ReviewConflict(Exception):
    """The deck changed since the learner saw the card."""


class CardError(Exception):
    """A card that can't be added as asked. The message says why."""


def add(config: Config, cards: list[dict[str, str]], today: date) -> list[dict[str, Any]]:
    """Add new cards to the deck and return them. Each is first due tomorrow, or once the plan
    item in its "after" is done."""
    tomorrow = due_line(today + timedelta(days=1))
    schedules = [_waits(Units(config), c["after"]) if c.get("after") else tomorrow for c in cards]
    with _lock:
        text = read_text(config.deck.path)
        ids = next_ids(parse_deck(text), len(cards), _logged(config))
        blocks = [
            card_text(card_id, c["track"], c["topic"], c["question"], c["answer"], schedule)
            for card_id, c, schedule in zip(ids, cards, schedules, strict=True)
        ]
        new_text = append_cards(text, blocks)
        added = {card.id: card for card in parse_deck(new_text).cards}
        if not all(card_id in added for card_id in ids):
            raise StudyFileError(
                f"Could not add cards to {config.deck.path}: the deck has a problem."
            )
        write_text(config.deck.path, new_text)
        return [_view(added[card_id]) for card_id in ids]


def _waits(units: Units, name: str) -> str:
    """The Due line for a card that waits for the plan item or unit called ``name``."""
    unit = units.find(name)
    if unit is None:
        raise CardError(
            f'No plan item or unit is called "{name.strip()}". Give its code (such as A3) or '
            "title from the plan, or leave after out."
        )
    return after_line(unit.ref)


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
        "after": card.after,
    }


def rate(
    config: Config, card_id: str, seen: str, grade: str, when: datetime, answer: str = ""
) -> None:
    """Reschedule one card by how the learner did (one of GRADES). ``seen`` is the Due line the
    learner's screen was built from."""
    with _lock:
        text = read_text(config.deck.path)
        card = parse_deck(text).find(card_id)
        if card is None:
            raise ReviewConflict(f"{card_id} is no longer in the deck.")
        early = card.due is not None and card.due > when.date()
        if card.schedule != seen or card.retired or early:
            raise ReviewConflict(f"{card_id} was already reviewed somewhere else.")
        due, kept = memory.review(
            memory.recall(card, last_ratings(config).get(card.id), when), grade, when
        )
        schedule = due_line(due)
        write_text(config.deck.path, replace_schedule(text, card, schedule))
        entry = _entry(card, grade, schedule, when) | {"memory": kept}
        _append(config, entry | {"answer": answer} if answer else entry)


def edit(
    config: Config,
    card_id: str,
    version: str,
    topic: str,
    question: str,
    answer: str,
    split: tuple[str, str] | None = None,
) -> list[str]:
    """Rewrite a card's topic, question and answer, keeping when it is due, and return its ID.
    With ``split``, a second question and answer become a new card right after it, due at the
    same time, whose ID follows."""
    with _lock:
        text = read_text(config.deck.path)
        deck = parse_deck(text)
        card = _unchanged(deck, card_id, version)
        blocks = [card_text(card.id, card.track, topic, question, answer, card.schedule)]
        ids = [card.id]
        if split is not None:
            ids += next_ids(deck, 1, _logged(config))
            blocks.append(card_text(ids[1], card.track, topic, *split, _fresh(card)))
        new_text = replace_card(text, card, blocks)
        changed = parse_deck(new_text)
        kept = all(changed.find(each) for each in ids)
        if not kept or len(changed.cards) != len(deck.cards) + len(ids) - 1:
            raise StudyFileError(f"Could not save {card_id}: the deck would have a problem.")
        write_text(config.deck.path, new_text)
        return ids


def retire(config: Config, card_id: str, version: str) -> None:
    """Stop a card from coming back. It stays in the deck, as "Due: retired"."""
    with _lock:
        text = read_text(config.deck.path)
        card = _unchanged(parse_deck(text), card_id, version)
        write_text(config.deck.path, replace_schedule(text, card, RETIRED))


def delete(config: Config, card_id: str, version: str) -> None:
    """Take a card out of the deck. Its ratings stay in the log, for the skill map."""
    with _lock:
        text = read_text(config.deck.path)
        card = _unchanged(parse_deck(text), card_id, version)
        write_text(config.deck.path, remove_card(text, card))


def _unchanged(deck: Deck, card_id: str, version: str) -> Card:
    card = deck.find(card_id)
    if card is None:
        raise ReviewConflict(f"{card_id} is no longer in the deck.")
    if card.version != version:
        raise ReviewConflict(f"{card_id} has changed in the deck file since. Reload to see it.")
    return card


def _fresh(card: Card) -> str:
    """The Due line for a card split from ``card``: due when it is, as a new card."""
    if card.after:
        return after_line(card.after)
    return due_line(card.due) if card.due else RETIRED


def _logged(config: Config) -> set[str]:
    """Every card the review log names, rated or since taken back."""
    return {entry["card"] for entry in _entries(config)}


def last_ratings(config: Config) -> dict[str, dict[str, Any]]:
    """Each card's last rating still in effect, by card ID."""
    return {entry["card"]: entry for entry in ratings(config)}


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
    """Cards whose latest rating was missed or partly right (since that day, if given), most
    missed first.

    Each has the card's ID, its last result, how many times it was missed and partly right, and
    the learner's last answer.
    """
    latest: dict[str, dict[str, Any]] = {}
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for entry in ratings(config):
        latest[entry["card"]] = entry
        counts[entry["card"]][entry["result"]] += 1
    found = [
        entry
        for entry in latest.values()
        if entry["result"] != "right" and (since is None or entry["at"][:10] >= since.isoformat())
    ]
    found.sort(key=lambda entry: entry["at"], reverse=True)
    found.sort(key=lambda entry: _wrong(counts[entry["card"]]), reverse=True)
    return [
        {
            "card": entry["card"],
            "result": entry["result"],
            "missed": counts[entry["card"]]["missed"],
            "partly": counts[entry["card"]]["partly"],
            "answer": entry.get("answer", ""),
            "at": entry["at"],
        }
        for entry in found
    ]


def _wrong(counts: Counter[str]) -> float:
    """How badly a card has gone: a miss counts more than a partly right answer."""
    return counts["missed"] + counts["partly"] / 2


def ratings(config: Config) -> list[dict[str, Any]]:
    """Every rating still in effect, oldest first: an undo takes back the one before it."""
    kept: list[dict[str, Any]] = []
    for entry in _entries(config):
        if entry.get("result") == "undo":
            if kept:
                kept.pop()
        elif entry.get("result") in GRADES and _DAY.match(str(entry.get("at"))):
            kept.append(entry)
    return kept


def _entries(config: Config) -> list[dict[str, Any]]:
    """The review log's entries, oldest first, without lines that aren't one."""
    try:
        lines = config.review_log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []  # no reviews yet, or a log that can't be read: nothing to go on
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("card"), str):
            entries.append(entry)
    return entries


def _entry(card: Card, result: str, after: str, at: datetime | None = None) -> dict[str, Any]:
    return {
        "at": (at or _now()).isoformat(timespec="seconds"),
        "card": card.id,
        "track": card.track,
        "topic": card.topic,
        "result": result,
        "before": card.schedule,
        "after": after,
    }


def _now() -> datetime:
    return datetime.now().astimezone()


def _append(config: Config, entry: dict[str, Any]) -> None:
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
