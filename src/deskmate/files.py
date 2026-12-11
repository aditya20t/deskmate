"""Safe reads and writes for files the learner and their agents also edit."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class StudyFileError(Exception):
    """A study file is missing or unreadable. The message is shown to the learner."""


def read_text(path: Path) -> str:
    try:
        # newline="" keeps the file's own line endings, so a rewrite changes only what we edit.
        with path.open(encoding="utf-8", newline="") as handle:
            return handle.read()
    except FileNotFoundError:
        raise StudyFileError(f"File not found: {path}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise StudyFileError(f"Could not read {path}: {exc}") from exc


def write_text(path: Path, text: str) -> None:
    """Replace the file in one step, so a crash never leaves it half written.

    A new file is readable only by its owner.
    """
    target = path.resolve()
    temp_name = ""
    try:
        mode = target.stat().st_mode & 0o777 if target.exists() else 0o600
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="", dir=target.parent, prefix=".deskmate-", delete=False
        ) as handle:
            temp_name = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, mode)
        os.replace(temp_name, target)
    except OSError as exc:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)
        raise StudyFileError(f"Could not save {path}: {exc}") from exc
