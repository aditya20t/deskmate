"""Choosing and setting up the study folder."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from .config import APP_FOLDER, HOME, settings_path
from .files import write_text

STARTER = Path(__file__).parent / "starter"
_REMEMBERED = HOME / "folder"


def remembered() -> Path | None:
    """The study folder opened last time, if it still exists."""
    try:
        folder = Path(_REMEMBERED.read_text(encoding="utf-8").strip())
    except OSError:
        return None
    return folder if settings_path(folder).is_file() else None


def remember(folder: Path) -> None:
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_text(_REMEMBERED, f"{folder}\n")


def set_up(folder: Path) -> list[Path]:
    """Add the app's settings to a folder that has none, and return the files created.

    A new or empty folder also gets a sample plan and deck. A folder that already holds notes
    gets an empty deck, with the sample plans left commented out in the settings, so none of
    the learner's own files are touched. Existing files are never replaced.
    """
    settings = settings_path(folder)
    if settings.exists():
        return []
    sample = not folder.exists() or not any(
        not entry.name.startswith(".") for entry in folder.iterdir()
    )
    config = _starter("config.toml")
    if not sample:
        config = _comment_out_lanes(config)
    (folder / APP_FOLDER).mkdir(mode=0o700, parents=True, exist_ok=True)
    files = {settings: config, folder / "cards.md": _starter("cards.md") if sample else _EMPTY_DECK}
    if sample:
        files[folder / "plan.md"] = _starter("plan.md")
    created = []
    for target, text in files.items():
        if not target.exists():
            write_text(target, text)
            created.append(target)
    return created


_EMPTY_DECK = """# Review deck

Cards the tutor adds go here, and you can write your own. Each card looks like this:

```markdown
### C0001 | topic | a few words
Q: The question.
A: The answer.
Box: 1 | Due: 2026-01-31
```
"""


def _starter(name: str) -> str:
    text = (STARTER / name).read_text(encoding="utf-8")
    return text.replace("{today}", date.today().isoformat())


def _comment_out_lanes(config: str) -> str:
    """Keep the sample [[lanes]] only as an example: this folder's own plans are unknown."""
    lines = config.splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("[[lanes]]"))
    end = next(
        i
        for i in range(start, len(lines))
        if lines[i].startswith("[") and "[[lanes]]" not in lines[i]
    )
    while lines[end - 1].startswith("#") or not lines[end - 1].strip():
        end -= 1  # the next section's own comments stay as they are
    lines[start:end] = [f"# {line}" if line.strip() else line for line in lines[start:end]]
    return "".join(lines)
