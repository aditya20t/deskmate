"""What the tutor may read and change. Anything not listed here is refused."""

from __future__ import annotations

import difflib
import glob
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .config import Config
from .files import StudyFileError, read_text
from .tutor_tools import PREFIX as STUDY_TOOLS

TOOLS = ["Read", "Glob", "Grep", "WebSearch", "Edit", "Write"]

Decision = Literal["allow", "ask", "deny"]

# Settings and history that could change how other tools behave.
_PROTECTED_FOLDERS = {".git", ".claude"}


@dataclass(frozen=True)
class Access:
    folder: Path
    readable: frozenset[Path]  # files and folders besides ``folder``
    writable: frozenset[Path]  # single files besides ``folder``
    locked: frozenset[Path]  # never written, even inside ``folder``

    @classmethod
    def from_config(cls, config: Config) -> Access:
        # The learner's notes about themselves are theirs to keep current, wherever they live.
        files = {config.deck.path, *config.tutor.about_me}
        readable = {*config.tutor.also_read, *files}
        locked = {config.data}
        for lane in config.lanes:
            readable.add(lane.file)
            (locked if lane.read_only else files).add(lane.file)
            if lane.resources:
                readable.add(lane.resources)
            if lane.library:
                readable.update(
                    Path(path) for path in glob.glob(lane.library.replace("{ref}", "*"))
                )
        return cls(
            folder=config.folder,
            readable=frozenset(path.resolve() for path in readable),
            writable=frozenset(path.resolve() for path in files),
            locked=frozenset(path.resolve() for path in locked),
        )

    def decide(self, tool: str, values: dict[str, Any]) -> tuple[Decision, str]:
        """Return the decision and, for a refusal, a reason the tutor can act on."""
        if tool == "WebSearch" or tool.startswith(STUDY_TOOLS):
            return "allow", ""
        if tool in {"Read", "Grep", "Glob"}:
            pattern = str(values.get("pattern", "")) if tool == "Glob" else ""
            if pattern.startswith(("/", "~")) or ".." in Path(pattern).parts:
                return "deny", "Search with a pattern inside the study folder."
            path = self.resolve(values.get("file_path") or values.get("path") or ".")
            if self.can_read(path):
                return "allow", ""
            return "deny", "That is outside the folders the learner shared with you."
        if tool in {"Edit", "Write"}:
            path = self.resolve(values.get("file_path") or ".")
            if self.can_write(path):
                return "ask", ""
            if self._protected(path):
                return "deny", "Study App never changes files in a .git or .claude folder."
            return "deny", "The learner's settings keep that file read-only."
        return "deny", "That tool is not available in Study App."

    def resolve(self, value: object) -> Path:
        return (self.folder / Path(str(value)).expanduser()).resolve()

    def can_read(self, path: Path) -> bool:
        return any(path.is_relative_to(root) for root in (self.folder, *self.readable))

    def can_write(self, path: Path) -> bool:
        if any(path.is_relative_to(locked) for locked in self.locked):
            return False
        if path in self.writable:
            return True
        if path == self.folder or not path.is_relative_to(self.folder):
            return False
        return not self._protected(path)

    def _protected(self, path: Path) -> bool:
        return path.is_relative_to(self.folder) and not _PROTECTED_FOLDERS.isdisjoint(
            path.relative_to(self.folder).parts
        )

    def label(self, path: Path) -> str:
        """A short name for a file: relative to the study folder, or just its own name."""
        if path == self.folder:
            return self.folder.name
        if path.is_relative_to(self.folder):
            return str(path.relative_to(self.folder))
        return path.name


def describe_change(path: Path, tool: str, values: dict[str, Any]) -> list[dict[str, str]]:
    """Show an Edit or Write as diff lines, so the learner approves exactly what will change."""
    try:
        before = read_text(path) if path.exists() else ""
    except StudyFileError:
        before = ""
    if tool == "Write":
        after = str(values.get("content", ""))
    else:
        old, new = str(values.get("old_string", "")), str(values.get("new_string", ""))
        if old and old not in before:
            before, after = old, new
        else:
            after = before.replace(old, new, -1 if values.get("replace_all") else 1)
    lines: list[dict[str, str]] = []
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=2)
    for line in list(diff)[2:]:
        if line.startswith("@@"):
            if lines:
                lines.append({"kind": "gap", "text": ""})
        else:
            kind = {"+": "added", "-": "removed"}.get(line[0], "same")
            lines.append({"kind": kind, "text": line[1:]})
    return lines
