"""Wrapping up a study session saves what it taught: skill notes, a journal entry and the next
step. Today points out sessions that were left without one."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .chats import Chat

WRAP_UP = (
    "Let's wrap up this session. Note any skill we covered that isn't noted yet, so it comes up "
    "in Review, save a short journal entry if my study folder keeps one, update my next step, "
    "and tick any task on today's plan that we finished. If you learned something lasting about "
    "how I learn or what I keep getting wrong, add it to my profile notes."
)
_EXCHANGES = 2  # the learner's own messages that make a session worth wrapping up
_IDLE = timedelta(hours=1)  # a chat this quiet was left, rather than still going on
_RECENT = timedelta(days=7)  # an older session is past saving
_SHOWN = 3


def request(chat: Chat, today: date) -> str:
    """The wrap-up message, saying when the session was if that was an earlier day."""
    last = max(_study_days(chat), default=today)
    if last >= today:
        return WRAP_UP
    when = f"{last:%A} {last.isoformat()}"
    return f"{WRAP_UP} This session was on {when}, so date anything you save for that day."


def wraps(text: str) -> bool:
    """Whether the learner asked for the study folder's own wrap-up routine."""
    return text.lstrip().casefold().startswith("/wrap")


def needs_wrap(chat: Chat) -> bool:
    """A study chat with the learner's own messages since it was last wrapped up. Planning,
    look-back, review and mock chats have their own ending."""
    if chat.kind not in ("chat", "paper") or chat.read_only:
        return False
    if chat.meta.get("checkIn") or chat.meta.get("lookBack"):
        return False
    return len(_since_wrap(chat)) >= _EXCHANGES


def unwrapped(chats: list[Chat], now: datetime) -> list[dict[str, Any]]:
    """The latest sessions left without a wrap-up, newest first."""
    left = []
    for chat in chats:
        try:
            updated = datetime.fromisoformat(chat.updated)
        except ValueError:
            continue
        if now - _RECENT <= updated <= now - _IDLE and needs_wrap(chat):
            left.append((updated, chat))
    left.sort(key=lambda pair: pair[0], reverse=True)
    return [
        {"id": chat.id, "title": chat.title, "updated": chat.updated} for _, chat in left[:_SHOWN]
    ]


def _since_wrap(chat: Chat) -> list[dict[str, Any]]:
    since = chat.meta.get("wrapped", 0)
    start = since if isinstance(since, int) and since >= 0 else 0
    return [
        message
        for message in chat.messages[start:]
        if message["role"] == "learner" and not message.get("prompted")
    ]


def _study_days(chat: Chat) -> list[date]:
    found = []
    for message in _since_wrap(chat):
        try:
            found.append(date.fromisoformat(str(message.get("at", ""))[:10]))
        except ValueError:
            continue
    return found
