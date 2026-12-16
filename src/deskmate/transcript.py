"""What the interviewer says aloud, apart from what it shows.

When the candidate is listening, the interviewer starts each reply with its transcript, in
<say>...</say>: the same reply as a person would say it, with formulas in words and code
described. The screen shows the rest, and the voice reads the transcript. Replies stream in
pieces, so a tag can arrive cut in two: until it is whole, it shows on neither side.
"""

from __future__ import annotations

OPEN, CLOSE = "<say>", "</say>"


def split(raw: str, finished: bool = False) -> tuple[str, str | None, bool]:
    """The text to show and the transcript to read, from a reply as written so far, or all of it
    once ``finished``, and whether the transcript is complete. The transcript is None when the
    reply has none (yet)."""
    shown: list[str] = []
    said: list[str] = []
    rest = raw
    closed = True
    while True:
        start = rest.find(OPEN)
        if start < 0:
            shown.append(rest if finished else _unfinished(rest, OPEN))
            break
        shown.append(rest[:start])
        end = rest.find(CLOSE, start)
        if end < 0:
            tail = rest[start + len(OPEN) :]
            said.append(tail if finished else _unfinished(tail, CLOSE))
            closed = finished
            break
        said.append(rest[start + len(OPEN) : end])
        rest = rest[end + len(CLOSE) :]
    transcript = " ".join(" ".join(part.split()) for part in said if part.strip())
    text = "".join(shown)
    # The transcript comes first, so what follows it starts with a space or a blank line.
    return (text.lstrip() if said else text), (transcript if said else None), closed


def _unfinished(text: str, tag: str) -> str:
    """``text`` without the start of ``tag`` it may end on, such as "<sa" of "<say>"."""
    for size in range(min(len(tag) - 1, len(text)), 0, -1):
        if text.endswith(tag[:size]):
            return text[:-size]
    return text
