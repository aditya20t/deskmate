"""Choosing and setting up the study folder."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from .config import APP_FOLDER, HOME, settings_path
from .files import write_text

STARTER = Path(__file__).parent / "starter"
_REMEMBERED = HOME / "folder"
OLD_NAME = ".study-app"  # the app's folders before it was called Deskmate


def move_old_folders(folder: Path | None) -> list[Path]:
    """Rename the app's folders from its old name, and return the ones moved: the one in the home
    folder that remembers the study folder, then the one inside ``folder`` (by default the study
    folder opened last time). A folder already under the new name is never replaced."""
    moved = [HOME] if _move(HOME.with_name(OLD_NAME), HOME) else []
    folder = folder or _last_folder()
    if folder is not None and _move(folder / OLD_NAME, folder / APP_FOLDER):
        moved.append(folder / APP_FOLDER)
    return moved


def _move(old: Path, new: Path) -> bool:
    if not old.is_dir() or new.exists() or new.is_symlink():
        return False
    old.rename(new)
    return True


def remembered() -> Path | None:
    """The study folder opened last time, if it still exists."""
    folder = _last_folder()
    return folder if folder is not None and settings_path(folder).is_file() else None


def _last_folder() -> Path | None:
    try:
        return Path(_REMEMBERED.read_text(encoding="utf-8").strip())
    except OSError:
        return None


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

Cards Buddy adds go here, and you can write your own. Each card looks like this:

```markdown
### C0001 | topic | a few words
Q: The question.
A: The answer.
Due: 2026-01-31
```

The last line says when the card comes back: on a day; "Due: after A3" once the plan item or unit
A3 is done, for a card on something you haven't studied yet; or "Due: retired" for never.
"""


def _starter(name: str) -> str:
    text = (STARTER / name).read_text(encoding="utf-8")
    return text.replace("{today}", date.today().isoformat())


def _comment_out_lanes(config: str) -> str:
    """Keep the sample [[lanes]] only as examples: this folder's own plans are unknown. The
    lessons lane stays, since the tutor fills it."""
    lines = config.splitlines(keepends=True)
    for start in [i for i, line in enumerate(lines) if line.startswith("[[lanes]]")]:
        end = next(
            (i for i in range(start + 1, len(lines)) if lines[i].startswith("[")), len(lines)
        )
        while lines[end - 1].startswith("#") or not lines[end - 1].strip():
            end -= 1  # the next entry's own comments stay as they are
        block = lines[start:end]
        if any(line.replace(" ", "").strip() == "lessons=true" for line in block):
            continue
        lines[start:end] = [f"# {line}" if line.strip() else line for line in block]
    return "".join(lines)
