"""The flashcard deck: a Markdown file, scheduled by the FSRS memory model (see memory.py).

Card format:

    ### C0001 | math | solving Ax = b
    Q: the question, which may span lines
    A: the answer, which may span lines
    Due: 2026-11-22

The last line says when the card comes back:
- "Due: 2026-11-22" on that day;
- "Due: after A3" once the plan item or unit A3 is done, for a card on something not studied yet;
- "Due: retired" never.
Decks from before FSRS say "Box: 2 | Due: 2026-11-22" or "Box: retired", which read the same.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import date

RETIRED = "Due: retired"

_HEADING = re.compile(r"^###\s+(?P<id>[^|\s]+)\s*\|\s*(?P<track>[^|]+?)\s*\|\s*(?P<topic>.+?)\s*$")
_ANY_HEADING = re.compile(r"^#{1,6}\s")
_FENCE = re.compile(r"^\s*(```|~~~)")
_DUE = re.compile(
    r"^Due:\s*(?:(?P<due>\d{4}-\d{2}-\d{2})\b.*|after\s+(?P<after>\S.*?)|(?P<retired>retired)\b.*)$",
    re.IGNORECASE,
)
_BOX = re.compile(r"^Box:\s*(?P<box>\d+)\s*\|\s*Due:\s*(?P<due>\d{4}-\d{2}-\d{2})\b.*$")
_BOX_RETIRED = re.compile(r"^Box:\s*retired\b.*$", re.IGNORECASE)
_NOTE = re.compile(r"\s*\([^()]*\)$")  # "(held until unit A3 teaches it)"


@dataclass(frozen=True)
class Card:
    id: str
    track: str
    topic: str
    question: str
    answer: str
    due: date | None  # None when it waits for a plan item, or is retired
    after: str  # the plan item or unit it waits for, or ""
    retired: bool
    box: int | None  # its Leitner box, in a deck from before FSRS
    start: int  # index of the heading line
    line: int  # index of the "Due:" line
    schedule: str  # the "Due:" line exactly as written
    version: str  # changes whenever any line of the card does


@dataclass(frozen=True)
class Deck:
    cards: list[Card]
    problems: list[str]
    ids: list[str]  # every card heading's ID in order, including cards with a problem

    def due(self, today: date, ready: Callable[[str], bool] | None = None) -> list[Card]:
        """The cards to review by ``today``, oldest first. A card that waits for a plan item is
        due once ``ready`` says the item is done."""
        found = [
            card
            for card in self.cards
            if (card.due is not None and card.due <= today)
            or (card.after and ready is not None and ready(card.after))
        ]
        return sorted(found, key=lambda card: (card.due or today, card.id))

    def waiting(self, ready: Callable[[str], bool] | None = None) -> list[Card]:
        """The cards still waiting for their plan item."""
        return [card for card in self.cards if card.after and not (ready and ready(card.after))]

    def next_due(self, today: date) -> date | None:
        return min((c.due for c in self.cards if c.due is not None and c.due > today), default=None)

    def find(self, card_id: str) -> Card | None:
        return next((card for card in self.cards if card.id == card_id), None)


def parse_deck(text: str) -> Deck:
    lines = text.splitlines()
    cards: list[Card] = []
    problems: list[str] = []
    seen: set[str] = set()
    ids: list[str] = []
    in_code = _code_lines(lines)
    for start, end in _card_spans(lines, in_code):
        heading = _HEADING.match(lines[start])
        if heading is None:
            continue
        ids.append(heading["id"])
        card = _parse_card(lines, in_code, start, end, heading)
        if isinstance(card, str):
            problems.append(card)
        elif card.id in seen:
            problems.append(f"{card.id} (line {start + 1}) reuses an ID, so it is skipped.")
        else:
            seen.add(card.id)
            cards.append(card)
    return Deck(cards, problems, ids)


def _card_spans(lines: list[str], in_code: list[bool]) -> list[tuple[int, int]]:
    """Return the line range under each heading."""
    starts = [i for i, line in enumerate(lines) if not in_code[i] and _ANY_HEADING.match(line)]
    return list(zip(starts, [*starts[1:], len(lines)], strict=True))


def _code_lines(lines: list[str]) -> list[bool]:
    """Mark the lines inside code fences, where nothing is a heading or a field."""
    marks: list[bool] = []
    fence = ""
    for line in lines:
        marker = _FENCE.match(line)
        marks.append(bool(fence or marker))
        if marker:
            fence = "" if fence == marker[1] else fence or marker[1]
    return marks


def _parse_card(
    lines: list[str], in_code: list[bool], start: int, end: int, heading: re.Match[str]
) -> Card | str:
    where = f"{heading['id']} (line {start + 1})"
    parts: dict[str, list[str]] = {}
    current = ""
    schedule_line = -1
    for index in range(start + 1, end):
        line = lines[index]
        if in_code[index] and current:
            parts[current].append(line.rstrip())
        elif line.startswith("Q:") and "Q" not in parts:
            current = "Q"
            parts["Q"] = [line[2:].strip()]
        elif line.startswith("A:") and "Q" in parts and "A" not in parts:
            current = "A"
            parts["A"] = [line[2:].strip()]
        elif line.startswith(("Due:", "Box:")) and "A" in parts:
            schedule_line = index
            break
        elif current:
            parts[current].append(line.rstrip())
    question = "\n".join(parts.get("Q", [])).strip()
    answer = "\n".join(parts.get("A", [])).strip()
    if not question or not answer:
        return f"{where} needs a Q: and an A: line."
    if schedule_line < 0:
        return f"{where} has no Due: line after its answer."
    schedule = lines[schedule_line]
    when = _when(schedule.rstrip())
    if when is None:
        return f'{where} needs a line like "Due: 2026-01-31" or "Due: after A3".'
    due, after, retired, box = when
    version = hashlib.sha256("\n".join(lines[start : schedule_line + 1]).encode()).hexdigest()
    return Card(
        id=heading["id"],
        track=heading["track"],
        topic=heading["topic"],
        question=question,
        answer=answer,
        due=due,
        after=after,
        retired=retired,
        box=box,
        start=start,
        line=schedule_line,
        schedule=schedule,
        version=version[:16],
    )


def _when(schedule: str) -> tuple[date | None, str, bool, int | None] | None:
    """When a "Due:" (or old "Box:") line says the card comes back: its day, the plan item it
    waits for, whether it is retired, and its Leitner box. None when the line can't be read."""
    try:
        if match := _DUE.match(schedule):
            if match["after"]:
                return None, _NOTE.sub("", match["after"]).strip(), False, None
            if match["retired"]:
                return None, "", True, None
            return date.fromisoformat(match["due"]), "", False, None
        if match := _BOX.match(schedule):
            return date.fromisoformat(match["due"]), "", False, int(match["box"])
    except ValueError:
        return None  # a day that doesn't exist, such as 2026-02-31
    if _BOX_RETIRED.match(schedule):
        return None, "", True, None
    return None


def due_line(day: date) -> str:
    return f"Due: {day.isoformat()}"


def after_line(unit: str) -> str:
    return f"Due: after {_one_line(unit)}"


def replace_schedule(text: str, card: Card, schedule: str) -> str:
    """Swap one "Due:" line and leave every other byte of the file alone."""
    lines = text.splitlines(keepends=True)
    line = lines[card.line]
    ending = line[len(line.rstrip("\r\n")) :]
    lines[card.line] = schedule + ending
    return "".join(lines)


def next_ids(deck: Deck, count: int, used: Collection[str] = ()) -> list[str]:
    """IDs for new cards, continuing the deck's own numbering, such as C0009 after C0008.

    ``used`` are IDs taken before, such as cards rated and then deleted: a new card never takes
    one, or it would inherit their ratings."""
    # Cards with a problem count too, so a new card never takes an ID the file already has.
    numbered = [match for card_id in deck.ids if (match := _NUMBERED.fullmatch(card_id))]
    prefix, width = (numbered[-1]["prefix"], len(numbered[-1]["number"])) if numbered else ("C", 4)
    taken = numbered + [match for card_id in used if (match := _NUMBERED.fullmatch(card_id))]
    start = max((int(m["number"]) for m in taken if m["prefix"] == prefix), default=0) + 1
    return [f"{prefix}{number:0{width}d}" for number in range(start, start + count)]


def card_text(
    card_id: str, track: str, topic: str, question: str, answer: str, schedule: str
) -> str:
    """One card in the deck's format. Field text can't break the card's structure."""
    return (
        f"### {card_id} | {_one_line(track)} | {_one_line(topic)}\n"
        f"Q: {_field(question)}\nA: {_field(answer)}\n{schedule}\n"
    )


def append_cards(text: str, cards: Sequence[str]) -> str:
    """Add cards at the end of the deck, one blank line apart, keeping the file's line endings."""
    ending = "\r\n" if "\r\n" in text else "\n"
    body = text.rstrip("\r\n")
    added = "\n".join(cards).replace("\n", ending)
    return f"{body}{ending}{ending}{added}" if body else added


def replace_card(text: str, card: Card, cards: Sequence[str]) -> str:
    """Put ``cards`` (one or more, in the deck's format) where ``card`` is, keeping the file's
    line endings and every other card as it is."""
    lines = text.splitlines(keepends=True)
    last = lines[card.line]
    ending = last[len(last.rstrip("\r\n")) :]
    new = "\n".join(cards).rstrip("\n") + "\n"
    new = new.replace("\n", "\r\n" if "\r\n" in text else "\n")
    if not ending:  # the card was the end of a file with no final line break
        new = new.rstrip("\r\n")
    return "".join([*lines[: card.start], new, *lines[card.line + 1 :]])


def remove_card(text: str, card: Card) -> str:
    """Take one card out of the deck, with the blank line before it."""
    lines = text.splitlines(keepends=True)
    start = card.start
    if start > 0 and not lines[start - 1].strip():
        start -= 1
    return "".join(lines[:start] + lines[card.line + 1 :])


_NUMBERED = re.compile(r"(?P<prefix>[A-Za-z]*)(?P<number>\d+)")
_STRUCTURE = re.compile(r"^(#{1,6}\s|Q:|A:|Due:|Box:)")


def _one_line(text: str) -> str:
    return " ".join(text.replace("|", "/").split()) or "general"


def _field(text: str) -> str:
    # A line that looks like a heading or a field would end the card, so indent it by a space.
    lines = text.strip().splitlines() or [""]
    lines = lines[:1] + [f" {line}" if _STRUCTURE.match(line) else line for line in lines[1:]]
    # An unclosed code fence would hide every card after this one.
    if sum(bool(_FENCE.match(line)) for line in lines) % 2:
        lines.append("```")
    return "\n".join(lines)
