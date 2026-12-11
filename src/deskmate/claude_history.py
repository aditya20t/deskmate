"""Earlier Claude Code chats in the study folder, copied into the app so they are kept.

Claude Code deletes chats after 30 days by default. Only chats the learner had with Claude Code
itself are copied, never the app's own tutor sessions, and only what was said: no tool output.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import list_sessions

from .chats import Chat, ChatStore

_NOISE = re.compile(r"<(system-reminder|local-command-caveat)>.*?</\1>", re.DOTALL)
_SKIP = ("<bash-", "<local-command-", "<task-notification", "[Request interrupted")
_COMMAND = re.compile(r"<command-name>(?P<name>[^<]*)</command-name>")
_ARGS = re.compile(r"<command-args>(?P<args>.*?)</command-args>", re.DOTALL)
_CHANGES = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def sync(folder: Path, store: ChatStore) -> None:
    """Copy new or grown Claude Code chats from this folder into the store."""
    for info in list_sessions(directory=str(folder), include_worktrees=False):
        path = _transcript(info.session_id)
        if path is None:
            continue
        chat_id = info.session_id.replace("-", "")
        existing = store.load(chat_id)
        size = path.stat().st_size
        if existing and (existing.meta.get("deleted") or existing.meta.get("size") == size):
            continue
        messages = read_transcript(path)
        if messages is None or not messages:
            continue
        title = info.custom_title or info.summary or messages[0].get("text", "Claude Code chat")
        chat = Chat.new(title, kind="imported", meta={"session": info.session_id, "size": size})
        chat.id = chat_id
        last = next((message["at"] for message in reversed(messages) if message.get("at")), None)
        chat.updated = _local(last) if last else chat.updated
        chat.messages = messages
        store.save(chat)


def read_transcript(path: Path) -> list[dict[str, Any]] | None:
    """The learner's messages and Claude's replies, or None for a session the app started."""
    messages: list[dict[str, Any]] = []
    seen: set[str] = set()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("type") not in {"user", "assistant"} or not _spoken(entry, seen):
                continue
            if str(entry.get("entrypoint", "")).startswith("sdk"):
                return None
            content = entry.get("message", {}).get("content")
            if entry["type"] == "user":
                text = _learner_text(content)
                if text:
                    messages.append({"role": "learner", "text": text, "at": entry.get("timestamp")})
            else:
                _add_reply(messages, content)
    return [message for message in messages if message["role"] == "learner" or message["parts"]]


def _spoken(entry: dict[str, Any], seen: set[str]) -> bool:
    if entry.get("isSidechain") or entry.get("isMeta") or entry.get("isCompactSummary"):
        return False
    key = entry.get("uuid")
    if key in seen:
        return False
    seen.add(key)
    return True


def _learner_text(content: Any) -> str:
    if isinstance(content, list):
        blocks = [block for block in content if isinstance(block, dict)]
        if any(block.get("type") == "tool_result" for block in blocks):
            return ""
        content = "\n\n".join(
            block.get("text", "") if block.get("type") == "text" else "[image]" for block in blocks
        )
    if not isinstance(content, str):
        return ""
    text = _NOISE.sub("", content).strip()
    command = _COMMAND.search(text)
    if command:
        args = _ARGS.search(text)
        return " ".join(filter(None, [command["name"], args and args["args"].strip()]))
    return "" if text.startswith(_SKIP) else text


def _add_reply(messages: list[dict[str, Any]], content: Any) -> None:
    if not isinstance(content, list):
        return
    if not messages or messages[-1]["role"] != "tutor":
        messages.append({"role": "tutor", "state": "done", "parts": [], "error": ""})
    parts = messages[-1]["parts"]
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and block.get("text", "").strip():
            parts.append({"kind": "text", "text": block["text"]})
        elif block.get("type") == "tool_use" and block.get("name") in _CHANGES:
            name = Path(str(block.get("input", {}).get("file_path", "a file"))).name
            step = {"kind": "step", "text": f"Changed {name}"}
            if not parts or parts[-1] != step:
                parts.append(step)


def _transcript(session_id: str) -> Path | None:
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return next((home / "projects").glob(f"*/{session_id}.jsonl"), None)


def _local(timestamp: str) -> str:
    try:
        moment = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return timestamp
    return moment.astimezone().isoformat(timespec="seconds")
