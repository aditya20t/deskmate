"""Study plans: Markdown checklists grouped under headings."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(?P<marks>#{1,6})\s+(?P<name>.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_ITEM = re.compile(r"^\s*[-*]\s+\[(?P<mark>[ xX])\]\s+(?P<text>.+?)\s*$")
_CODE = re.compile(r"^(?P<code>[A-Z]{1,4}\d+(?:-[A-Z]{1,4}\d+)+)\s+(?P<rest>.+)$")
_REFS = re.compile(r"\s*\[(?P<refs>\d{1,3}(?:\s*,\s*\d{1,3})*)\]$")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


@dataclass(frozen=True)
class Item:
    key: str  # stable while the item's text stays the same
    code: str  # an optional ID such as C1-K2
    title: str  # Markdown
    detail: str  # Markdown
    refs: tuple[str, ...]  # library module numbers, from a trailing [02, 06]
    done: bool
    line: int


@dataclass(frozen=True)
class Group:
    name: str
    items: list[Item]

    @property
    def done(self) -> int:
        return sum(item.done for item in self.items)


class SectionNotFound(Exception):
    """The configured heading is not in the plan file."""


def parse_plan(text: str, section: str | None = None, *, titled: bool = False) -> list[Group]:
    """Read checklist groups, optionally only those under one heading. An item with a code
    splits into title and detail at its first ": ", and so does every item when ``titled``."""
    groups: list[Group] = []
    counts: dict[str, int] = {}
    fence = ""
    inside = section is None
    section_level = 0
    found = inside
    name = ""
    for index, line in enumerate(text.splitlines()):
        marker = _FENCE.match(line)
        if marker:
            if not fence:
                fence = marker[1]
            elif fence == marker[1]:
                fence = ""
            continue
        if fence:
            continue
        heading = _HEADING.match(line)
        if heading:
            level = len(heading["marks"])
            if section is not None:
                if inside and level <= section_level:
                    inside = False
                if not found and heading["name"].casefold() == section.casefold():
                    inside = found = True
                    section_level = level
            name = heading["name"]
            continue
        match = _ITEM.match(line) if inside else None
        if match is None:
            continue
        if not groups or groups[-1].name != name:
            groups.append(Group(name, []))
        body = match["text"]
        counts[body] = counts.get(body, 0) + 1
        groups[-1].items.append(_item(body, counts[body], match["mark"] != " ", index, titled))
    if not found:
        raise SectionNotFound(section)
    return groups


def _item(body: str, occurrence: int, done: bool, line: int, titled: bool) -> Item:
    key = hashlib.sha256(f"{occurrence}:{body}".encode()).hexdigest()[:16]
    code, title, detail = "", body, ""
    refs: tuple[str, ...] = ()
    coded = _CODE.match(body)
    if coded:
        code, title = coded["code"], coded["rest"]
        trailing = _REFS.search(title)
        if trailing:
            refs = tuple(part.strip() for part in trailing["refs"].split(","))
            title = title[: trailing.start()]
    if coded or titled:
        head, separator, tail = title.partition(": ")
        # A colon inside a link's text is not the end of the title.
        if separator and "[" not in head:
            title, detail = head, tail
    return Item(key, code, title, detail, refs, done, line)


def set_done(text: str, item: Item, done: bool) -> str:
    """Tick or untick one item and leave every other byte of the file alone."""
    lines = text.splitlines(keepends=True)
    lines[item.line] = re.sub(r"\[[ xX]\]", "[x]" if done else "[ ]", lines[item.line], count=1)
    return "".join(lines)


def plain(text: str) -> str:
    """Markdown text with each link shown as its words."""
    return _LINK.sub(r"\1", text).strip()


def label(item: Item) -> str:
    """An item's code and title, as plain text."""
    return " ".join(part for part in (item.code, plain(item.title)) if part)
