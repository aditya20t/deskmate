"""The study folder and its settings.

Everything lives in one study folder: the learner's own Markdown files, and the app's settings
and history in its ``.deskmate`` folder. Paths in the settings are relative to the study folder.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .cards import DEFAULT_INTERVALS

APP_FOLDER = ".deskmate"
HOME = Path.home() / ".deskmate"  # remembers which study folder to open
PLATFORMS = ("leetcode", "codeforces", "atcoder")


class ConfigError(Exception):
    """The settings have a mistake. The message says what to fix."""


@dataclass(frozen=True)
class DeckConfig:
    path: Path
    session_limit: int
    intervals: tuple[int, ...]


@dataclass(frozen=True)
class LaneConfig:
    id: str
    name: str
    file: Path
    section: str | None
    resources: Path | None
    library: str | None  # absolute glob with {ref}, for example /notes/Module_{ref}_*.pdf
    read_only: bool
    note: str
    # Where the tutor saves the lessons it plans with the learner, one section per topic.
    lessons: bool = False


@dataclass(frozen=True)
class TutorConfig:
    also_read: tuple[Path, ...]
    model: str | None  # for Claude Code
    instructions: str
    # The learner's own notes about themselves (goals, level, how they learn, shaky areas),
    # which the tutor reads at the start of every chat.
    about_me: tuple[Path, ...] = ()
    codex_model: str | None = None


@dataclass(frozen=True)
class PhaseConfig:
    name: str
    start: date
    end: date


@dataclass(frozen=True)
class ActivityConfig:
    journal: Path | None  # notes named YYYY-MM-DD-*.md, one per study session
    logs: tuple[Path, ...]  # Markdown tables with a Date column, one row per day of work


@dataclass(frozen=True)
class PapersConfig:
    folder: Path
    interests: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    folder: Path
    deck: DeckConfig
    lanes: tuple[LaneConfig, ...]
    phases: tuple[PhaseConfig, ...]
    tutor: TutorConfig
    activity: ActivityConfig
    papers: PapersConfig
    profiles: dict[str, str]  # platform -> public handle

    @property
    def data(self) -> Path:
        return self.folder / APP_FOLDER

    @property
    def path(self) -> Path:
        return settings_path(self.folder)

    @property
    def chats(self) -> Path:
        return self.data / "chats"

    @property
    def review_log(self) -> Path:
        return self.data / "reviews.jsonl"

    @property
    def cache(self) -> Path:
        return self.data / "cache"

    @property
    def profile_cache(self) -> Path:
        return self.cache / "profiles"

    @property
    def days(self) -> Path:
        return self.data / "days"

    def lane(self, lane_id: str) -> LaneConfig | None:
        return next((lane for lane in self.lanes if lane.id == lane_id), None)

    def phase(self, today: date) -> PhaseConfig | None:
        return next((phase for phase in self.phases if phase.start <= today <= phase.end), None)


def settings_path(folder: Path) -> Path:
    return folder / APP_FOLDER / "config.toml"


def load_config(folder: Path) -> Config:
    folder = folder.expanduser().resolve()
    path = settings_path(folder)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"No settings file at {path}. Run deskmate {folder} to set it up."
        ) from None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Could not read {path}: {exc}") from exc

    deck = _table(data, "deck")
    lanes = tuple(_lane(entry, folder) for entry in _tables(data, "lanes"))
    ids = [lane.id for lane in lanes]
    lessons = [lane for lane in lanes if lane.lessons]
    if len(lessons) > 1:
        raise ConfigError("Only one [[lanes]] entry can have lessons = true.")
    if lessons and lessons[0].read_only:
        raise ConfigError(
            f'Lane "{lessons[0].id}" holds lessons the tutor adds, so it cannot be read_only.'
        )
    if len(ids) != len(set(ids)):
        raise ConfigError("Every [[lanes]] entry needs its own id.")
    return Config(
        folder=folder,
        deck=DeckConfig(
            path=_path(_text(deck, "file", "[deck]"), folder),
            session_limit=_session_limit(deck),
            intervals=_intervals(deck),
        ),
        lanes=lanes,
        phases=tuple(_phase(entry) for entry in _tables(data, "phases")),
        tutor=_tutor(data, folder),
        activity=_activity(data, folder),
        papers=_papers(data, folder),
        profiles=_profiles(data),
    )


def _path(value: str, base: Path) -> Path:
    return base / Path(value).expanduser()


def _table(data: dict[str, Any], key: str, *, required: bool = True) -> dict[str, Any]:
    value = data.get(key, None if required else {})
    if not isinstance(value, dict):
        raise ConfigError(f"The settings need a [{key}] section.")
    return value


def _tables(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise ConfigError(f"Write {key} as [[{key}]] entries.")
    return value


def _text(entry: dict[str, Any], key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f'{where} needs {key} = "...".')
    return value


def _optional(entry: dict[str, Any], key: str, where: str) -> str | None:
    return _text(entry, key, where) if key in entry else None


def _texts(entry: dict[str, Any], key: str, where: str) -> list[str]:
    value = entry.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f'{where} {key} must be a list, such as {key} = ["..."].')
    return value


def _session_limit(deck: dict[str, Any]) -> int:
    value = deck.get("session_limit", 10)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConfigError("[deck] session_limit must be a whole number above 0.")
    return value


def _intervals(deck: dict[str, Any]) -> tuple[int, ...]:
    value = deck.get("intervals", list(DEFAULT_INTERVALS))
    valid = (
        isinstance(value, list)
        and value
        and all(isinstance(days, int) and not isinstance(days, bool) and days > 0 for days in value)
    )
    if not valid:
        raise ConfigError("[deck] intervals must be a list of days, such as [1, 3, 7, 16, 35].")
    return tuple(value)


def _tutor(data: dict[str, Any], folder: Path) -> TutorConfig:
    entry = _table(data, "tutor", required=False)
    return TutorConfig(
        also_read=tuple(_path(path, folder) for path in _texts(entry, "also_read", "[tutor]")),
        model=_optional(entry, "model", "[tutor]"),
        instructions=_optional(entry, "instructions", "[tutor]") or "",
        about_me=tuple(_path(path, folder) for path in _texts(entry, "about_me", "[tutor]")),
        codex_model=_optional(entry, "codex_model", "[tutor]"),
    )


def _activity(data: dict[str, Any], folder: Path) -> ActivityConfig:
    entry = _table(data, "activity", required=False)
    journal = _optional(entry, "journal", "[activity]")
    return ActivityConfig(
        journal=_path(journal, folder) if journal else None,
        logs=tuple(_path(path, folder) for path in _texts(entry, "logs", "[activity]")),
    )


def _papers(data: dict[str, Any], folder: Path) -> PapersConfig:
    entry = _table(data, "papers", required=False)
    return PapersConfig(
        folder=_path(_optional(entry, "folder", "[papers]") or "papers", folder),
        interests=tuple(_texts(entry, "interests", "[papers]")),
    )


def _profiles(data: dict[str, Any]) -> dict[str, str]:
    entry = _table(data, "profiles", required=False)
    unknown = sorted(set(entry) - set(PLATFORMS))
    if unknown:
        raise ConfigError(f"[profiles] knows {', '.join(PLATFORMS)}, not {', '.join(unknown)}.")
    return {platform: _text(entry, platform, "[profiles]").strip() for platform in entry}


def _lane(entry: dict[str, Any], folder: Path) -> LaneConfig:
    lane_id = _text(entry, "id", "Each [[lanes]] entry")
    where = f'Lane "{lane_id}"'
    resources = _optional(entry, "resources", where)
    library = _optional(entry, "library", where)
    if library is not None and "{ref}" not in library:
        raise ConfigError(f"{where}: library needs {{ref}} where the module number goes.")
    return LaneConfig(
        id=lane_id,
        name=_text(entry, "name", where),
        file=_path(_text(entry, "file", where), folder),
        section=_optional(entry, "section", where),
        resources=_path(resources, folder) if resources else None,
        library=str(_path(library, folder)) if library else None,
        read_only=entry.get("read_only", False) is True,
        note=entry.get("note", ""),
        lessons=entry.get("lessons", False) is True,
    )


def _phase(entry: dict[str, Any]) -> PhaseConfig:
    name = _text(entry, "name", "Each [[phases]] entry")
    start, end = entry.get("start"), entry.get("end")
    if type(start) is not date or type(end) is not date or start > end:
        raise ConfigError(f'Phase "{name}" needs start and end dates, such as start = 2026-01-05.')
    return PhaseConfig(name, start, end)
