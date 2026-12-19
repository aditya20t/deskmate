"""The made-up study folder each sample chat runs in: Sam, a backend engineer who is preparing for
machine learning interviews."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

CONFIG = """\
[review]
topics_a_day = 2

[[lanes]]
id = "ml"
name = "ML concepts"
file = "plan.md"
section = "ML concepts"

[[lanes]]
id = "dsa"
name = "DSA"
file = "plan.md"
section = "DSA"

[[lanes]]
id = "lessons"
name = "Lessons"
file = "lessons.md"
lessons = true

[buddy]
instructions = "Never use an em dash. Use a plain hyphen instead."
about_me = ["about-me.md"]
{model}
[activity]
journal = "journal"

[[phases]]
name = "Cycle 1"
start = {start}
end = {end}
"""

ABOUT = """\
# About me

- Sam, backend engineer for six years. Strong in Python and systems.
- Goal: machine learning engineer interviews in about two months.
- Comfortable with linear algebra, gradient descent, and attention at the level of queries, keys
  and values.
- Haven't studied inference yet: no KV cache, quantization or batching.
- I learn best from small examples with numbers.
"""

PLAN = """\
# Plan

## ML concepts

### Week 1
- [x] W1-C1 Precision, recall and F1
- [x] W1-C2 Self-attention
- [ ] W1-C3 Softmax and temperature
- [ ] W1-C4 Optimizers: momentum and Adam

## DSA

### Week 1
- [x] W1-D1 Hash maps
- [ ] W1-D2 Sliding window
- [ ] W1-D3 Binary search
"""

LESSONS = """\
# Lessons

## Inference
- [ ] KV cache: what it stores and what it costs (about 20 min)
- [ ] Quantization basics: fewer bits per weight (about 25 min)
"""

JOURNAL = """\
# Attention from scratch

Wrote single-head attention in NumPy, about 50 minutes.

## Shaky
- I put the causal mask after the softmax. It belongs before it, as minus infinity on the scores.
- I said multi-head attention costs h times as much. The heads split the width, so the total cost
  stays about the same.

## Next
- Softmax and temperature.
"""

# Days ago, skill, plan item, verdict, note. The oldest are due for review.
NOTES = [
    (16, "Causal mask", "W1-C2", "strong", "Knew that a position must not see later ones."),
    (9, "Precision and recall", "W1-C1", "shaky", "Mixed up which drops as the threshold rises."),
    (1, "Causal mask", "W1-C2", "shaky", "Put the mask after the softmax instead of before it."),
    (1, "Multi-head attention", "W1-C2", "shaky", "Said h heads cost h times as much."),
]


def make(folder: Path, today: date, model: str = "") -> None:
    """Write the folder, with its dates counted back from ``today``. ``model`` is the one Buddy
    should run on, or empty for Claude Code's default."""
    data = folder / ".deskmate"
    journal = folder / "journal"
    data.mkdir(parents=True)
    journal.mkdir()
    config = CONFIG.format(
        model=f"model = {json.dumps(model)}\n" if model else "",
        start=today - timedelta(days=12),
        end=today + timedelta(days=8),
    )
    (data / "config.toml").write_text(config)
    (folder / "about-me.md").write_text(ABOUT)
    (folder / "plan.md").write_text(PLAN)
    (folder / "lessons.md").write_text(LESSONS)
    (journal / f"{today - timedelta(days=1)}-attention.md").write_text(JOURNAL)
    entries = [
        {
            "at": _evening(today - timedelta(days=ago)),
            "skill": skill,
            "verdict": verdict,
            "note": note,
            "chat": "",
            "track": "ml",
            "unit": {"lane": "ml", "code": code},
        }
        for ago, skill, code, verdict, note in NOTES
    ]
    (data / "skills.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in entries))


def _evening(day: date) -> str:
    return datetime.combine(day, time(20)).astimezone().isoformat(timespec="seconds")
