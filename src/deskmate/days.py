"""Study days: which days had study, each day's plan, and the check-in that opens Today.

A day's plan is made with the tutor and kept in ``.deskmate/days/YYYY-MM-DD.json``. An item that
points at a lane item, at one piece of it, or at reviews ticks itself as the work gets done; a free
task is ticked by the learner. A new plan carries over what mattered from the last one instead of
adding up everything missed, and each carried item remembers the day it was first planned.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import chain
from typing import Any

from . import pieces, profiles, review, skills
from .chats import Chat, ChatStore, item_chat, now
from .config import Config, LaneConfig
from .files import StudyFileError, read_text, write_text
from .plan import Item, SectionNotFound, label, plain
from .progress import activity
from .shorten import shorten
from .views import item_done, plan_groups, solved_problems

KINDS = ("lane", "reviews", "task")
MAX_ITEMS = 8
MAX_MINUTES = 240
_WEEK = 7
_LOOK_BACK = 14  # days searched for the last study day and the last plan
_TEXT = 160


class PlanError(Exception):
    """A plan the app can't keep, in words the tutor can act on."""


@dataclass(frozen=True)
class _Done:
    """What ticks plan items by itself."""

    solved: frozenset[str]  # coding problems, by their key
    reviews: frozenset[str]  # days whose review was finished
    pieces: frozenset[tuple[str, str, str]]  # lane, item and day of each piece finished

    @classmethod
    def read(cls, config: Config) -> _Done:
        chats = ChatStore(config.chats).list()
        return cls(
            solved_problems(config),
            frozenset(review.days_done(config, chats)),
            pieces.finished(chats),
        )


def check_in(config: Config, today: date) -> dict[str, Any]:
    """Where the learner stands as a day starts: the days they studied, how the last plan went,
    and today's plan, if there is one yet."""
    studied = studied_days(config, today - timedelta(days=_LOOK_BACK), today)
    yesterday = today - timedelta(days=1)
    streak, day = 0, today if today in studied else yesterday
    while day in studied:
        streak += 1
        day -= timedelta(days=1)
    done = _Done.read(config)
    previous = _previous_plan(config, today)
    plan = load_plan(config, today)
    week = [today - timedelta(days=n) for n in range(_WEEK - 1, -1, -1)]
    recent = [
        _with_status(config, made, done) for day in week[:-1] if (made := load_plan(config, day))
    ]
    return {
        "today": today.isoformat(),
        "studiedToday": today in studied,
        "yesterday": {"date": yesterday.isoformat(), "studied": yesterday in studied},
        "lastStudied": max((d.isoformat() for d in studied if d < today), default=None),
        "streak": streak,
        "week": [{"date": d.isoformat(), "studied": d in studied} for d in week],
        "previous": previous
        and _with_status(config, previous, done)
        | {"studied": date.fromisoformat(previous["date"]) in studied},
        "recent": [
            {key: made[key] for key in ("date", "start", "done", "total")}
            | {"studied": date.fromisoformat(made["date"]) in studied}
            for made in recent
        ],
        "plan": plan and _with_status(config, plan, done),
    }


def plans(config: Config, first: date, last: date) -> list[dict[str, Any]]:
    """Every plan made from ``first`` to ``last``, oldest first, each with its status."""
    done = _Done.read(config)
    found = (load_plan(config, first + timedelta(days=n)) for n in range((last - first).days + 1))
    return [_with_status(config, plan, done) for plan in found if plan]


def studied_days(config: Config, first: date, last: date) -> set[date]:
    """Days with any study: reviews, tutor or mock messages, notes, log rows, coding practice."""
    counts = activity(config, first, last)
    days = {date.fromisoformat(day) for day, kinds in counts.items() if any(kinds.values())}
    for day in profiles.daily_activity(config.profiles, config.profile_cache):
        when = _date(day)
        if when and first <= when <= last:
            days.add(when)
    return days


def load_plan(config: Config, day: date) -> dict[str, Any] | None:
    """The plan made for ``day``, or None when there is none or it can't be read."""
    try:
        plan = json.loads(read_text(config.days / f"{day.isoformat()}.json"))
    except (StudyFileError, ValueError):
        return None
    valid = isinstance(plan, dict) and isinstance(plan.get("items"), list)
    return plan if valid and all(isinstance(item, dict) for item in plan["items"]) else None


def save_plan(
    config: Config,
    day: date,
    items: list[dict[str, Any]],
    *,
    start: str = "",
    note: str = "",
    chat: str = "",
) -> dict[str, Any]:
    """Make ``day``'s plan, replacing any made earlier that day, and return it with its status.

    Raises PlanError for an item the app can't find or that is already done.
    """
    if not items:
        raise PlanError("A plan needs at least one item.")
    if len(items) > MAX_ITEMS:
        raise PlanError(f"Keep a day to {MAX_ITEMS} items at most; fewer is better.")
    done = _Done.read(config)
    kept = [_item(config, day, raw, done) for raw in items]
    earlier = load_plan(config, day)
    _carry(config, kept, _previous_plan(config, day), earlier, done)
    plan = {
        "date": day.isoformat(),
        "made": now(),
        "chat": chat,
        "start": shorten(start, 40),
        "note": shorten(note, 300),
        "items": kept,
    }
    config.days.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_text(config.days / f"{day.isoformat()}.json", json.dumps(plan, indent=2) + "\n")
    return _with_status(config, plan, done)


def set_task_done(config: Config, day: date, index: int, done: bool) -> dict[str, Any]:
    """Tick or untick one of the day's free tasks; the other items tick themselves."""
    plan = load_plan(config, day)
    if plan is None:
        raise PlanError("There is no plan for that day.")
    if not 0 <= index < len(plan["items"]) or plan["items"][index].get("kind") != "task":
        raise PlanError("That item ticks itself as the work gets done.")
    plan["items"][index]["done"] = done
    write_text(config.days / f"{day.isoformat()}.json", json.dumps(plan, indent=2) + "\n")
    return _with_status(config, plan, _Done.read(config))


def tick_task(config: Config, day: date, task: str, done: bool) -> dict[str, Any]:
    """Tick or untick the day's task called ``task``: the tutor knows tasks by their text."""
    plan = load_plan(config, day)
    if plan is None:
        raise PlanError("There is no plan for today yet.")
    tasks = [(at, str(item.get("text", ""))) for at, item in enumerate(plan["items"])]
    tasks = [(at, text) for at, text in tasks if plan["items"][at].get("kind") == "task"]
    wanted = task.strip().casefold()
    found = [at for at, text in tasks if text.casefold() == wanted] or [
        at for at, text in tasks if wanted and wanted in text.casefold()
    ]
    if len(found) != 1:
        names = "; ".join(text for _, text in tasks) or "none"
        raise PlanError(
            f'Today\'s plan has no task "{task}". Its tasks: {names}. '
            "Lane and review items tick themselves."
        )
    return set_task_done(config, day, found[0], done)


def start_item(config: Config, day: date, index: int) -> dict[str, Any]:
    """The day's item ``index``, to start or carry on in a chat. Reviews start in Review
    instead."""
    plan = load_plan(config, day)
    if plan is None or not 0 <= index < len(plan["items"]):
        raise PlanError("That item is no longer on today's plan.")
    item = _with_status(config, plan, _Done.read(config))["items"][index]
    if item["kind"] == "reviews":
        raise PlanError("Reviews start from the Review page.")
    return item


def remember_chat(config: Config, day: date, index: int, item: dict[str, Any], chat: str) -> None:
    """Keep the chat an item was started in, so it can be continued, unless the plan was remade
    meanwhile and that item moved."""
    plan = load_plan(config, day)
    if plan and index < len(plan["items"]) and _identity(plan["items"][index]) == _identity(item):
        plan["items"][index]["chat"] = chat
        write_text(config.days / f"{day.isoformat()}.json", json.dumps(plan, indent=2) + "\n")


def short_sitting(
    config: Config, plan: dict[str, Any] | None, chats: list[Chat], solved: frozenset[str]
) -> dict[str, Any] | None:
    """The item to get on with in a few minutes: the first one left on today's plan, or else the
    one studied last, or else a lane's next. ``chats`` are newest first. An item with every piece
    finished only waits for its tick, so it is left out. None when nothing is left."""
    lanes = {lane.id: _lane_items(lane) for lane in config.lanes}
    wanted = [item for item in (plan or {}).get("items", []) if item["kind"] == "lane"]
    wanted = [item for item in wanted if not item["done"]]
    wanted += [item for chat in chats if isinstance(item := chat.meta.get("item"), dict)]
    found = (
        (str(item.get("lane")), _find(lanes.get(item.get("lane"), []), item)) for item in wanted
    )
    every = ((lane, item) for lane, items in lanes.items() for item in items)
    for lane, item in chain(found, every):
        if item is None or item_done(item, solved):
            continue
        studied_in = item_chat(chats, lane, item.key, item.code)
        far = pieces.view(next((chat for chat in chats if chat.id == studied_in), None))
        if far is None or far["next"]:
            return {
                "lane": lane,
                "key": item.key,
                "name": label(item),
                "piece": far["next"] if far else "",
                "minutes": pieces.MINUTES,
            }
    return None


def describe(check: dict[str, Any]) -> list[str]:
    """The check-in in a few lines, for the tutor's study snapshot."""
    today = date.fromisoformat(check["today"])
    week = [date.fromisoformat(day["date"]) for day in check["week"] if day["studied"]]
    past = [day for day in week if day < today]
    days = ", ".join(_day(day) for day in past) or "none"
    lines = [f"Study days: studied on {len(past)} of the last {_WEEK - 1} days ({days})."]
    if check["yesterday"]["studied"]:
        streak = check["streak"]
        lines[-1] += (
            f" Studied yesterday; {streak} days in a row." if streak > 1 else " Studied yesterday."
        )
    elif check["lastStudied"]:
        last = date.fromisoformat(check["lastStudied"])
        gap = (today - last).days - 1
        lines[-1] += f" Nothing logged for {_days(gap)}, since {_day(last)}."
    else:
        lines[-1] += f" Nothing logged in the last {_LOOK_BACK} days."
    lines[-1] += " Today: " + ("studied." if check["studiedToday"] else "nothing logged yet.")
    plan, previous = check["plan"], check["previous"]
    if plan:
        lines.append(f"Today's plan{_start(plan)}: {_progress(plan)}. {_items(plan)}{_note(plan)}")
    else:
        lines.append("No plan for today yet.")
    recent = check["recent"]
    if recent:
        made = "; ".join(map(_made, recent))
        lines.append(f"Plans made in the last {_WEEK - 1} days ({len(recent)}): {made}.")
    if previous:
        left = []
        for item in previous["items"]:
            if not item["done"]:
                since = _since(item.get("carried"), "first planned")
                left.append(f"{item['text']} ({since})" if since else item["text"])
        if left:
            when = _day(date.fromisoformat(previous["date"]))
            lines.append(f"Left from the last plan ({when}): {'; '.join(left)}.")
    return lines


def _made(plan: dict[str, Any]) -> str:
    """One past plan: "Wed 12-09 (start 8 pm): 0 of 3 done, nothing logged that day"."""
    logged = "" if plan["studied"] else ", nothing logged that day"
    done = f"{plan['done']} of {plan['total']} done"
    return f"{_day(date.fromisoformat(plan['date']))}{_start(plan)}: {done}{logged}"


def _item(config: Config, day: date, raw: dict[str, Any], finished: _Done) -> dict[str, Any]:
    kind = raw.get("kind")
    if kind not in KINDS:
        raise PlanError(f"An item's kind is one of {', '.join(KINDS)}.")
    minutes = max(1, min(MAX_MINUTES, _number(raw.get("minutes"), 30)))
    text = shorten(str(raw.get("text", "")), _TEXT)
    if kind == "reviews":
        when = skills.moment(day)
        left = review.overview(config, skills.build(config, when), when)["left"]
        if not left and day.isoformat() not in finished.reviews:
            raise PlanError("Nothing is left to review today, so leave the review out.")
        return {
            "kind": kind,
            "text": text
            or (f"Review {left} topic{'' if left == 1 else 's'}" if left else "Review"),
            "minutes": minutes,
        }
    if kind == "task":
        if not text:
            raise PlanError("A task needs text saying what to do.")
        return {"kind": kind, "text": text, "minutes": minutes, "done": False}
    wanted_lane = str(raw.get("lane", "")).strip().casefold()
    lane = next(
        (
            lane
            for lane in config.lanes
            if wanted_lane in {lane.id.casefold(), lane.name.casefold()}
        ),
        None,
    )
    if lane is None:
        names = ", ".join(lane.id for lane in config.lanes)
        raise PlanError(f'There is no lane "{raw.get("lane", "")}". The lanes are: {names}.')
    wanted = str(raw.get("item", "")).strip()
    items = _lane_items(lane)
    found = next((item for item in items if _names(item, wanted)), None)
    if found is None:
        open_items = [label(item) for item in items if not item_done(item, finished.solved)][:3]
        raise PlanError(
            f'{lane.name} has no item "{wanted}". Use its code or title, such as: '
            + "; ".join(open_items)
            + "."
        )
    if item_done(found, finished.solved):
        raise PlanError(f"{label(found)} is already done in {lane.name}.")
    piece = raw.get("piece") is True
    return {
        "kind": kind,
        "text": text or f"{'One piece of ' if piece else ''}{lane.name}: {label(found)}",
        "minutes": minutes,
        "lane": lane.id,
        "key": found.key,
        "code": found.code,
        "piece": piece,
    }


def _carry(
    config: Config,
    items: list[dict[str, Any]],
    previous: dict[str, Any] | None,
    earlier: dict[str, Any] | None,
    done: _Done,
) -> None:
    """Mark items left undone in the last plan, and keep the ticks and chats of a plan remade
    the same day."""
    missed: dict[tuple[str, str], str] = {}
    if previous:
        for item in _with_status(config, previous, done)["items"]:
            if not item["done"] and item["kind"] != "reviews":
                missed[_identity(item)] = item.get("carried") or previous["date"]
    before = (earlier or {}).get("items", [])
    ticked = {_identity(item) for item in before if item.get("done") is True}
    chats = {_identity(item): item["chat"] for item in before if item.get("chat")}
    for item in items:
        if since := missed.get(_identity(item)):
            item["carried"] = since
        if item["kind"] == "task" and _identity(item) in ticked:
            item["done"] = True
        if chat := chats.get(_identity(item)):
            item["chat"] = chat


def _identity(item: dict[str, Any]) -> tuple[str, str]:
    if item.get("kind") == "lane":
        return (str(item.get("lane")), str(item.get("code") or item.get("key")))
    return (str(item.get("kind")), str(item.get("text", "")).casefold())


def _with_status(config: Config, plan: dict[str, Any], finished: _Done) -> dict[str, Any]:
    """The plan with each item's ``done`` worked out from the learner's files."""
    lanes: dict[str, list[Item]] = {}
    items = []
    for item in plan["items"]:
        kind = item.get("kind")
        if kind == "lane":
            lane = config.lane(str(item.get("lane", "")))
            if lane and lane.id not in lanes:
                lanes[lane.id] = _lane_items(lane)
            found = _find(lanes.get(lane.id, []) if lane else [], item)
            done = found is not None and (
                item_done(found, finished.solved)
                or (item.get("piece") is True and _piece_done(item, found, plan, finished))
            )
            if found is not None:
                # Its key and code as they are now, in case its text changed since.
                item = {**item, "label": label(found), "key": found.key, "code": found.code}
        elif kind == "reviews":
            done = plan.get("date") in finished.reviews
        else:
            done = item.get("done") is True
        items.append({**item, "done": done})
    return {
        **plan,
        "items": items,
        "done": sum(item["done"] for item in items),
        "total": len(items),
        "minutes": sum(_number(item.get("minutes"), 0) for item in items),
    }


def _piece_done(item: dict[str, Any], found: Item, plan: dict[str, Any], finished: _Done) -> bool:
    """Whether a piece of a lane item was finished on the day of the plan."""
    names = [name for name in (found.key, found.code) if name]
    return any((item["lane"], name, plan.get("date")) in finished.pieces for name in names)


def _find(items: list[Item], wanted: dict[str, Any]) -> Item | None:
    """The lane item a plan item points at: the same text, or failing that the same code."""
    by_key = next((item for item in items if item.key == wanted.get("key")), None)
    code = wanted.get("code")
    return by_key or next((item for item in items if code and item.code == code), None)


def _lane_items(lane: LaneConfig) -> list[Item]:
    try:
        return [item for group in plan_groups(lane, read_text(lane.file)) for item in group.items]
    except (StudyFileError, SectionNotFound):
        return []


def _names(item: Item, wanted: str) -> bool:
    wanted = wanted.casefold()
    return bool(wanted) and wanted in {
        item.code.casefold(),
        plain(item.title).casefold(),
        label(item).casefold(),
    }


def _previous_plan(config: Config, day: date) -> dict[str, Any] | None:
    for back in range(1, _LOOK_BACK + 1):
        plan = load_plan(config, day - timedelta(days=back))
        if plan:
            return plan
    return None


def _date(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _day(day: date) -> str:
    return f"{day:%a} {day:%m-%d}"


def _days(count: int) -> str:
    return "1 day" if count == 1 else f"{count} days"


def _start(plan: dict[str, Any]) -> str:
    return f" (start {plan['start']})" if plan.get("start") else ""


def _progress(plan: dict[str, Any]) -> str:
    return f"{plan['done']} of {plan['total']} done, about {plan['minutes']} min"


def _items(plan: dict[str, Any]) -> str:
    parts = []
    for item in plan["items"]:
        mark = "[x]" if item["done"] else "[ ]"
        since = _since(item.get("carried"), "carried over from")
        details = ", ".join(filter(None, [f"{item['minutes']} min", since]))
        parts.append(f"{mark} {item['text']} ({details})")
    return "; ".join(parts) + "."


def _since(carried: Any, words: str) -> str:
    """For an item carried over, ``words`` and the day it was first planned, such as "first
    planned Wed 12-09"; otherwise nothing."""
    when = _date(str(carried)) if carried else None
    return f"{words} {_day(when)}" if when else ""


def _note(plan: dict[str, Any]) -> str:
    return f" Note: {plan['note']}" if plan.get("note") else ""


def _number(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
