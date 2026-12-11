"""How active the learner has been, from the files and the app's own history."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .cards import parse_deck
from .chats import Chat, ChatStore
from .config import Config
from .files import StudyFileError, read_text
from .views import lane_view, solved_problems

WEEKS = 26
_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def progress(config: Config, today: date) -> dict[str, Any]:
    first = today - timedelta(days=today.weekday() + 7 * (WEEKS - 1))
    chats = ChatStore(config.chats).list()
    days = activity(config, first, today, chats)
    ratings = ratings_kept(config)
    solved = solved_problems(config)
    logs = [_log_name(config, path) for path in config.activity.logs]
    since = (today - timedelta(days=29)).isoformat()
    recent = [entry for entry in ratings if entry["day"] >= since]
    return {
        "today": today.isoformat(),
        "days": [{"date": day, **counts} for day, counts in days.items()],
        "logs": logs,
        "reviews": _deck(config, today)
        | {
            "right30": sum(entry["right"] for entry in recent),
            "missed30": sum(not entry["right"] for entry in recent),
        },
        "mocks": _mocks(chats),
        "lanes": [
            {"name": view["name"], "done": view["done"], "total": view["total"]}
            for view in (lane_view(lane, solved) for lane in config.lanes)
            if not view["problem"]
        ],
    }


def activity(
    config: Config, first: date, last: date, chats: list[Chat] | None = None
) -> dict[str, dict[str, int]]:
    """What was done each day from ``first`` to ``last``: reviews, tutor and mock messages,
    journal notes and log rows. Planning a day, looking back at a cycle, or a message the app
    wrote for the learner from a button, is not studying."""
    days: dict[str, dict[str, int]] = {
        (first + timedelta(days=n)).isoformat(): {"reviews": 0, "tutor": 0, "mocks": 0, "notes": 0}
        for n in range((last - first).days + 1)
    }
    for day, count in Counter(entry["day"] for entry in ratings_kept(config)).items():
        _add(days, day, "reviews", count)
    for chat in ChatStore(config.chats).list() if chats is None else chats:
        if chat.meta.get("checkIn") or chat.meta.get("lookBack"):
            continue
        for message in chat.messages:
            if message["role"] == "learner" and message.get("at") and not message.get("prompted"):
                _add(days, message["at"][:10], "mocks" if chat.kind == "mock" else "tutor", 1)
    for day in _journal_days(config):
        _add(days, day, "notes", 1)
    for path in config.activity.logs:
        name = _log_name(config, path)
        for day in _log_days(path):
            _add(days, day, name, 1)
    return days


def _add(days: dict[str, dict[str, int]], day: str, kind: str, count: int) -> None:
    if day in days:
        days[day][kind] = days[day].get(kind, 0) + count


def ratings_kept(config: Config) -> list[dict[str, Any]]:
    """Each rating that still stands: an undo cancels the rating before it."""
    try:
        lines = config.review_log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    kept: list[dict[str, Any]] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("result") == "undo":
            if kept:
                kept.pop()
        elif entry.get("result") in {"right", "missed"} and _DATE.match(entry.get("at", "")):
            kept.append({"day": entry["at"][:10], "right": entry["result"] == "right"})
    return kept


def _deck(config: Config, today: date) -> dict[str, Any]:
    try:
        deck = parse_deck(read_text(config.deck.path))
    except StudyFileError:
        return {"cards": 0, "boxes": [], "due": 0}
    boxes: dict[str, int] = defaultdict(int)
    for card in deck.cards:
        boxes[str(card.box) if card.box else "retired"] += 1
    order = [str(n) for n in range(1, len(config.deck.intervals) + 1)] + ["retired"]
    return {
        "cards": len(deck.cards),
        "boxes": [{"box": box, "count": boxes[box]} for box in order],
        "due": len(deck.due(today)),
    }


def _mocks(chats: list[Chat]) -> list[dict[str, Any]]:
    mocks = [chat for chat in chats if chat.kind == "mock" and chat.meta.get("state") == "done"]
    mocks.sort(key=lambda chat: chat.meta.get("finished", ""), reverse=True)
    return [
        {
            "id": chat.id,
            "title": chat.title,
            "type": chat.meta.get("type", ""),
            "date": str(chat.meta.get("finished", ""))[:10],
            "score": chat.meta.get("score"),
        }
        for chat in mocks
    ]


def _journal_days(config: Config) -> list[str]:
    folder = config.activity.journal
    if folder is None or not folder.is_dir():
        return []
    return [match[1] for path in folder.glob("*.md") if (match := _DATE.match(path.name))]


def _log_days(path: Path) -> list[str]:
    """Dates from the first Markdown table with a Date column, one per row."""
    try:
        lines = read_text(path).splitlines()
    except StudyFileError:
        return []
    column = None
    found: list[str] = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not line.lstrip().startswith("|"):
            if column is not None and found:
                break
            continue
        if column is None:
            if "Date" in cells:
                column = cells.index("Date")
            continue
        if column < len(cells) and (match := _DATE.fullmatch(cells[column])):
            found.append(match[1])
    return found


def _log_name(config: Config, path: Path) -> str:
    folder = path.parent.resolve()
    name = path.stem if folder == config.folder else folder.name
    return name.replace("_", " ").replace("-", " ")
