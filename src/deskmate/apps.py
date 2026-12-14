"""Which tutor app answers: Claude Code or Codex. The learner chooses on Today.

The choice is kept in the app's own folder, so it follows the study folder. Until the learner
chooses, the tutor runs on Claude Code when it is installed, and on Codex otherwise.
"""

from __future__ import annotations

import json
import shutil
from typing import Literal

from .config import Config
from .files import StudyFileError, read_text, write_text

App = Literal["claude", "codex"]
APPS: tuple[App, ...] = ("claude", "codex")
NAMES: dict[str, str] = {"claude": "Claude Code", "codex": "Codex"}

_FILE = "tutor.json"


def chosen(config: Config) -> App:
    """The app the learner chose, or the one installed when they haven't chosen."""
    try:
        saved = json.loads(read_text(config.data / _FILE)).get("app")
    except (StudyFileError, ValueError, AttributeError):
        saved = None
    if saved in APPS:
        return saved
    if shutil.which("claude") is None and shutil.which("codex") is not None:
        return "codex"
    return "claude"


def choose(config: Config, app: App) -> None:
    config.data.mkdir(parents=True, exist_ok=True)
    write_text(config.data / _FILE, json.dumps({"app": app}) + "\n")
