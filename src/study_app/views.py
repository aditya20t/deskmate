"""What the screens show, built fresh from the learner's files."""

from __future__ import annotations

import glob
import json
from datetime import date
from pathlib import Path
from typing import Any

from .cards import Card, next_schedule, parse_deck
from .config import Config, LaneConfig
from .files import StudyFileError, read_text
from .plan import Group, Item, SectionNotFound, parse_plan


def review_summary(config: Config, day: date) -> dict[str, Any]:
    try:
        deck = parse_deck(read_text(config.deck.path))
    except StudyFileError as exc:
        return {"due": 0, "total": 0, "oldestDays": 0, "nextDue": None, "problems": [str(exc)]}
    due = deck.due(day)
    upcoming = deck.next_due(day)
    return {
        "due": len(due),
        "total": len(deck.cards),
        "oldestDays": (day - due[0].due).days if due and due[0].due else 0,
        "nextDue": upcoming and upcoming.isoformat(),
        "problems": deck.problems,
    }


def card_view(card: Card, config: Config, day: date) -> dict[str, Any]:
    box = card.box or 1
    return {
        "id": card.id,
        "track": card.track,
        "topic": card.topic,
        "question": card.question,
        "answer": card.answer,
        "schedule": card.schedule,
        "ifMissed": _days_until(next_schedule(box, False, day, config.deck.intervals), day),
        "ifRight": _days_until(next_schedule(box, True, day, config.deck.intervals), day),
    }


def _days_until(schedule: str, day: date) -> int | None:
    """Days to the next review, or None when the card retires."""
    _, separator, due = schedule.partition("Due: ")
    return (date.fromisoformat(due) - day).days if separator else None


def lane_view(lane: LaneConfig) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": lane.id,
        "name": lane.name,
        "readOnly": lane.read_only,
        "note": lane.note,
        "problem": "",
        "done": 0,
        "total": 0,
        "group": None,
        "next": None,
    }
    try:
        groups = plan_groups(lane, read_text(lane.file))
    except StudyFileError as exc:
        return view | {"problem": str(exc)}
    except SectionNotFound as exc:
        return view | {"problem": f'{lane.file.name} has no heading called "{exc}".'}
    view["done"] = sum(group.done for group in groups)
    view["total"] = sum(len(group.items) for group in groups)
    for group in groups:
        item = next((item for item in group.items if not item.done), None)
        if item is not None:
            view["group"] = {"name": group.name, "done": group.done, "total": len(group.items)}
            view["next"] = _item_view(lane, item)
            break
    return view


def _item_view(lane: LaneConfig, item: Item) -> dict[str, Any]:
    return {
        "key": item.key,
        "code": item.code,
        "title": item.title,
        "detail": item.detail,
        "modules": [ref for ref in item.refs if module(lane, ref)],
        **_resources(lane, item.code),
    }


def plan_groups(lane: LaneConfig, text: str) -> list[Group]:
    return parse_plan(text, lane.section)


def module(lane: LaneConfig, ref: str) -> Path | None:
    if lane.library is None or not (ref.isascii() and ref.isdigit()):
        return None
    before, after = lane.library.split("{ref}", 1)
    matches = sorted(glob.glob(f"{before}{ref}{after}"))
    return Path(matches[0]) if matches else None


def _resources(lane: LaneConfig, code: str) -> dict[str, list[dict[str, Any]]]:
    empty: dict[str, list[dict[str, Any]]] = {"watch": [], "read": []}
    if lane.resources is None or not code:
        return empty
    try:
        entry = json.loads(read_text(lane.resources)).get(code, {})
        return {kind: [_resource(raw) for raw in entry.get(kind, [])] for kind in empty}
    except (StudyFileError, ValueError, AttributeError, KeyError, TypeError):
        # Links are an extra, so a broken file must not hide the plan itself.
        return empty


def _resource(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": str(raw["title"]),
        "url": str(raw["url"]),
        "by": str(raw.get("by", "")),
        "minutes": raw.get("minutes"),
        "note": str(raw.get("note", "")),
    }
