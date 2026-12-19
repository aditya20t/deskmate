"""Cutting text short, for titles and lists."""

from __future__ import annotations

import re

_FORMULA = r"\$\$.+?\$\$|\$[^$\s](?:[^$]*[^$\s])?\$(?!\d)|\\\(.+?\\\)|\\\[.+?\\\]|`[^`]+`"
_FORMULAS = re.compile(_FORMULA)
_WORD = re.compile(rf"(?:{_FORMULA}|\S)+")  # a formula or code with spaces in it is one word
_COMMAND = re.compile(r"\\[A-Za-z]+")
_UNSEEN = re.compile(r"[\\{}$^_`\s]")


def shorten(text: str, limit: int) -> str:
    """``text`` on one line and about ``limit`` long as it is seen: cut between words, never
    inside a formula or code, which would then show as raw signs."""
    line = " ".join(str(text).split())
    if len(line) <= limit:
        return line
    end = seen = 0
    for word in _WORD.finditer(line):
        seen += _width(word.group()) + (1 if end else 0)
        if seen > limit:
            if end == 0:  # one very long word, or a formula, which stays whole
                end = word.end() if _FORMULAS.match(word.group()) else limit
            return line[:end].rstrip(" .,:;-") + ("..." if end < len(line) else "")
        end = word.end()
    return line


def _width(word: str) -> int:
    """About how many characters a word takes once its formulas are drawn."""
    return len(_FORMULAS.sub(lambda part: _UNSEEN.sub("", _COMMAND.sub("x", part[0])), word))
