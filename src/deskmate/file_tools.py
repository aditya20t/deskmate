"""The study folder's files, as tools for a tutor app that gets no file access of its own (Codex).

They follow the same rules as Claude Code's own tools here (see access.py): reading and searching
only where the learner shared, and every change shown to the learner to approve first.
"""

from __future__ import annotations

import base64
import fnmatch
import re
from pathlib import Path
from typing import Any, Protocol

from .access import Access
from .files import StudyFileError, read_text, write_text

_READ_LINES = 2000
_LINE_CHARS = 2000
_MATCHES = 200
_FILES = 100
_SEARCH_BYTES = 2_000_000
_IMAGE_BYTES = 5_000_000
_IMAGES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
_SKIPPED = {".git", "node_modules", "__pycache__", ".venv"}

Content = list[dict[str, str]]


class Host(Protocol):
    """The reply the tools run in."""

    access: Access

    async def ask(self, tool: str, values: dict[str, Any]) -> bool: ...


_PATH = {"type": "string", "description": "A path relative to the study folder, or absolute."}

SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "Read",
        "description": "Read a text or image file the learner shared. Text comes with line "
        "numbers. For a long file, read on with offset.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": _PATH,
                "offset": {"type": "integer", "minimum": 1, "description": "First line."},
                "limit": {"type": "integer", "minimum": 1, "description": "How many lines."},
            },
            "required": ["file_path"],
        },
    },
    {
        "type": "function",
        "name": "Glob",
        "description": "Find files by name pattern, such as **/*.md, newest first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {**_PATH, "description": "The folder to look in. Default: the study one."},
            },
            "required": ["pattern"],
        },
    },
    {
        "type": "function",
        "name": "Grep",
        "description": "Search file contents with a regular expression. Gives file:line: text "
        "for each matching line.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {**_PATH, "description": "A file or folder. Default: the study folder."},
                "glob": {"type": "string", "description": "Only files matching this, as *.md."},
                "ignore_case": {"type": "boolean"},
            },
            "required": ["pattern"],
        },
    },
    {
        "type": "function",
        "name": "Edit",
        "description": "Replace text in a file. The learner sees the change and approves it "
        "first. old_string must match the file exactly and only once, unless replace_all.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": _PATH,
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
                "replace_all": {"type": "boolean"},
            },
            "required": ["file_path", "old_string", "new_string"],
        },
    },
    {
        "type": "function",
        "name": "Write",
        "description": "Create a file, or replace one whole. The learner sees it and approves "
        "it first. To change part of a file, use Edit.",
        "inputSchema": {
            "type": "object",
            "properties": {"file_path": _PATH, "content": {"type": "string"}},
            "required": ["file_path", "content"],
        },
    },
]

NAMES = frozenset(spec["name"] for spec in SPECS)


class ToolProblem(Exception):
    """The tool can't do that. The message tells the tutor what to do instead."""


async def call(host: Host, name: str, values: dict[str, Any]) -> tuple[Content, bool]:
    """Run one tool. Returns what the tutor sees, and whether it worked."""
    try:
        if name == "Read":
            return _read(host.access, values), True
        if name == "Glob":
            return _text(_glob(host.access, values)), True
        if name == "Grep":
            return _text(_grep(host.access, values)), True
        if name == "Edit":
            return _text(await _edit(host, values)), True
        if name == "Write":
            return _text(await _write(host, values)), True
        raise ToolProblem(f"There is no tool called {name}.")
    except ToolProblem as exc:
        return _text(str(exc)), False


def _read(access: Access, values: dict[str, Any]) -> Content:
    path = _allowed(access, "Read", values, values.get("file_path"))
    if path.is_dir():
        raise ToolProblem("That is a folder. Use Glob to see what is in it.")
    if not path.is_file():
        raise ToolProblem(f"There is no file at {access.label(path)}.")
    kind = _IMAGES.get(path.suffix.lower())
    if kind:
        data = path.read_bytes()
        if len(data) > _IMAGE_BYTES:
            raise ToolProblem("That image is too large to look at.")
        image = f"data:{kind};base64,{base64.b64encode(data).decode()}"
        return [{"type": "inputImage", "imageUrl": image}]
    if path.suffix.lower() == ".pdf":
        raise ToolProblem("That is a PDF. Read its text instead, such as the paper.md beside it.")
    try:
        lines = read_text(path).splitlines()
    except StudyFileError:
        raise ToolProblem("That file isn't text, so it can't be read here.") from None
    if not lines:
        return _text("(The file is empty.)")
    first = max(1, _number(values.get("offset"), 1))
    shown = lines[first - 1 : first - 1 + max(1, _number(values.get("limit"), _READ_LINES))]
    body = "\n".join(f"{n:>6}\t{line[:_LINE_CHARS]}" for n, line in enumerate(shown, first))
    last = first + len(shown) - 1
    if last < len(lines):
        body += f"\n(Lines {first} to {last} of {len(lines)}. Read on with offset {last + 1}.)"
    return _text(body or f"(The file has {len(lines)} lines.)")


def _glob(access: Access, values: dict[str, Any]) -> str:
    pattern = str(values.get("pattern", "")).strip()
    folder = _allowed(access, "Glob", values, values.get("path") or ".")
    if not pattern:
        raise ToolProblem("Give a pattern, such as **/*.md.")
    try:
        found = [path for path in folder.glob(pattern) if _searchable(access, path)]
    except (ValueError, NotImplementedError) as exc:
        raise ToolProblem(f"That pattern doesn't work: {exc}") from None
    found.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    if not found:
        return "No files match."
    names = [access.label(path) for path in found[:_FILES]]
    more = f"\n(And {len(found) - _FILES} more.)" if len(found) > _FILES else ""
    return "\n".join(names) + more


def _grep(access: Access, values: dict[str, Any]) -> str:
    where = _allowed(access, "Grep", values, values.get("path") or ".")
    flags = re.IGNORECASE if values.get("ignore_case") else 0
    try:
        pattern = re.compile(str(values.get("pattern", "")), flags)
    except re.error as exc:
        raise ToolProblem(f"That isn't a valid regular expression: {exc}") from None
    wanted = str(values.get("glob") or "")
    files = [where] if where.is_file() else sorted(where.rglob("*"))
    matches: list[str] = []
    for path in files:
        if not _searchable(access, path) or (wanted and not _matches(path, wanted)):
            continue
        if path.stat().st_size > _SEARCH_BYTES:
            continue
        try:
            text = read_text(path)
        except StudyFileError:
            continue  # not text
        for number, line in enumerate(text.splitlines(), 1):
            if pattern.search(line):
                matches.append(f"{access.label(path)}:{number}: {line.strip()[:300]}")
                if len(matches) == _MATCHES:
                    return "\n".join(matches) + "\n(Stopped at 200 matches. Narrow the search.)"
    return "\n".join(matches) or "No matches."


async def _edit(host: Host, values: dict[str, Any]) -> str:
    path = _allowed(host.access, "Edit", values, values.get("file_path"))
    if not path.is_file():
        raise ToolProblem(f"There is no file at {host.access.label(path)}. Use Write to make it.")
    old, new = str(values.get("old_string", "")), str(values.get("new_string", ""))
    try:
        before = read_text(path)
    except StudyFileError:
        raise ToolProblem("That file isn't text, so it can't be edited here.") from None
    count = before.count(old) if old else 0
    if count == 0:
        raise ToolProblem("old_string isn't in the file. Read it again and copy the text exactly.")
    if count > 1 and not values.get("replace_all"):
        raise ToolProblem(
            f"old_string is in the file {count} times. Include more of the text around it, "
            "or set replace_all."
        )
    if old == new:
        raise ToolProblem("old_string and new_string are the same, so nothing would change.")
    if not await host.ask("Edit", values):
        raise ToolProblem("The learner declined this change.")
    write_text(path, before.replace(old, new, -1 if values.get("replace_all") else 1))
    return f"Changed {host.access.label(path)}."


async def _write(host: Host, values: dict[str, Any]) -> str:
    path = _allowed(host.access, "Write", values, values.get("file_path"))
    if path.is_dir():
        raise ToolProblem("That is a folder. Give a file name.")
    if not await host.ask("Write", values):
        raise ToolProblem("The learner declined this change.")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text(path, str(values.get("content", "")))
    return f"Saved {host.access.label(path)}."


def _allowed(access: Access, tool: str, values: dict[str, Any], where: object) -> Path:
    """The path a tool acts on, once the learner's settings allow it."""
    if not str(where or "").strip():
        raise ToolProblem("Give a path.")
    decision, reason = access.decide(tool, values | {"path": where, "file_path": where})
    if decision == "deny":
        raise ToolProblem(reason)
    return access.resolve(where)


def _searchable(access: Access, path: Path) -> bool:
    if not path.is_file() or not _SKIPPED.isdisjoint(path.parts):
        return False
    return access.can_read(path.resolve())


def _matches(path: Path, pattern: str) -> bool:
    return fnmatch.fnmatch(path.name, pattern) or fnmatch.fnmatch(str(path), pattern)


def _number(value: object, default: int) -> int:
    try:
        return int(str(value))
    except ValueError:
        return default


def _text(text: str) -> Content:
    return [{"type": "inputText", "text": text}]
