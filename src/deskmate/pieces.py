"""Pieces of a plan item, so that a short break is enough to get on with a long one.

Buddy splits an item in the item's own chat, into pieces of 10 to 15 minutes, and ticks each one
as the learner finishes it. They are kept with that chat, in its meta. So is the sitting: the time
the learner set aside when they came back for a piece, which Buddy keeps to.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any

from .chats import Chat, now
from .shorten import shorten

MINUTES = 15  # a short sitting
MAX = 8  # pieces of one item
_NAME = 100


class PieceError(Exception):
    """The pieces can't be kept that way, in words Buddy can act on."""


def of(chat: Chat) -> list[dict[str, Any]]:
    """The item's pieces in order, each with its text and the day it was finished, or ""."""
    return chat.meta.get("pieces") or []


def split(chat: Chat, names: Iterable[str]) -> list[dict[str, Any]]:
    """Split the item into pieces with these names. Finished pieces stay as they are, so this
    replaces the ones still to do, and returns them all."""
    finished = [piece for piece in of(chat) if piece["done"]]
    known = {piece["text"].casefold() for piece in finished}
    left = []
    for name in names:
        text = shorten(name, _NAME)
        if text and text.casefold() not in known:
            known.add(text.casefold())
            left.append({"text": text, "done": ""})
    if not left:
        raise PieceError("Name the pieces that are still to do.")
    if len(finished) + len(left) < 2:
        raise PieceError("That is one piece, so there is nothing to split. Go on without.")
    if len(finished) + len(left) > MAX:
        raise PieceError(f"Keep an item to {MAX} pieces at most, finished ones included.")
    chat.meta["pieces"] = finished + left
    return of(chat)


def finish(chat: Chat, number: int, day: date) -> dict[str, Any]:
    """Tick piece ``number``, counted from 1, as finished on ``day``."""
    pieces = of(chat)
    if not pieces:
        raise PieceError("This item isn't split into pieces, so there is none to finish.")
    if not 1 <= number <= len(pieces):
        raise PieceError(f"There is no piece {number}. {describe(chat)}")
    piece = pieces[number - 1]
    piece["done"] = piece["done"] or day.isoformat()
    return piece


def view(chat: Chat | None) -> dict[str, Any] | None:
    """How far the item is, and its next piece. None when it isn't split."""
    pieces = of(chat) if chat else []
    if not pieces:
        return None
    left = [piece["text"] for piece in pieces if not piece["done"]]
    return {
        "done": len(pieces) - len(left),
        "total": len(pieces),
        "next": left[0] if left else "",
    }


def describe(chat: Chat) -> str:
    """The pieces for Buddy, with the next one named."""
    pieces = of(chat)
    if not pieces:
        return "Not split into pieces yet."
    listed = "; ".join(
        f"{number}. [{'x' if piece['done'] else ' '}] {piece['text']}"
        for number, piece in enumerate(pieces, 1)
    )
    upcoming = next((at for at, piece in enumerate(pieces, 1) if not piece["done"]), None)
    after = f"Next is piece {upcoming}." if upcoming else "All of them are finished."
    return f"Pieces: {listed}. {after}"


def finished(chats: Iterable[Chat]) -> frozenset[tuple[str, str, str]]:
    """Every day a piece of an item was finished: the item's lane, its key or code, and the
    day."""
    found = set()
    for chat in chats:
        item = chat.meta.get("item")
        if not isinstance(item, dict):
            continue
        names = [str(item[name]) for name in ("key", "code") if item.get(name)]
        days = {piece["done"] for piece in of(chat) if piece["done"]}
        found |= {(str(item.get("lane")), name, day) for name in names for day in days}
    return frozenset(found)


def sitting(minutes: int, messages: int) -> dict[str, Any]:
    """A sitting of ``minutes`` that starts now, for the chat's meta. ``messages`` is how many the
    chat has once Buddy has asked its first question: no more than that, and the learner hasn't
    answered yet."""
    return {"minutes": minutes, "started": now(), "messages": messages}


def clock(chat: Chat) -> str:
    """How much of the sitting is used, for Buddy. "" when there is none, or when the learner has
    gone on for so long, or come back so much later, that its length says nothing any more."""
    current = chat.meta.get("sitting")
    if not current:
        return ""
    started = datetime.fromisoformat(current["started"])
    used = int((datetime.now().astimezone() - started).total_seconds() // 60)
    minutes = current["minutes"]
    return f"{used} of {minutes} minutes used" if used <= 2 * minutes else ""
