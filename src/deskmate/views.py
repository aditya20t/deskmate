"""What the screens show, built fresh from the learner's files."""

from __future__ import annotations

import glob
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from . import profiles
from .cards import Card, next_schedule, parse_deck
from .config import Config, LaneConfig
from .files import StudyFileError, read_text
from .plan import Group, Item, SectionNotFound, parse_plan, plain

_LINK = re.compile(r"\]\((https?://[^\s)]+)\)")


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


def solved_problems(config: Config) -> frozenset[str]:
    """Problems the learner's coding profiles show as solved, from the last fetch."""
    return profiles.solved_problems(config.profiles, config.profile_cache)


def lane_view(lane: LaneConfig, solved: frozenset[str]) -> dict[str, Any]:
    """The lane's progress and next item. An item whose linked problems are all in ``solved``
    counts as done, though its file is never changed: whoever keeps the file ticks it."""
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
        "solvedNote": "",
        "lessons": lane.lessons,
    }
    if lane.lessons and not lane.file.exists():
        return view  # no lessons planned yet: the tutor creates the file when it saves some
    try:
        groups = plan_groups(lane, read_text(lane.file))
    except StudyFileError as exc:
        return view | {"problem": str(exc)}
    except SectionNotFound as exc:
        return view | {"problem": f'{lane.file.name} has no heading called "{exc}".'}
    marks = [[item.done or _solved(item, solved) for item in group.items] for group in groups]
    view["done"] = sum(sum(done) for done in marks)
    view["total"] = sum(len(group.items) for group in groups)
    for group, done in zip(groups, marks, strict=True):
        item = next((item for item, ok in zip(group.items, done, strict=True) if not ok), None)
        if item is not None:
            view["group"] = {"name": group.name, "done": sum(done), "total": len(group.items)}
            view["next"] = _item_view(lane, item, solved)
            break
    waiting = [
        item for group in groups for item in group.items if not item.done and _solved(item, solved)
    ]
    view["solvedNote"] = _solved_note(lane, waiting)
    return view


def linked_platforms(lane: LaneConfig) -> set[str]:
    """The coding sites the lane's open items link problems on, such as {"leetcode"}."""
    try:
        groups = plan_groups(lane, read_text(lane.file))
    except (StudyFileError, SectionNotFound):
        return set()
    return {
        key.split("/")[0]
        for group in groups
        for item in group.items
        if not item.done
        for key in _problems(item)
    }


def _problems(item: Item) -> dict[str, str]:
    """The item's links to coding problems, by ``problems.problem_key``."""
    links = _LINK.findall(f"{item.title} {item.detail}")
    return {key: url for url in links if (key := profiles.problem_key(url))}


def item_done(item: Item, solved: frozenset[str]) -> bool:
    """Ticked in its file, or every problem it links to is solved."""
    return item.done or _solved(item, solved)


def _solved(item: Item, solved: frozenset[str]) -> bool:
    problems = _problems(item)
    return bool(problems) and problems.keys() <= solved


def _solved_note(lane: LaneConfig, items: list[Item]) -> str:
    if not items:
        return ""
    names = [item.code or plain(item.title) for item in items]
    sites = {key.split("/")[0] for item in items for key in _problems(item)}
    where = profiles.site_name(sites.pop()) if len(sites) == 1 else "your coding profiles"
    verb = "is" if len(names) == 1 else "are"
    return f"{join_names(names)} {verb} solved on {where} but not ticked in {lane.file.name} yet."


def join_names(names: list[str]) -> str:
    """Names as a phrase: "A", "A and B" or "A, B and C"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _item_view(lane: LaneConfig, item: Item, solved: frozenset[str]) -> dict[str, Any]:
    return {
        "key": item.key,
        "code": item.code,
        "title": item.title,
        "detail": item.detail,
        "modules": [ref for ref in item.refs if module(lane, ref)],
        "solved": [url for key, url in _problems(item).items() if key in solved],
        **_resources(lane, item.code),
    }


def plan_groups(lane: LaneConfig, text: str) -> list[Group]:
    # The tutor writes every lesson as "Name: what it covers".
    return parse_plan(text, lane.section, titled=lane.lessons)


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
