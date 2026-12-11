"""Looking back at a cycle of study as it ends, to set the pace of the next one."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import days
from .chats import Chat, ChatStore
from .config import Config, PhaseConfig
from .progress import ratings_kept

_BEFORE = 2  # days before a cycle ends when its look-back is first offered
_AFTER = 6  # days after it ended when it is still offered, for a weekend that slipped by


def due(config: Config, today: date, chats: list[Chat]) -> dict[str, Any] | None:
    """The cycle to look back at now: one ending within two days, or one that ended in the last
    six, until the learner has talked it through with the tutor."""
    window = [
        phase
        for phase in config.phases
        if phase.end - timedelta(days=_BEFORE) <= today <= phase.end + timedelta(days=_AFTER)
    ]
    for phase in sorted(window, key=lambda phase: phase.end, reverse=True):
        talks = [chat for chat in chats if chat.meta.get("lookBack") == phase.name]
        if any(_answered(chat) for chat in talks):
            continue
        talks.sort(key=lambda chat: chat.updated, reverse=True)
        following = _next(config, phase)
        return {
            "name": phase.name,
            "end": phase.end.isoformat(),
            "daysLeft": (phase.end - today).days,
            "next": following.name if following else "",
            "chat": talks[0].id if talks else "",
        }
    return None


def describe(config: Config, name: str, today: date) -> list[str]:
    """What happened in the cycle, in a few lines, for the tutor leading the look-back."""
    phase = next((phase for phase in config.phases if phase.name == name), None)
    if phase is None:
        return [f'The cycle "{name}" is no longer in the settings.']
    last = min(today, phase.end)
    length = (phase.end - phase.start).days + 1
    when = _when((phase.end - today).days)
    lines = [f"Looking back at {phase.name}, {_span(phase)} ({length} days); {when}."]
    following = _next(config, phase)
    lines.append(
        f"Next: {following.name}, {_span(following)}." if following else "No next cycle is set."
    )
    passed = (last - phase.start).days + 1
    studied = sorted(days.studied_days(config, phase.start, last))
    names = ", ".join(_day(day) for day in studied) or "none"
    lines.append(f"Studied on {len(studied)} of the {passed} days so far: {names}.")
    gap = _longest_gap(phase.start, last, set(studied))
    if gap:
        first, final = gap
        lines.append(
            f"Longest stretch without study: {(final - first).days + 1} days, "
            f"{_day(first)} to {_day(final)}."
        )
    plans = days.plans(config, phase.start, last)
    if plans:
        kept = sum(plan["done"] == plan["total"] for plan in plans)
        items = sum(plan["total"] for plan in plans)
        done = sum(plan["done"] for plan in plans)
        lines.append(
            f"Day plans: {len(plans)} made, {kept} fully done; {done} of {items} items done."
        )
    else:
        lines.append("Day plans: none made.")
    ratings = [
        entry
        for entry in ratings_kept(config)
        if phase.start.isoformat() <= entry["day"] <= last.isoformat()
    ]
    right = sum(entry["right"] for entry in ratings)
    lines.append(
        f"Reviews: {len(ratings)} cards rated, {right} right and {len(ratings) - right} missed."
    )
    mocks = [
        chat
        for chat in ChatStore(config.chats).list()
        if chat.kind == "mock"
        and chat.meta.get("state") == "done"
        and phase.start.isoformat() <= str(chat.meta.get("finished", ""))[:10] <= last.isoformat()
    ]
    scores = "; ".join(f"{chat.title} ({chat.meta.get('score', '?')}/10)" for chat in mocks)
    lines.append(f"Mock interviews finished: {scores or 'none'}.")
    return lines


def _answered(chat: Chat) -> bool:
    return any(
        message["role"] == "learner" and not message.get("prompted") for message in chat.messages
    )


def _next(config: Config, phase: PhaseConfig) -> PhaseConfig | None:
    later = [other for other in config.phases if other.start > phase.end]
    return min(later, key=lambda other: other.start, default=None)


def _longest_gap(first: date, last: date, studied: set[date]) -> tuple[date, date] | None:
    """The longest run of days without study, if it is two days or more."""
    best: tuple[date, date] | None = None
    start: date | None = None
    day = first
    while day <= last + timedelta(days=1):
        if day <= last and day not in studied:
            start = start or day
        elif start is not None:
            end = day - timedelta(days=1)
            if (end - start).days >= 1 and (best is None or end - start > best[1] - best[0]):
                best = (start, end)
            start = None
        day += timedelta(days=1)
    return best


def _when(left: int) -> str:
    if left > 1:
        return f"{left} days are left"
    if left == 1:
        return "1 day is left"
    if left == 0:
        return "it ends today"
    return "it ended yesterday" if left == -1 else f"it ended {-left} days ago"


def _span(phase: PhaseConfig) -> str:
    return f"{_day(phase.start)} to {_day(phase.end)}"


def _day(day: date) -> str:
    return f"{day:%a} {day:%m-%d}"
