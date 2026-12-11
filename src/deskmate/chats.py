"""Saved chats, one private JSON file each.

A chat's kind says what it is for: "chat" (the tutor), "mock" (a mock interview), "paper" (reading
a paper) or "imported" (an earlier Claude Code chat in the study folder, kept read-only).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .files import StudyFileError, read_text, write_text

_ID = re.compile(r"[0-9a-f]{32}")
_TITLE_LENGTH = 60


@dataclass
class Chat:
    id: str
    title: str
    updated: str
    kind: str = "chat"
    meta: dict[str, Any] = field(default_factory=dict)  # what the kind needs, such as a mock's plan
    session: str = ""  # the Claude Code session this chat resumes
    snapshot: str = ""  # the study snapshot the tutor last saw
    messages: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def new(cls, title: str, kind: str = "chat", meta: dict[str, Any] | None = None) -> Chat:
        return cls(
            id=uuid.uuid4().hex, title=title_for(title), updated=now(), kind=kind, meta=meta or {}
        )

    @property
    def read_only(self) -> bool:
        return self.kind == "imported"

    def touch(self) -> None:
        self.updated = now()


class ChatStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def list(self) -> list[Chat]:
        chats = []
        for path in self.folder.glob("*.json"):
            try:
                chat = self.load(path.stem)
            except StudyFileError:
                continue  # One damaged file must not hide the other chats.
            if chat and not chat.meta.get("deleted"):
                chats.append(chat)
        return sorted(chats, key=lambda chat: chat.updated, reverse=True)

    def load(self, chat_id: str) -> Chat | None:
        path = self._path(chat_id)
        if path is None or not path.is_file():
            return None
        try:
            return Chat(**json.loads(read_text(path)))
        except (ValueError, TypeError) as exc:
            raise StudyFileError(f"Could not read the chat in {path}: {exc}") from exc

    def save(self, chat: Chat) -> None:
        path = self._path(chat.id)
        if path is None:
            raise StudyFileError("That chat has an invalid ID.")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_text(path, json.dumps(asdict(chat), ensure_ascii=False, indent=1))

    def delete(self, chat_id: str) -> None:
        path = self._path(chat_id)
        if path is not None:
            path.unlink(missing_ok=True)

    def _path(self, chat_id: str) -> Path | None:
        return self.folder / f"{chat_id}.json" if _ID.fullmatch(chat_id) else None


def title_for(message: str) -> str:
    """A chat title from a message: its first words, on one line."""
    line = " ".join(message.split())
    if len(line) <= _TITLE_LENGTH:
        return line
    return line[:_TITLE_LENGTH].rsplit(" ", 1)[0].rstrip(" .,:;-") + "..."


def item_chat(chats: Iterable[Chat], lane: str, key: str, code: str) -> str:
    """The first of ``chats``, newest first, started for an item of a lane: found by the item's
    key or, once its text has changed, its code. "" when there is none."""
    for chat in chats:
        item = chat.meta.get("item")
        if not isinstance(item, dict) or item.get("lane") != lane:
            continue
        if item.get("key") == key or (code and item.get("code") == code):
            return chat.id
    return ""


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
