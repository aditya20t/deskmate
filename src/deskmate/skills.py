"""The skill map: how well the learner knows each skill, from what the app has seen.

A skill is one idea the learner can be checked on, named in a few words, such as "KV cache".
Three kinds of check show how well it is known, and each names its skill the same way:
- review cards, whose topic is the skill they test: right is strong, missed is a gap;
- practice interviews, where the interviewer notes each topic as strong, shaky or a gap;
- Buddy's notes from study chats (the note_skill tool), kept in .deskmate/skills.jsonl. A note
  can also say a skill was studied without being checked.

A skill's state comes from its checks: solid, fading (solid, but by the FSRS memory model likely
slipping by now), shaky, a gap, or new when it was never checked.

A skill named like a plan item belongs to that item. Any other skill belongs to the items its
checks came from: a chat started for an item, the cards added in that chat, interviews set up
from it, and notes Buddy made about an item. So a chat on self-attention that finds a gap in the
KV cache files it under the KV cache item, when the plan has one. Skills that belong to no item
show outside the plan, by subject.
"""

from __future__ import annotations

import json
import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fsrs import Card as Memory
from fsrs import Rating, Scheduler

from . import reviews
from .cards import Deck, parse_deck
from .chats import Chat, ChatStore, now
from .config import Config, LaneConfig
from .files import StudyFileError, read_text
from .mock_types import mock_name
from .plan import Group, Item, SectionNotFound, label, plain
from .views import item_done, plan_groups, solved_problems

VERDICTS = ("strong", "shaky", "gap", "studied")
CHECKED = ("strong", "shaky", "gap")
WEAK = ("gap", "shaky", "fading")  # weakest first: what to practise
NEXT_UP = 3  # how many things Next up offers at a time
MINUTES_EACH = 5
NAME_LENGTH = 80
_EVIDENCE_SHOWN = 20
_NAMES_SHOWN = 25  # skill names per state in Buddy's snapshot
_WEEK = timedelta(days=7)
_QUOTE = 160
_RATINGS = {"strong": Rating.Good, "shaky": Rating.Hard, "gap": Rating.Again}
_CARD_VERDICTS = {"right": "strong", "partly": "shaky", "missed": "gap"}
_MEMORY = Scheduler(enable_fuzzing=False)
_SEPARATORS = re.compile(r"(?:[^\w+#]|_)+")
_lock = threading.Lock()

Unit = tuple[str, str]  # a plan item, by its lane's ID and its key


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
    source: str  # "card", "interview" or "chat"
    verdict: str  # one of VERDICTS
    what: str  # where it happened, such as "Card C0014"
    said: str  # the check in a few words, to say why a skill is weak: "Missed card C0014"
    note: str
    link: str | None


@dataclass
class _Skill:
    id: str
    name: str
    track: str  # the subject, such as nlp; "" when nothing says
    evidence: list[Evidence] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)  # IDs of its cards in the deck
    units: set[Unit] = field(default_factory=set)


@dataclass(frozen=True)
class _Status:
    state: str
    recall: float  # how likely the learner recalls it now, by FSRS; 0 when never checked
    checks: tuple[Evidence, ...]


class _Plan:
    """Every item of every lane, to find the one a chat, a card or a note was about."""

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
    plan = _Plan(config)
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
    _append(config, entry)
    if where is None:
        return ""
    item = plan.items[where]
    return item.code or plain(item.title)


def skill_map(config: Config, when: datetime) -> dict[str, Any]:
    """The plan item by item, how well each skill is known at ``when``, what changed in the
    week before, and what to practise next."""
    built = _build(config, when)
    skills, status = built.skills, built.status
    before = {key: _status(skill, when - _WEEK).state for key, skill in skills.items()}
    return {
        "next": _next_up(built),
        "week": _week(skills, status, before),
        "areas": built.areas,
        "skills": [
            _skill_view(skill, status[skill.id], when)
            for skill in sorted(skills.values(), key=lambda skill: skill.name.casefold())
        ],
    }


@dataclass(frozen=True)
class _Built:
    skills: dict[str, _Skill]
    status: dict[str, _Status]
    areas: list[dict[str, Any]]

    def weakest_first(self, keys: Any) -> list[str]:
        """Skills by state, weakest first, then least likely remembered."""
        return sorted(
            keys,
            key=lambda key: (
                _rank(self.status[key].state),
                self.status[key].recall,
                self.skills[key].name.casefold(),
            ),
        )


def _build(config: Config, when: datetime) -> _Built:
    chats = ChatStore(config.chats).list()
    plan = _Plan(config)
    skills = _gather(config, chats, plan)
    status = {key: _status(skill, when) for key, skill in skills.items()}
    return _Built(skills, status, _areas(config, plan, skills, status, _studied(chats, plan)))


def describe(config: Config, when: datetime) -> list[str]:
    """The skill map in a few lines, for Buddy: how each skill stands, so it can bring back the
    weak ones and name skills the same way when it notes one or adds a card."""
    data = skill_map(config, when)
    if not data["skills"]:
        return []
    lines = ["Skill map, from cards, interviews and your notes (reuse these names):"]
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


@dataclass(frozen=True)
class Practice:
    """What a practice chat covers: skills by ID and plan items by unit key, with their names."""

    skills: list[str]
    units: list[str]
    names: list[str]


def practice(
    config: Config, when: datetime, skill_ids: list[str], unit_keys: list[str]
) -> Practice:
    """The skills and plan items of these that are on the map: the skills in Next up's order,
    weakest first, then the items in the plan's order."""
    built = _build(config, when)
    chosen = built.weakest_first({key for key in skill_ids if key in built.skills})
    wanted = set(unit_keys)
    items = [unit for unit in _units(built.areas) if unit["lane"] and unit["key"] in wanted]
    names = [built.skills[key].name for key in chosen] + [unit["title"] for unit in items]
    return Practice(chosen, [unit["key"] for unit in items], names)


def practice_brief(config: Config, when: datetime, chosen: dict[str, Any]) -> str:
    """What Buddy needs to know to practise these: each skill's state and recent checks, its
    cards (so the questions can be new), and each plan item's details."""
    data = skill_map(config, when)
    found = {skill["id"]: skill for skill in data["skills"]}
    units = {unit["key"]: unit for unit in _units(data["areas"])}
    deck = _deck(config)
    blocks = []
    for key in chosen.get("skills") or []:
        skill = found.get(key)
        if skill is None:
            continue
        checks = f"{skill['checks']} {'check' if skill['checks'] == 1 else 'checks'}"
        lines = [
            f"- {skill['name']}: {_STATE_WORDS[skill['state']]}, from {checks}. {skill['why']}"
        ]
        lines += [
            f"  - {item['at']}, {item['what']}: {item['verdict']}."
            + (f" {item['note']}" if item["note"] else "")
            for item in skill["evidence"][:4]
        ]
        cards = [card for card in deck.cards if skill_id(card.topic) == key]
        lines += [f"  - Its card {card.id} asks: {_quote(card.question)}" for card in cards[:3]]
        blocks.append("\n".join(lines))
    plan = _Plan(config)
    for key in chosen.get("units") or []:
        unit = units.get(key)
        item = plan.items.get((unit["lane"], unit["item"])) if unit else None
        if unit is None or item is None:
            continue
        name = label(item)
        detail = f" ({plain(item.detail)})" if item.detail else ""
        blocks.append(
            f"- Plan item {name}{detail}: done, never checked. Note what you check here with "
            f'unit "{item.code or plain(item.title)}".'
        )
    return "\n".join(blocks)


_STATE_WORDS = {
    "gap": "a gap",
    "shaky": "shaky",
    "fading": "fading",
    "new": "not checked yet",
    "solid": "solid",
}


def _gather(config: Config, chats: list[Chat], plan: _Plan) -> dict[str, _Skill]:
    """Every skill, with the evidence on it and the plan items it belongs to."""
    skills: dict[str, _Skill] = {}
    by_id = {chat.id: chat for chat in chats}

    def add(name: str, track: str) -> _Skill | None:
        key = skill_id(name)
        if not key or key == "general":  # a card written without a topic says nothing
            return None
        skill = skills.get(key)
        if skill is None:
            skill = skills[key] = _Skill(key, " ".join(name.split()), track.strip())
        elif not skill.track:
            skill.track = track.strip()
        return skill

    for entry in _log(config):
        skill = add(entry["skill"], str(entry.get("track") or ""))
        if skill is None:
            continue
        chat = by_id.get(str(entry.get("chat")))
        unit = plan.find(entry.get("unit"))
        if unit:
            skill.units.add(unit)
        verdict = entry["verdict"]
        skill.evidence.append(
            Evidence(
                at=entry["at"],
                source="chat",
                verdict=verdict,
                what=chat.title if chat else "A chat with Buddy",
                said=f"{verdict.capitalize()} when Buddy checked it",
                note=str(entry.get("note") or ""),
                link=f"/buddy/{chat.id}" if chat else None,
            )
        )

    for chat in chats:
        if chat.kind != "mock" or chat.meta.get("state") != "done":
            continue  # the interviewer's notes stay hidden until the interview is over
        at = _time(chat.meta.get("finished")) or _time(chat.updated)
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
                )
            )

    deck = _deck(config)
    added = _cards_added(chats)
    for card in deck.cards:
        skill = add(card.topic, card.track)
        if skill is not None:
            skill.cards.append(card.id)
            skill.units |= _chat_units(added.get(card.id), by_id, plan)
    for entry in reviews.ratings(config):
        card = deck.find(entry["card"])
        topic = card.topic if card else str(entry.get("topic") or "")
        skill = add(topic, card.track if card else str(entry.get("track") or ""))
        at = _time(entry["at"])
        if skill is None or at is None:
            continue  # a card taken out of the deck before ratings kept their topic
        right = entry["result"] == "right"
        answer = " ".join(str(entry.get("answer") or "").split())
        skill.evidence.append(
            Evidence(
                at=at,
                source="card",
                verdict=_CARD_VERDICTS.get(entry["result"], "gap"),
                what=f"Card {entry['card']}",
                said=f"{'Partly right on' if entry['result'] == 'partly' else 'Missed'} card "
                f"{entry['card']}",
                note=f"You answered: {_quote(answer)}" if answer and not right else "",
                link=None,
            )
        )

    for skill in skills.values():
        skill.evidence.sort(key=lambda evidence: evidence.at)
        skill.units = set(plan.named(skill.name)) or skill.units
    return skills


def _chat_units(
    chat: Chat | None, by_id: dict[str, Chat], plan: _Plan, depth: int = 0
) -> set[Unit]:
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


def _cards_added(chats: list[Chat]) -> dict[str, Chat]:
    """The chat each card was added in and kept, newest first if an ID was used twice."""
    added: dict[str, Chat] = {}
    for chat in chats:
        for message in chat.messages:
            for part in message.get("parts") or []:
                if part.get("kind") != "cards":
                    continue
                for card in part.get("cards") or []:
                    if not card.get("removed"):
                        added.setdefault(str(card.get("id")), chat)
    return added


def _studied(chats: list[Chat], plan: _Plan) -> set[Unit]:
    """Plan items the learner studied in a chat started for them."""
    found = set()
    for chat in chats:
        unit = plan.find(chat.meta.get("item"))
        said = any(
            message["role"] == "learner" and not message.get("prompted")
            for message in chat.messages
        )
        if unit and said:
            found.add(unit)
    return found


def _status(skill: _Skill, when: datetime) -> _Status:
    """How well the skill is known at ``when``, from the checks made by then.

    The latest check decides, with the one or two before it: a gap after a right answer is
    shaky, and so is a right answer straight after a weak one. A right answer after another
    stays solid while FSRS says it is likely remembered, then it is fading."""
    checks = tuple(e for e in skill.evidence if e.verdict in CHECKED and e.at <= when)
    if not checks:
        return _Status("new", 0.0, ())
    memory = Memory()
    for check in checks:
        memory, _ = _MEMORY.review_card(memory, _RATINGS[check.verdict], check.at.astimezone(UTC))
    recall = _MEMORY.get_card_retrievability(memory, when.astimezone(UTC))
    verdicts = [check.verdict for check in checks]
    if verdicts[-1] == "gap":
        state = "shaky" if "strong" in verdicts[-3:-1] else "gap"
    elif verdicts[-1] == "shaky" or verdicts[-2:-1] in (["gap"], ["shaky"]):
        state = "shaky"
    else:
        state = "solid" if recall >= _MEMORY.desired_retention else "fading"
    return _Status(state, recall, checks)


def _why(skill: _Skill, status: _Status, when: datetime) -> str:
    """The evidence behind a skill's state, in a sentence or two."""
    checks = status.checks
    if not checks:
        studied = [e for e in skill.evidence if e.verdict == "studied"]
        if studied:
            return f"Studied {_ago(studied[-1].at, when)}, not checked yet."
        if skill.cards:
            return f"Card {skill.cards[0]} is in your deck, not reviewed yet."
        return "Not checked yet."
    last = checks[-1]
    if status.state == "solid":
        if len(checks) == 1:
            return f"Right {_ago(last.at, when)}, its only check so far."
        right = sum(check.verdict == "strong" for check in checks)
        return f"Right in {right} of {len(checks)} checks, the last {_ago(last.at, when)}."
    if status.state == "fading":
        return f"Right {_ago(last.at, when)} and not checked since, so it's likely slipping."
    if last.verdict == "strong":
        return (
            f"Right {_ago(last.at, when)}, but not the check before. One more right answer makes "
            "it solid."
        )
    weak = next(check for check in reversed(checks) if check.verdict != "strong")
    return f"{weak.said} {_ago(weak.at, when)}." + (f" {weak.note}" if weak.note else "")


def _skill_view(skill: _Skill, status: _Status, when: datetime) -> dict[str, Any]:
    shown = skill.evidence[::-1][:_EVIDENCE_SHOWN]
    return {
        "id": skill.id,
        "name": skill.name,
        "state": status.state,
        "checks": len(status.checks),
        "why": _why(skill, status, when),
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


def _areas(
    config: Config,
    plan: _Plan,
    skills: dict[str, _Skill],
    status: dict[str, _Status],
    studied: set[Unit],
) -> list[dict[str, Any]]:
    """Each lane's items in plan order, by group, then the skills outside every plan."""
    solved = solved_problems(config)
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
                done = item_done(item, solved)
                started = done or (lane.id, item.key) in studied or bool(ids)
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
    outside: dict[str, list[_Skill]] = defaultdict(list)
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


def _next_up(built: _Built) -> dict[str, Any]:
    """The weakest skills, least likely remembered first. When fewer than NEXT_UP are weak,
    plan items done but never checked fill the rest, earliest in the plan first."""
    weak_keys = (key for key, status in built.status.items() if status.state in WEAK)
    weak = built.weakest_first(weak_keys)[:NEXT_UP]
    units: list[str] = []
    titles: set[str] = set()
    for unit in _units(built.areas):
        if len(weak) + len(units) >= NEXT_UP:
            break
        title = unit["title"].casefold()
        if unit["done"] and unit["state"] == "new" and title not in titles:
            units.append(unit["key"])
            titles.add(title)
    return {"skills": weak, "units": units, "minutes": MINUTES_EACH * (len(weak) + len(units))}


def _week(
    skills: dict[str, _Skill], status: dict[str, _Status], before: dict[str, str]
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


def _units(areas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [unit for area in areas for group in area["groups"] for unit in group["units"]]


def _deck(config: Config) -> Deck:
    try:
        return parse_deck(read_text(config.deck.path))
    except StudyFileError:
        return Deck([], [], [])


def _log(config: Config) -> list[dict[str, Any]]:
    """Buddy's notes, each with its time read; a line that can't be read is skipped."""
    try:
        lines = config.skill_log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    notes = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("verdict") not in VERDICTS:
            continue
        at = _time(entry.get("at"))
        if at is not None and isinstance(entry.get("skill"), str):
            notes.append(entry | {"at": at})
    return notes


def _append(config: Config, entry: dict[str, Any]) -> None:
    try:
        with _lock:
            config.skill_log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with config.skill_log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise StudyFileError(f"Could not save {config.skill_log}: {exc}") from exc


def _time(value: Any) -> datetime | None:
    """A saved time, read as local time when it has no zone."""
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.astimezone()


def _day(at: datetime) -> str:
    return at.astimezone().date().isoformat()


def _ago(at: datetime, when: datetime) -> str:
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


def _quote(text: str) -> str:
    line = " ".join(text.split())
    return f'"{line if len(line) <= _QUOTE else line[: _QUOTE - 3] + "..."}"'
