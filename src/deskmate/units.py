"""The plan items and units that cards wait for, as in "Due: after A3".

A card on something not studied yet waits for the plan item or unit that teaches it, named by its
code ("C1-K2" for an item, "A3" for a unit headed "A3. Least squares") or by its title. An item is
done when it is ticked, or every problem it links to is solved; a unit, when all its items are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import Config
from .files import StudyFileError, read_text
from .plan import SectionNotFound, label, plain
from .views import item_done, plan_groups, solved_problems

_UNIT = re.compile(r"^(?P<code>[A-Z]{1,4}\d+[a-z]?)[.:)]?\s+(?P<title>.+)$")
_NOTE = re.compile(r"\s*\([^()]*\)$")  # "(week 3)"


@dataclass(frozen=True)
class Unit:
    ref: str  # how a card names it: its code, or else its title
    name: str  # its code and title, to show
    done: int  # items done
    total: int

    @property
    def finished(self) -> bool:
        return self.total > 0 and self.done == self.total


class Units:
    """Every plan item and unit in the learner's lanes, to find the one a card waits for."""

    def __init__(self, config: Config) -> None:
        solved = solved_problems(config)
        self._units: list[tuple[set[str], Unit]] = []
        for lane in config.lanes:
            try:
                groups = plan_groups(lane, read_text(lane.file))
            except (StudyFileError, SectionNotFound):
                continue  # Today explains the problem
            for group in groups:
                heading = _UNIT.match(group.name)
                code, title = (heading["code"], heading["title"]) if heading else ("", group.name)
                name = f"{code} {_NOTE.sub('', title)}".strip()
                done = sum(item_done(item, solved) for item in group.items)
                unit = Unit(code or title, name, done, len(group.items))
                self._add({code, title, _NOTE.sub("", title), group.name}, unit)
                for item in group.items:
                    ref = item.code or plain(item.title)
                    unit = Unit(ref, label(item), int(item_done(item, solved)), 1)
                    self._add({item.code, plain(item.title), label(item)}, unit)

    def _add(self, names: set[str], unit: Unit) -> None:
        self._units.append(({_key(name) for name in names if name.strip()}, unit))

    def find(self, name: str) -> Unit | None:
        """The unit or item called ``name``, by its code or its title."""
        wanted = _key(_NOTE.sub("", name))
        return next((unit for keys, unit in self._units if wanted in keys), None)

    def ready(self, name: str) -> bool:
        """Whether the unit or item called ``name`` is done. One the plan doesn't have isn't."""
        unit = self.find(name)
        return unit is not None and unit.finished


def _key(name: str) -> str:
    return " ".join(name.split()).casefold()
