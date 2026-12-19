"""The skill map: how well the learner knows each skill, from what the app has seen.

A skill is one idea the learner can be checked on, named in a few words, such as "KV cache".
Three kinds of check show how well it is known, each strong, shaky or a gap:
- reviews, where Buddy asks one question on each topic that is due (see review.py);
- study chats, where Buddy notes how the learner did on a skill (the note_skill tool), or that a
  skill was studied without being checked;
- practice interviews, where the interviewer notes each topic.
The first two are kept in .deskmate/skills.jsonl, and the last with its interview.

A skill's state comes from its checks: solid, fading (solid, but by the FSRS memory model likely
slipping by now), shaky, a gap, or new when it was never checked.

Review only asks about what the learner has studied. A skill counts as studied once it came up in
a study chat or a review, was strong in an interview, or belongs to a plan item that is done or
was studied with Buddy. One that an interview found weak before that is something to learn first,
and so is one the learner says they haven't studied.

A skill named like a plan item belongs to that item. Any other skill belongs to the items its
checks came from: a chat started for an item, interviews set up from it, and notes Buddy made
about an item. So a chat on self-attention that finds a gap in the KV cache files it under the KV
cache item, when the plan has one. Skills that belong to no item show outside the plan, by
subject.
"""

from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal

from . import memory
from .chats import Chat, ChatStore, now
from .config import Config, LaneConfig
from .files import StudyFileError, read_text
from .mock_types import mock_name
from .plan import Group, Item, SectionNotFound, label, plain
from .views import item_done, plan_groups, solved_problems

CHECKED = tuple(memory.RATINGS)  # strong, shaky, gap
VERDICTS = (*CHECKED, "studied")
UNSTUDIED, DROPPED = "unstudied", "dropped"  # why a skill is not asked about in Review
NAME_LENGTH = 80
_EVIDENCE_SHOWN = 20
_NAMES_SHOWN = 25  # skill names per state in Buddy's snapshot
_WEEK = timedelta(days=7)
_SEPARATORS = re.compile(r"(?:[^\w+#]|_)+")
_lock = threading.Lock()

Unit = tuple[str, str]  # a plan item, by its lane's ID and its key
Place = Literal["review", "learn", "out"]  # asked about in Review, to learn first, or neither


class SkillError(Exception):
    """A note Buddy can't make. The message says why."""


def moment(day: date) -> datetime:
    """Now, on ``day``: the app's today, which tests can set, at the time of day it is."""
    return datetime.combine(day, datetime.now().time()).astimezone()


def skill_id(name: str) -> str:
    """The same for every way of writing a skill's name: "KV-cache" and "kv cache" are one."""
    return _SEPARATORS.sub("-", name.casefold()).strip("-")


@dataclass(frozen=True)
class Evidence:
    """One thing that showed how well a skill is known."""

    at: datetime
    source: str  # "review", "interview" or "chat"
    verdict: str  # one of VERDICTS
    what: str  # where it happened, such as "Concept interview"
    said: str  # the check in a few words, to say why a skill is weak: "Shaky in your review"
    note: str
    link: str | None
    chat: str = ""  # the chat or interview it happened in
    question: str = ""  # what was asked, in a review


@dataclass
class Skill:
    id: str
    name: str
    track: str  # the subject, such as nlp; "" when nothing says
    evidence: list[Evidence] = field(default_factory=list)
    units: set[Unit] = field(default_factory=set)
    papers: set[str] = field(default_factory=set)  # papers it was studied in, by slug
    lessons: list[tuple[datetime, str]] = field(default_factory=list)  # chats held to learn it
    marks: list[tuple[datetime, str]] = field(default_factory=list)  # UNSTUDIED or DROPPED


@dataclass(frozen=True)
class Status:
    state: str
    recall: float  # how likely the learner recalls it now, by FSRS; 0 when never checked
    stability: float  # days until that chance falls to 90%; 0 when never checked
    checks: tuple[Evidence, ...]
    place: Place
    due: date | None  # the day Review asks about it next, when its place is there


class Plan:
    """Every item of every lane, to find the one a chat or a note was about."""

    def __init__(self, config: Config) -> None:
        self.lanes: list[tuple[LaneConfig, list[Group]]] = []
        for lane in config.lanes:
            try:
                groups = plan_groups(lane, read_text(lane.file))
            except (StudyFileError, SectionNotFound):
                continue  # Today explains the problem; the map shows the lanes it can read
            if any(group.items for group in groups):
                self.lanes.append((lane, groups))
        self.items: dict[Unit, Item] = {
            (lane.id, item.key): item
            for lane, groups in self.lanes
            for group in groups
            for item in group.items
        }

    def find(self, ref: Any) -> Unit | None:
        """The item a chat or note was about: the same text, or failing that the same code."""
        if not isinstance(ref, dict):
            return None
        lane, key, code = ref.get("lane"), ref.get("key"), ref.get("code")
        if (lane, key) in self.items:
            return (str(lane), str(key))
        return next(
            (
                unit
                for unit, item in self.items.items()
                if code and unit[0] == lane and item.code == code
            ),
            None,
        )

    def named(self, text: str) -> list[Unit]:
        """The items called ``text``: by code, by title, or both, as in "C1-K1 Self-attention"."""
        wanted = " ".join(text.split()).casefold()
        return [
            unit
            for unit, item in self.items.items()
            if wanted
            and wanted
            in {item.code.casefold(), plain(item.title).casefold(), label(item).casefold()}
        ]

    def ref(self, unit: Unit) -> dict[str, str]:
        return {"lane": unit[0], "key": unit[1], "code": self.items[unit].code}


def note(
    config: Config, chat: Chat, name: str, verdict: str, text: str, unit: str = "", track: str = ""
) -> str:
    """Save Buddy's note on how the learner did on a skill. Returns the plan item it was filed
    under, as its code or title, or "" for none."""
    name = " ".join(name.split())
    if not skill_id(name) or len(name) > NAME_LENGTH:
        raise SkillError('Name the skill in a few words, such as "KV cache".')
    if verdict not in VERDICTS:
        raise SkillError(f"The verdict must be one of: {', '.join(VERDICTS)}.")
    plan = Plan(config)
    if unit.strip():
        found = plan.named(unit)
        if not found:
            raise SkillError(
                f'No plan item is called "{unit.strip()}". Give an item\'s code or title from the '
                "plan, or leave unit out."
            )
        where: Unit | None = found[0]
    else:
        chats = ChatStore(config.chats).list()
        by_id = {chat.id: chat for chat in chats} | {chat.id: chat}
        where = next(iter(_chat_units(chat, by_id, plan)), None)
    entry: dict[str, Any] = {"at": now(), "skill": name, "verdict": verdict, "note": text}
    entry |= {"chat": chat.id} | ({"track": track.strip()} if track.strip() else {})
    if where:
        entry["unit"] = plan.ref(where)
    if chat.meta.get("paper"):
        entry["paper"] = chat.meta["paper"]
    save(config, entry)
    if where is None:
        return ""
    item = plan.items[where]
    return item.code or plain(item.title)


def skill_map(built: Built, when: datetime) -> dict[str, Any]:
    """The plan item by item, how well each skill is known at ``when``, and what changed in the
    week before."""
    skills, status = built.skills, built.status
    before = {key: _status(skill, when - _WEEK, built).state for key, skill in skills.items()}
    return {
        "week": _week(skills, status, before),
        "areas": built.areas,
        "skills": [
            _skill_view(skill, status[skill.id], when)
            for skill in sorted(skills.values(), key=lambda skill: skill.name.casefold())
        ],
    }


@dataclass(frozen=True)
class Built:
    """Every skill and how it stands, with the plan and the chats it was worked out from."""

    plan: Plan
    chats: dict[str, Chat]  # by ID, newest first
    solved: frozenset[str]
    studied: frozenset[Unit]  # plan items studied in a chat started for them
    skills: dict[str, Skill]
    status: dict[str, Status] = field(default_factory=dict)
    areas: list[dict[str, Any]] = field(default_factory=list)

    def weakest_first(self, keys: Iterable[str]) -> list[str]:
        """Skills by state, weakest first, then least likely remembered."""
        return sorted(
            keys,
            key=lambda key: (
                _rank(self.status[key].state),
                self.status[key].recall,
                self.skills[key].name.casefold(),
            ),
        )

    def done(self, unit: Unit) -> bool:
        return item_done(self.plan.items[unit], self.solved)


def build(config: Config, when: datetime) -> Built:
    chats = ChatStore(config.chats).list()
    plan = Plan(config)
    built = Built(
        plan=plan,
        chats={chat.id: chat for chat in chats},
        solved=solved_problems(config),
        studied=frozenset(_studied(chats, plan)),
        skills=_gather(config, chats, plan),
    )
    built.status.update({key: _status(skill, when, built) for key, skill in built.skills.items()})
    built.areas.extend(_areas(built))
    return built


def describe(built: Built, when: datetime) -> list[str]:
    """The skill map in a few lines, for Buddy: how each skill stands, so it can bring back the
    weak ones and name skills the same way when it notes one."""
    data = skill_map(built, when)
    if not data["skills"]:
        return []
    lines = ["Skill map, from reviews, interviews and your notes (reuse these names):"]
    for state, heading in _HEADINGS:
        names = [skill["name"] for skill in data["skills"] if skill["state"] == state]
        if names:
            lines.append(f"- {heading}: {_listed(names, _NAMES_SHOWN)}.")
    untested = [
        f"{unit['code']} {unit['title']}".strip()
        for area in data["areas"]
        for group in area["groups"]
        for unit in group["units"]
        if unit["done"] and unit["state"] == "new"
    ]
    if untested:
        lines.append(f"- Plan items done but never checked: {_listed(untested, 8)}.")
    return lines


_HEADINGS = (
    ("gap", "Gaps"),
    ("shaky", "Shaky"),
    ("fading", "Fading"),
    ("new", "Not checked yet"),
    ("solid", "Solid"),
)


def _gather(config: Config, chats: list[Chat], plan: Plan) -> dict[str, Skill]:
    """Every skill, with the evidence on it and the plan items it belongs to."""
    skills: dict[str, Skill] = {}
    by_id = {chat.id: chat for chat in chats}

    def add(name: str, track: str) -> Skill | None:
        key = skill_id(name)
        if not key:
            return None
        skill = skills.get(key)
        if skill is None:
            skill = skills[key] = Skill(key, " ".join(name.split()), track.strip())
        elif not skill.track:
            skill.track = track.strip()
        return skill

    for entry in log(config):
        skill = add(entry["skill"], str(entry.get("track") or ""))
        if skill is None:
            continue
        chat = by_id.get(str(entry.get("chat")))
        unit = plan.find(entry.get("unit"))
        if unit:
            skill.units.add(unit)
        paper = entry.get("paper") or (chat.meta.get("paper") if chat else None)
        if paper:
            skill.papers.add(str(paper))
        verdict = entry["verdict"]
        if verdict in (UNSTUDIED, DROPPED):
            skill.marks.append((entry["at"], verdict))
            continue
        review = entry.get("topic") is not None
        skill.evidence.append(
            Evidence(
                at=entry["at"],
                source="review" if review else "chat",
                verdict=verdict,
                what="Review" if review else chat.title if chat else "A chat with Buddy",
                said=f"{verdict.capitalize()} "
                + ("in your review" if review else "when Buddy checked it"),
                note=str(entry.get("note") or ""),
                link=_chat_link(chat),
                chat=chat.id if chat else "",
                question=str(entry.get("question") or ""),
            )
        )

    for chat in chats:
        about = chat.meta.get("skill")
        said = last_said(chat)
        if isinstance(about, dict) and said:
            skill = add(str(about.get("name") or ""), "")
            if skill is not None:
                skill.lessons.append((said, chat.id))

    for chat in chats:
        if chat.kind != "mock" or chat.meta.get("state") != "done":
            continue  # the interviewer's notes stay hidden until the interview is over
        at = read_time(chat.meta.get("finished")) or read_time(chat.updated)
        if at is None:
            continue
        units = _chat_units(chat, by_id, plan)
        name = mock_name(str(chat.meta.get("type", "")))
        for topic in chat.meta.get("notes") or []:
            if not isinstance(topic, dict) or topic.get("verdict") not in CHECKED:
                continue
            skill = add(str(topic.get("topic", "")), "")
            if skill is None:
                continue
            skill.units |= units
            verdict = str(topic["verdict"])
            skill.evidence.append(
                Evidence(
                    at=at,
                    source="interview",
                    verdict=verdict,
                    what=name,
                    said=f"{verdict.capitalize()} in your {name.lower()}",
                    note=str(topic.get("note") or ""),
                    link=f"/interviews/{chat.id}",
                    chat=chat.id,
                )
            )

    for skill in skills.values():
        skill.evidence.sort(key=lambda evidence: evidence.at)
        skill.units = set(plan.named(skill.name)) or skill.units
    return skills


def _chat_units(chat: Chat | None, by_id: dict[str, Chat], plan: Plan, depth: int = 0) -> set[Unit]:
    """The plan item a chat is about: the one it was started for, or the one of the chat it came
    from (an interview set up in it, going over an interview, or carrying it on)."""
    if chat is None or depth > 3:
        return set()
    unit = plan.find(chat.meta.get("item"))
    if unit:
        return {unit}
    for key in ("from", "interview", "continues"):
        source = by_id.get(str(chat.meta.get(key) or ""))
        if source is not None:
            return _chat_units(source, by_id, plan, depth + 1)
    return set()


def _chat_link(chat: Chat | None) -> str | None:
    if chat is None:
        return None
    return f"/review/{chat.id}" if chat.kind == "review" else f"/buddy/{chat.id}"


def last_said(chat: Chat) -> datetime | None:
    """When the learner last wrote something of their own in the chat, if they ever did."""
    times = [
        read_time(message.get("at")) or read_time(chat.updated)
        for message in chat.messages
        if message["role"] == "learner" and not message.get("prompted")
    ]
    return max((at for at in times if at), default=None)


def _studied(chats: list[Chat], plan: Plan) -> set[Unit]:
    """Plan items the learner studied in a chat started for them."""
    found = set()
    for chat in chats:
        unit = plan.find(chat.meta.get("item"))
        if unit and last_said(chat):
            found.add(unit)
    return found


def _status(skill: Skill, when: datetime, built: Built) -> Status:
    """How well the skill is known at ``when``, from the checks made by then.

    The latest check decides, with the one or two before it: a gap after a right answer is
    shaky, and so is a right answer straight after a weak one. A right answer after another
    stays solid while FSRS says it is likely remembered, then it is fading."""
    checks = tuple(e for e in skill.evidence if e.verdict in CHECKED and e.at <= when)
    place, since = _place(skill, when, built)
    # Never asked about on the day it was studied.
    rested = since.astimezone(when.tzinfo).date() + timedelta(days=1) if since else when.date()
    if not checks:
        return Status("new", 0.0, 0.0, (), place, rested if place == "review" else None)
    kept = memory.after((check.at, check.verdict) for check in checks)
    recall = memory.chance(kept, when)
    verdicts = [check.verdict for check in checks]
    if verdicts[-1] == "gap":
        state = "shaky" if "strong" in verdicts[-3:-1] else "gap"
    elif verdicts[-1] == "shaky" or verdicts[-2:-1] in (["gap"], ["shaky"]):
        state = "shaky"
    else:
        state = "solid" if recall >= memory.RETENTION else "fading"
    due = None
    if place == "review":
        due = max(memory.due(kept, when), rested) if since else memory.due(kept, when)
    return Status(state, recall, kept.stability or 0.0, checks, place, due)


def _place(skill: Skill, when: datetime, built: Built) -> tuple[Place, datetime | None]:
    """Whether Review asks about the skill at ``when``, and when it was last studied, if that is
    known. What the learner said about it stands until they study it again."""
    marks = [mark for mark in skill.marks if mark[0] <= when]
    marked, mark = max(marks, default=(None, ""))
    evidence = [e for e in skill.evidence if e.at <= when and (marked is None or e.at > marked)]
    studied = [e.at for e in evidence if e.source != "interview" or e.verdict == "strong"]
    studied += [at for at, _ in skill.lessons if at <= when and (marked is None or at > marked)]
    if studied:
        return "review", max(studied)
    if marked is None and any(unit in built.studied or built.done(unit) for unit in skill.units):
        return "review", None
    return ("learn" if evidence or mark == UNSTUDIED else "out"), None


def why(skill: Skill, status: Status, when: datetime) -> str:
    """The evidence behind a skill's state, in a sentence or two."""
    checks = status.checks
    if not checks:
        if status.place == "learn":
            return "You said you haven't studied it yet."
        if status.place == "out":
            return "Left out of Review, as you asked."
        studied = [e.at for e in skill.evidence] + [at for at, _ in skill.lessons]
        if studied:
            return f"Studied {ago(max(studied), when)}, not checked yet."
        return "Not checked yet."
    last = checks[-1]
    if status.state == "solid":
        if len(checks) == 1:
            return f"Right {ago(last.at, when)}, its only check so far."
        right = sum(check.verdict == "strong" for check in checks)
        return f"Right in {right} of {len(checks)} checks, the last {ago(last.at, when)}."
    if status.state == "fading":
        return f"Right {ago(last.at, when)} and not checked since, so it's likely slipping."
    if last.verdict == "strong":
        return (
            f"Right {ago(last.at, when)}, but not the check before. One more right answer makes "
            "it solid."
        )
    weak = next(check for check in reversed(checks) if check.verdict != "strong")
    return f"{weak.said} {ago(weak.at, when)}." + (f" {weak.note}" if weak.note else "")


def _skill_view(skill: Skill, status: Status, when: datetime) -> dict[str, Any]:
    shown = skill.evidence[::-1][:_EVIDENCE_SHOWN]
    return {
        "id": skill.id,
        "name": skill.name,
        "state": status.state,
        "place": status.place,
        "checks": len(status.checks),
        "why": why(skill, status, when),
        "last": _day(skill.evidence[-1].at) if skill.evidence else None,
        "evidence": [
            {
                "at": _day(evidence.at),
                "source": evidence.source,
                "verdict": evidence.verdict,
                "what": evidence.what,
                "note": evidence.note,
                "link": evidence.link,
            }
            for evidence in shown
        ],
    }


def _areas(built: Built) -> list[dict[str, Any]]:
    """Each lane's items in plan order, by group, then the skills outside every plan."""
    plan, skills, status = built.plan, built.skills, built.status
    on: dict[Unit, list[str]] = defaultdict(list)
    for skill in sorted(skills.values(), key=lambda skill: skill.name.casefold()):
        for unit in skill.units:
            on[unit].append(skill.id)
    areas = []
    for lane, groups in plan.lanes:
        shown = []
        for group in groups:
            units = []
            for item in group.items:
                ids = on.get((lane.id, item.key), [])
                done = item_done(item, built.solved)
                started = done or (lane.id, item.key) in built.studied or bool(ids)
                units.append(
                    {
                        "key": f"{lane.id}:{item.key}",
                        "lane": lane.id,
                        "item": item.key,
                        "code": item.code,
                        "title": plain(item.title),
                        "done": done,
                        "state": _unit_state([status[key].state for key in ids], started),
                        "skills": ids,
                    }
                )
            if units:
                shown.append({"name": group.name, "units": units})
        areas.append({"name": lane.name, "lane": lane.id, "groups": shown})
    outside: dict[str, list[Skill]] = defaultdict(list)
    for skill in skills.values():
        if not skill.units:
            outside[skill.track.casefold()].append(skill)
    if outside:
        groups = [
            {
                "name": subject or "Other",
                "units": [
                    {
                        "key": f"skill:{skill.id}",
                        "lane": None,
                        "item": None,
                        "code": "",
                        "title": skill.name,
                        "done": None,
                        "state": status[skill.id].state,
                        "skills": [skill.id],
                    }
                    for skill in sorted(members, key=lambda skill: skill.name.casefold())
                ],
            }
            for subject, members in sorted(outside.items(), key=lambda pair: (not pair[0], pair[0]))
        ]
        name = "Outside your plan" if plan.lanes else "Your skills"
        areas.append({"name": name, "lane": None, "groups": groups})
    return areas


def _unit_state(states: list[str], started: bool) -> str:
    """A plan item as its weakest checked skill. Started but never checked is "new"."""
    checked = [state for state in states if state != "new"]
    if checked:
        return min(checked, key=_rank)
    return "new" if started else "none"


def _rank(state: str) -> int:
    return ("gap", "shaky", "fading", "new", "solid").index(state)


def _week(
    skills: dict[str, Skill], status: dict[str, Status], before: dict[str, str]
) -> list[dict[str, str]]:
    """Skills that got solid, started fading, or turned out weak in the last seven days."""
    changes = []
    for key in sorted(skills, key=lambda key: skills[key].name.casefold()):
        old, new = before[key], status[key].state
        if (
            (new == "solid" and old != "solid")
            or (new == "fading" and old == "solid")
            or (new in ("gap", "shaky") and old in ("solid", "fading", "new"))
        ):
            changes.append({"id": key, "from": old, "to": new})
    return changes


def log(config: Config) -> list[dict[str, Any]]:
    """Buddy's notes, oldest first, each with its time read. A line that can't be read is skipped,
    and so is a review's note on a topic that it noted again later."""
    try:
        lines = config.skill_log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    notes: dict[Any, dict[str, Any]] = {}
    for index, line in enumerate(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("skill"), str):
            continue
        at, topic = read_time(entry.get("at")), entry.get("topic")
        if at is not None:
            key = index if topic is None else (entry.get("chat"), str(topic))
            notes.pop(key, None)  # so the later one also takes the later place
            notes[key] = entry | {"at": at}
    known = (*VERDICTS, UNSTUDIED, DROPPED)
    return [entry for entry in notes.values() if entry.get("verdict") in known]


def save(config: Config, entry: dict[str, Any]) -> None:
    """Add a note to the log."""
    try:
        with _lock:
            config.skill_log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with config.skill_log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise StudyFileError(f"Could not save {config.skill_log}: {exc}") from exc


def read_time(value: Any) -> datetime | None:
    """A saved time, read as local time when it has no zone."""
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.astimezone()


def _day(at: datetime) -> str:
    return at.astimezone().date().isoformat()


def ago(at: datetime, when: datetime) -> str:
    days = (when.astimezone().date() - at.astimezone().date()).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{days // 7} weeks ago"
    return f"{days // 30} months ago"


def _listed(names: list[str], limit: int) -> str:
    shown = "; ".join(names[:limit])
    return shown + (f"; and {len(names) - limit} more" if len(names) > limit else "")
