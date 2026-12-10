"""The flashcard deck: a Markdown file scheduled with Leitner boxes.

Card format:

    ### C0001 | math | solving Ax = b
    Q: the question, which may span lines
    A: the answer, which may span lines
    Box: 1 | Due: 2026-11-22
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

DEFAULT_INTERVALS = (1, 3, 7, 16, 35)

_HEADING = re.compile(r"^###\s+(?P<id>[^|\s]+)\s*\|\s*(?P<track>[^|]+?)\s*\|\s*(?P<topic>.+?)\s*$")
_ANY_HEADING = re.compile(r"^#{1,6}\s")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SCHEDULE = re.compile(r"^Box:\s*(?P<box>\d+)\s*\|\s*Due:\s*(?P<due>\d{4}-\d{2}-\d{2})\b.*$")
_RETIRED = re.compile(r"^Box:\s*retired\b.*$", re.IGNORECASE)


@dataclass(frozen=True)
class Card:
    id: str
    track: str
    topic: str
    question: str
    answer: str
    box: int | None  # None once retired
    due: date | None
    start: int  # index of the heading line
    line: int  # index of the "Box:" line
    schedule: str  # the "Box:" line exactly as written


@dataclass(frozen=True)
class Deck:
    cards: list[Card]
    problems: list[str]
    ids: list[str]  # every card heading's ID in order, including cards with a problem

    def due(self, today: date) -> list[Card]:
        ready = [card for card in self.cards if card.due is not None and card.due <= today]
        return sorted(ready, key=lambda card: (card.due, card.box, card.id))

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
        elif line.startswith("Box:") and "A" in parts:
            schedule_line = index
            break
        elif current:
            parts[current].append(line.rstrip())
    question = "\n".join(parts.get("Q", [])).strip()
    answer = "\n".join(parts.get("A", [])).strip()
    if not question or not answer:
        return f"{where} needs a Q: and an A: line."
    if schedule_line < 0:
        return f"{where} has no Box: line after its answer."

    schedule = lines[schedule_line]
    box: int | None = None
    due: date | None = None
    if not _RETIRED.match(schedule):
        match = _SCHEDULE.match(schedule)
        try:
            if match is None:
                raise ValueError
            box, due = int(match["box"]), date.fromisoformat(match["due"])
        except ValueError:
            return f'{where} needs a line like "Box: 1 | Due: 2026-01-31".'
    return Card(
        id=heading["id"],
        track=heading["track"],
        topic=heading["topic"],
        question=question,
        answer=answer,
        box=box,
        due=due,
        start=start,
        line=schedule_line,
        schedule=schedule,
    )


def next_schedule(
    box: int, correct: bool, today: date, intervals: Sequence[int] = DEFAULT_INTERVALS
) -> str:
    """Return the card's new "Box:" line. A right answer in the last box retires it."""
    if correct and box >= len(intervals):
        return "Box: retired"
    new_box = box + 1 if correct else 1
    due = today + timedelta(days=intervals[new_box - 1])
    return f"Box: {new_box} | Due: {due.isoformat()}"


def replace_schedule(text: str, card: Card, schedule: str) -> str:
    """Swap one "Box:" line and leave every other byte of the file alone."""
    lines = text.splitlines(keepends=True)
    line = lines[card.line]
    ending = line[len(line.rstrip("\r\n")) :]
    lines[card.line] = schedule + ending
    return "".join(lines)


def next_ids(deck: Deck, count: int) -> list[str]:
    """IDs for new cards, continuing the deck's own numbering, such as C0009 after C0008."""
    # Cards with a problem count too, so a new card never takes an ID the file already has.
    numbered = [match for card_id in deck.ids if (match := _NUMBERED.fullmatch(card_id))]
    if not numbered:
        return [f"C{number:04d}" for number in range(1, count + 1)]
    prefix, width = numbered[-1]["prefix"], len(numbered[-1]["number"])
    start = max(int(m["number"]) for m in numbered if m["prefix"] == prefix) + 1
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


def remove_card(text: str, card: Card) -> str:
    """Take one card out of the deck, with the blank line before it."""
    lines = text.splitlines(keepends=True)
    start = card.start
    if start > 0 and not lines[start - 1].strip():
        start -= 1
    return "".join(lines[:start] + lines[card.line + 1 :])


_NUMBERED = re.compile(r"(?P<prefix>[A-Za-z]*)(?P<number>\d+)")
_STRUCTURE = re.compile(r"^(#{1,6}\s|Q:|A:|Box:)")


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
