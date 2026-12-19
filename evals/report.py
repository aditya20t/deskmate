"""What a run of the sample chats found, next to the run kept as the baseline."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean, variance
from typing import Any

BASELINE = Path(__file__).parent / "baseline.json"

# For each scenario, its chats, each with whether every check held.
Runs = Mapping[str, Sequence[Mapping[str, bool]]]

_Z90 = 1.645  # a 90% interval is this many standard errors each way


@dataclass(frozen=True)
class Change:
    """How the share of checks that hold moved, in points out of 100, with a 90% interval. There
    is no interval with fewer than two chats per scenario on each side."""

    now: float
    before: float
    low: float | None
    high: float | None

    def __str__(self) -> str:
        moved = f"{self.now:.0f}% of checks hold, {self.before:.0f}% in the baseline"
        if self.low is None or self.high is None:
            return f"{moved}. Use --runs 3 or more on both to tell a change from chance."
        span = f"{moved}: {self.now - self.before:+.0f} points, 90% interval "
        span += f"{self.low:+.0f} to {self.high:+.0f}"
        if self.low > 0:
            return f"{span}. Better."
        if self.high < 0:
            return f"{span}. Worse."
        return f"{span}. That could be chance."


def compare(now: Runs, before: Runs) -> Change | None:
    """Compare two runs over the scenarios and checks that both have. Every scenario counts the
    same, however many checks it has, and chats are compared whole, since the checks of one chat
    rise and fall together."""
    ours, theirs = [], []
    for scenario in now.keys() & before.keys():
        shared = now[scenario][0].keys() & before[scenario][0].keys()
        if shared:
            ours.append([_share(chat, shared) for chat in now[scenario]])
            theirs.append([_share(chat, shared) for chat in before[scenario]])
    if not ours:
        return None
    here, there = fmean(map(fmean, ours)), fmean(map(fmean, theirs))
    if any(len(chats) < 2 for chats in [*ours, *theirs]):
        return Change(here, there, None, None)
    error = math.sqrt(sum(variance(chats) / len(chats) for chats in [*ours, *theirs])) / len(ours)
    moved = here - there
    return Change(here, there, moved - _Z90 * error, moved + _Z90 * error)


def _share(chat: Mapping[str, bool], checks: set[str]) -> float:
    return 100 * fmean(chat[check] for check in checks)


def table(now: Runs, before: Runs) -> str:
    """Every check with how often it held, and how often it did in the baseline. A check that
    moved by half of its chats or more says so."""
    lines = []
    for scenario, chats in now.items():
        lines += ["", scenario]
        for check in chats[0]:
            held = [chat[check] for chat in chats]
            then = [chat[check] for chat in before.get(scenario, []) if check in chat]
            line = f"  {check:<32}{_count(held):>6}"
            if then:
                moved = fmean(held) - fmean(then)
                said = "" if abs(moved) < 0.5 else "  better" if moved > 0 else "  worse"
                line += f"{_count(then):>8}{said}"
            lines.append(line)
    heading = f"  {'':<32}{'now':>6}" + (f"{'before':>8}" if before else "")
    return "\n".join([heading, *lines])


def _count(held: Sequence[bool]) -> str:
    return f"{sum(held)}/{len(held)}"


def load_baseline() -> dict[str, Any] | None:
    return json.loads(BASELINE.read_text()) if BASELINE.is_file() else None


def save_baseline(found: dict[str, Any]) -> None:
    """Keep this run to compare later ones with. Only what held is kept, never the chats."""
    BASELINE.write_text(json.dumps(found, indent=1) + "\n")
