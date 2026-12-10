"""Finds the tutor apps on this computer and whether they are signed in.

Sign-in always happens inside Claude Code or Codex. This app never reads, stores or
forwards their credentials, and never returns their output, which can name the account.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Literal

State = Literal["ready", "signed_out", "missing", "unknown"]


@dataclass(frozen=True)
class Tool:
    id: str
    name: str
    command: str
    status_args: tuple[str, ...]
    sign_in: str
    install_url: str


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    state: State
    command: str = ""  # what to run to fix it
    url: str = ""


TOOLS = (
    Tool(
        id="claude",
        name="Claude Code",
        command="claude",
        status_args=("auth", "status"),
        sign_in="claude auth login",
        install_url="https://code.claude.com/docs/en/setup",
    ),
    Tool(
        id="codex",
        name="Codex",
        command="codex",
        status_args=("login", "status"),
        sign_in="codex login",
        install_url="https://developers.openai.com/codex/cli",
    ),
)


def check_accounts() -> list[dict[str, str]]:
    with ThreadPoolExecutor(max_workers=len(TOOLS)) as pool:
        return [asdict(account) for account in pool.map(check, TOOLS)]


def check(tool: Tool) -> Account:
    executable = shutil.which(tool.command)
    if executable is None:
        return Account(tool.id, tool.name, "missing", url=tool.install_url)
    try:
        result = subprocess.run(
            [executable, *tool.status_args],
            capture_output=True,
            text=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return Account(tool.id, tool.name, "unknown", command=tool.sign_in)
    if _signed_in(tool, result):
        return Account(tool.id, tool.name, "ready")
    return Account(tool.id, tool.name, "signed_out", command=tool.sign_in)


def _signed_in(tool: Tool, result: subprocess.CompletedProcess[str]) -> bool:
    if tool.id == "claude":
        try:
            return json.loads(result.stdout).get("loggedIn") is True
        except (ValueError, AttributeError):
            return False
    return result.returncode == 0
