"""How active the learner has been, from the files and the app's own history."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import review, skills
from .chats import Chat, ChatStore
from .config import Config
from .files import StudyFileError, read_text

WEEKS = 26
_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def progress(config: Config, today: date) -> dict[str, Any]:
    first = today - timedelta(days=today.weekday() + 7 * (WEEKS - 1))
    when = skills.moment(today)
    built = skills.build(config, when)
    chats = list(built.chats.values())
    days = activity(config, first, today, chats)
    logs = [_log_name(config, path) for path in config.activity.logs]
    since = (today - timedelta(days=29)).isoformat()
    recent = [entry for entry in review.checks(config) if entry["day"] >= since]
    return {
        "today": today.isoformat(),
        "days": [{"date": day, **counts} for day, counts in days.items()],
        "logs": logs,
        "reviews": {
            "strength": review.strength(built, when),
            "right30": sum(entry["right"] for entry in recent),
            "done30": len(recent),
        },
        "mocks": _mocks(chats),
    }


def activity(
    config: Config, first: date, last: date, chats: list[Chat] | None = None
) -> dict[str, dict[str, int]]:
    """What was done each day from ``first`` to ``last``: topics reviewed, tutor and mock messages,
    journal notes and log rows. Planning a day, looking back at a cycle, or a message the app
    wrote for the learner from a button, is not studying."""
    days: dict[str, dict[str, int]] = {
        (first + timedelta(days=n)).isoformat(): {"reviews": 0, "tutor": 0, "mocks": 0, "notes": 0}
        for n in range((last - first).days + 1)
    }
    for day, count in Counter(entry["day"] for entry in review.checks(config)).items():
        _add(days, day, "reviews", count)
    for chat in ChatStore(config.chats).list() if chats is None else chats:
        if chat.kind == "review" or chat.meta.get("checkIn") or chat.meta.get("lookBack"):
            continue  # a review counts by its topics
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
