"""uv run python -m evals: have the sample chats with Buddy, mark them, and compare.

It uses your own Claude Code and its usage limits: one round of every scenario is about 50 short
replies. The chats are written to evals/results/ to read, and kept out of Claude Code's history.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import tempfile
import time
from datetime import date, datetime
from pathlib import Path
from statistics import fmean
from typing import Any

from deskmate import tutor_prompt, tutor_tools

from . import folder, mark, report
from .known import KNOWN
from .scenarios import SCENARIOS, Scenario, words
from .talk import Broken, Talk, converse

RESULTS = Path(__file__).parent / "results"


def main() -> int:
    args = _arguments()
    if args.judge_check:
        return asyncio.run(_check_judge(args.judge, args.at_once))
    wanted = [each for each in SCENARIOS if not args.scenarios or each.id in args.scenarios]
    if args.save_baseline and len(wanted) < len(SCENARIOS):
        sys.exit("A baseline needs every scenario, so leave out their names.")
    return asyncio.run(_run(wanted, args))


def _arguments() -> argparse.Namespace:
    names = [each.id for each in SCENARIOS]
    parser = argparse.ArgumentParser(
        prog="python -m evals", description="Test how Buddy teaches, on sample chats."
    )
    parser.add_argument(
        "scenarios", nargs="*", metavar="scenario", help=f"only these: {', '.join(names)}"
    )
    parser.add_argument("--runs", type=int, default=1, help="chats per scenario (default: 1)")
    parser.add_argument("--at-once", type=int, default=6, help="chats at a time (default: 6)")
    parser.add_argument("--model", default="", help="what Buddy runs on, if not your default")
    parser.add_argument("--judge", default=mark.JUDGE_MODEL, help="the model that marks")
    parser.add_argument(
        "--save-baseline", action="store_true", help="compare later runs with this one"
    )
    parser.add_argument(
        "--judge-check", action="store_true", help="test the judge on chats marked by hand"
    )
    args = parser.parse_args()
    if unknown := set(args.scenarios) - set(names):
        parser.error(f"no scenario called {', '.join(sorted(unknown))}")
    if args.runs < 1 or args.at_once < 1:
        parser.error("--runs and --at-once must be at least 1")
    return args


async def _run(wanted: list[Scenario], args: argparse.Namespace) -> int:
    started, limit = time.monotonic(), asyncio.Semaphore(args.at_once)
    out = RESULTS / f"{datetime.now():%Y-%m-%d-%H%M%S}"
    out.mkdir(parents=True)

    async def one(scenario: Scenario, number: int) -> tuple[Talk, dict[str, str]] | None:
        async with limit:
            name = f"{scenario.id}-{number}"
            try:
                with tempfile.TemporaryDirectory(prefix="deskmate-evals-") as temporary:
                    study = Path(temporary).resolve() / "study"
                    folder.make(study, date.today(), args.model)
                    talk = await converse(scenario, study, date.today(), mark.play)
                marks = await mark.mark(scenario, talk, args.judge)
            except Broken as exc:
                print(f"{name}: not finished. {exc}", flush=True)
                return None
            (out / f"{name}.md").write_text(_page(scenario, talk, marks))
            print(f"{name}: {_count(marks)}", flush=True)
            return talk, marks

    jobs = [(scenario, number) for scenario in wanted for number in range(1, args.runs + 1)]
    ended = await asyncio.gather(*(one(*job) for job in jobs))
    runs: dict[str, list[dict[str, bool]]] = {}
    models, lengths = set(), []
    for (scenario, _), found in zip(jobs, ended, strict=True):
        if found:
            talk, marks = found
            models.add(talk.model)
            lengths += [words(reply.text) for reply in talk.replies]
            runs.setdefault(scenario.id, []).append({name: not why for name, why in marks.items()})
    found = {
        "date": f"{date.today()}",
        "model": ", ".join(sorted(models)),
        "judge": args.judge,
        "prompt": _prompt_version(),
        "words": round(fmean(lengths)) if lengths else 0,  # in an average reply
        "runs": runs,
    }
    (out / "results.json").write_text(json.dumps(found, indent=1) + "\n")
    finished = len([each for each in ended if each])
    _summarize(found, report.load_baseline())
    print(f"\n{finished} of {len(jobs)} chats in {time.monotonic() - started:.0f} seconds.")
    print(f"Read them in {out}")
    if finished < len(jobs):
        return 1
    if args.save_baseline:
        report.save_baseline(found)
        print("Saved as the baseline.")
    return 0


def _summarize(found: dict[str, Any], baseline: dict[str, Any] | None) -> None:
    before = baseline["runs"] if baseline else {}
    print(f"\nBuddy on {found['model']}, instructions {found['prompt']}")
    if baseline:
        print(
            f"Baseline from {baseline['date']} on {baseline['model']}, instructions "
            f"{baseline['prompt']}"
        )
    print(f"\n{report.table(found['runs'], before)}")
    then = f", {baseline['words']} in the baseline" if baseline else ""
    print(f"\nA reply has {found['words']} words on average{then}.")
    if not baseline:
        return
    change = report.compare(found["runs"], before)
    if change:
        print(change)
    for what in ("model", "judge"):
        if found[what] != baseline[what]:
            print(f"The {what} differs from the baseline's, so a change may come from that.")


def _count(marks: dict[str, str]) -> str:
    failed = [name for name, why in marks.items() if why]
    said = f"{len(marks) - len(failed)} of {len(marks)} hold"
    return f"{said}, not: {'; '.join(failed)}" if failed else said


def _page(scenario: Scenario, talk: Talk, marks: dict[str, str]) -> str:
    """One chat to read: how it was marked, then what was said."""
    lines = [f"# {scenario.id}", "", scenario.about, ""]
    lines += [
        f"- [{' ' if why else 'x'}] {name}{f': {why}' if why else ''}"
        for name, why in marks.items()
    ]
    return "\n".join([*lines, "", "---", "", talk.written(), ""])


def _prompt_version() -> str:
    """Changes whenever Buddy's instructions or tools do."""
    files = (tutor_prompt.__file__, tutor_tools.__file__)
    return hashlib.sha256(b"".join(Path(file).read_bytes() for file in files)).hexdigest()[:8]


async def _check_judge(model: str, at_once: int) -> int:
    """Have the judge mark the chats that were marked by hand, and show where they differ."""
    limit, scenarios = asyncio.Semaphore(at_once), {each.id: each for each in SCENARIOS}

    async def one(name: str, talk: Talk) -> dict[str, str]:
        async with limit:
            return await mark.judge(scenarios[name], talk, model)

    judged = await asyncio.gather(*(one(known.scenario, known.talk) for known in KNOWN))
    agreed = total = 0
    for known, marks in zip(KNOWN, judged, strict=True):
        for name, holds in known.holds.items():
            total += 1
            if holds == (not marks[name]):
                agreed += 1
                continue
            print(f"\n{known.scenario}, {known.about}: {name}")
            print(f"  By hand: {holds}. The judge: {not holds}. {marks[name]}")
    print(f"\n{model} agrees on {agreed} of {total} marks.")
    return 0 if agreed == total else 1


if __name__ == "__main__":
    sys.exit(main())
