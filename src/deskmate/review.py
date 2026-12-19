"""Review: short questions on what the learner has studied, each back just before they would
forget it.

A topic to review is one of:
- a skill on the map that they studied (see skills.py), due by the FSRS memory model from how its
  checks went;
- a plan item that is done but was never checked;
- a paper they read with Buddy that was never checked.
Once checked, an item or a paper comes back as the skill it was checked on.

A review is a chat of its own kind. The app picks its topics and Buddy asks about them one at a
time, in its own words, from what the learner studied. Buddy notes how each went (the
finish_topic tool), and the app works out when it comes back. Nothing else is kept: what is due
always follows from the plan, the chats and the log of checks.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import zip_longest
from typing import Any

from . import skills
from .chats import Chat, ChatStore, item_chat
from .config import Config
from .plan import label, plain
from .skills import Built
from .views import item_material

MINUTES = 2  # about how long a topic takes
MAX_CHOSEN = 10  # topics the learner can pick for one review
SKIPPED = "skipped"
OUTCOMES = (*skills.CHECKED, SKIPPED, skills.UNSTUDIED, skills.DROPPED)
# How long topics are likely remembered, for Progress, as (key, fewer days than).
STRENGTHS = (("week", 7), ("month", 28), ("longer", None))
_WEAK_DAYS = 21  # how far back Buddy hears of weak answers
_WEAK_SHOWN = 5
_LEARN_SHOWN = 8
# How hard to ask about a topic, by whether they know it already.
_CENTRAL_IDEA = "the central idea, as one plain why, how or what question. No twist, no what-if."
_NEW_ANGLE = "a new angle on it, as one question."
_EXCERPT = 1_500  # characters of an earlier lesson given to Buddy for one topic


class ReviewError(Exception):
    """A topic that can't be reviewed or finished as asked. The message says why."""


@dataclass(frozen=True)
class Topic:
    key: str  # "skill:kv-cache", "item:<lane>:<item key>" or "paper:<slug>"
    name: str
    where: str  # what the learner studied it in, such as "C1-K2 in Concepts"
    state: str  # as on the skill map
    why: str
    due: date | None

    def view(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "where": self.where,
            "state": self.state,
            "why": self.why,
        }


def overview(config: Config, built: Built, when: datetime) -> dict[str, Any]:
    """What Review, Today and Progress show: today's topics, the review under way, what was done
    today, and what to learn first."""
    day = when.date()
    todays = _reviews(built, day)
    started = next((chat for chat in todays if _plan(chat)["due"]), None)
    waiting = due(built, when)
    under_way = started is not None and not finished(started)
    if under_way and started:
        known = {topic.key: topic.view() for topic in _topics(built, when)}
        topics = [
            topic if topic.get("verdict") else known.get(topic["key"], {}) | topic
            for topic in _plan(started)["topics"]
        ]
        listed = {topic["key"] for topic in topics}
        later = sum(topic.key not in listed for topic in waiting)
    else:
        # Once today's review is done, the rest keeps for another day unless they ask for more.
        topics = [] if started else [topic.view() for topic in pick(waiting, config.review_topics)]
        later = len(waiting) - len(topics)
    left = sum(not topic.get("verdict") for topic in topics)
    upcoming = [status.due for status in built.status.values() if status.due and status.due > day]
    return {
        "topics": topics,
        "left": left,
        "minutes": left * MINUTES,
        "later": later,
        "more": min(later, config.review_topics),
        "chat": started.id if started and under_way else "",
        "done": [
            topic
            for chat in reversed(todays)
            for topic in _plan(chat)["topics"]
            if topic.get("verdict") in skills.CHECKED
        ],
        "nextDue": min(upcoming).isoformat() if upcoming else None,
        "learn": _to_learn(built, when),
    }


def due(built: Built, when: datetime) -> list[Topic]:
    """Every topic due by the day of ``when``: the ones that came up before, weakest first, then
    those never checked."""
    day = when.date()
    left_for_later = {
        topic["key"]
        for chat in _reviews(built, day)
        for topic in _plan(chat)["topics"]
        if topic.get("verdict") == SKIPPED
    }
    found = [topic for topic in _topics(built, when) if topic.due and topic.due <= day]
    return [topic for topic in found if topic.key not in left_for_later]


def pick(topics: list[Topic], limit: int) -> list[Topic]:
    """The first ``limit`` topics. When more than that came up before, the last place still goes
    to one never checked, so that new topics don't wait behind a backlog for ever."""
    fresh = next((topic for topic in topics if topic.state == "new"), None)
    chosen = topics[:limit]
    if fresh is None or fresh in chosen or limit < 2:
        return chosen
    return [*chosen[:-1], fresh]


def choose(config: Config, built: Built, when: datetime, keys: Iterable[str] = ()) -> list[Topic]:
    """The topics of a new review: the ones with these keys, whether due or not, or with none
    given, the next ones due."""
    wanted = set(keys)
    if not wanted:
        return pick(due(built, when), config.review_topics)
    return [topic for topic in _topics(built, when) if topic.key in wanted][:MAX_CHOSEN]


def plan(topics: list[Topic], day: date, *, is_due: bool) -> dict[str, Any]:
    """What a review chat keeps of its topics. Each gets how it went once it is finished."""
    return {
        "day": day.isoformat(),
        "due": is_due,
        "topics": [{"key": each.key, "name": each.name, "where": each.where} for each in topics],
    }


def current(chats: Iterable[Chat], day: date, keys: Iterable[str] = ()) -> Chat | None:
    """Today's review with exactly these topics, or with none given, of what was due, if it isn't
    finished: coming back carries it on."""
    wanted = set(keys)
    for chat in chats:
        review = chat.meta.get("review") if chat.kind == "review" else None
        if not review or review["day"] != day.isoformat() or finished(chat):
            continue
        same = {topic["key"] for topic in review["topics"]} == wanted
        if same if wanted else review["due"]:
            return chat
    return None


def finished(chat: Chat) -> bool:
    return all(topic.get("verdict") for topic in _plan(chat)["topics"])


def finish(
    config: Config,
    chat: Chat,
    number: int,
    verdict: str,
    when: datetime,
    *,
    skill: str = "",
    question: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Note how a topic of the review went, and return it with the day it comes back. Finishing
    it again replaces the note."""
    topics = _plan(chat)["topics"]
    if not 1 <= number <= len(topics):
        raise ReviewError(f"This review has topics 1 to {len(topics)}.")
    if number > (_open(topics) or len(topics)):
        raise ReviewError(f"That topic isn't open yet. {progress(chat)}")
    if verdict not in OUTCOMES:
        raise ReviewError(f"The verdict must be one of: {', '.join(OUTCOMES)}.")
    topic = topics[number - 1]
    kind, _, ref = topic["key"].partition(":")
    checked = verdict in skills.CHECKED
    name = " ".join(skill.split()) if kind != "skill" and checked else topic["name"]
    if not skills.skill_id(name) or (name != topic["name"] and len(name) > skills.NAME_LENGTH):
        raise ReviewError(
            f'Give the skill you checked on "{topic["name"]}" in a few words, such as "KV cache".'
        )
    at = when.isoformat(timespec="seconds")
    entry: dict[str, Any] = {"at": at, "skill": name, "verdict": verdict, "note": note}
    entry |= {"chat": chat.id, "topic": number}
    if question and checked:
        entry["question"] = question
    if kind == "item":
        lane, _, key = ref.rpartition(":")
        items = skills.Plan(config)
        if (lane, key) in items.items:
            entry["unit"] = items.ref((lane, key))
    elif kind == "paper":
        entry["paper"] = ref
    skills.save(config, entry)
    status = skills.build(config, when).status.get(skills.skill_id(name))
    back = status.due if status and checked else None
    topic |= {
        "verdict": verdict,
        "skill": name,
        "note": note,
        "back": back.isoformat() if back else None,
    }
    return dict(topic)


def checks(config: Config) -> list[dict[str, Any]]:
    """Every topic reviewed, by its day and whether the learner knew it."""
    reviewed = [
        {"day": entry["at"].astimezone().date().isoformat(), "right": entry["verdict"] == "strong"}
        for entry in skills.log(config)
        if entry.get("topic") is not None and entry["verdict"] in skills.CHECKED
    ]
    return _card_ratings(config) + reviewed


def days_done(config: Config) -> set[str]:
    """The days whose review was finished, as dates."""
    chats = [chat for chat in ChatStore(config.chats).list() if chat.kind == "review"]
    finished_on = {_plan(chat)["day"] for chat in chats if _plan(chat)["due"] and finished(chat)}
    return finished_on | {rating["day"] for rating in _card_ratings(config)}


def _card_ratings(config: Config) -> list[dict[str, Any]]:
    """The cards rated in versions of Deskmate that had a deck: those days count as studied."""
    try:
        lines = config.card_log.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    kept: list[dict[str, Any]] = []
    for line in lines:
        try:
            entry = json.loads(line)
            result, day = entry["result"], date.fromisoformat(entry["at"][:10])
        except (ValueError, TypeError, KeyError):
            continue
        if result == "undo":
            kept = kept[:-1]
        elif result in ("missed", "partly", "right"):
            kept.append({"day": day.isoformat(), "right": result == "right"})
    return kept


def strength(built: Built, when: datetime) -> list[dict[str, Any]]:
    """How many topics are likely remembered for how long, for Progress."""
    counts = Counter(
        next(key for key, below in STRENGTHS if below is None or status.stability < below)
        for status in built.status.values()
        if status.place == "review" and status.checks
    )
    counts["new"] = sum(topic.state == "new" for topic in _topics(built, when))
    counts["learn"] = sum(status.place == "learn" for status in built.status.values())
    keys = ("new", *(key for key, _ in STRENGTHS), "learn")
    return [{"key": key, "count": counts[key]} for key in keys]


def describe(config: Config, built: Built, when: datetime) -> list[str]:
    """Where review stands, in a few lines, for Buddy."""
    view = overview(config, built, when)
    if view["left"]:
        names = "; ".join(t["name"] for t in view["topics"] if not t.get("verdict"))
        how = "under way" if view["chat"] else "not started"
        lines = [
            f"Today's review: {_count(view['left'], 'topic')} left, about {view['minutes']} "
            f"minutes, {how}: {names}."
        ]
    elif view["done"]:
        lines = ["Today's review is done."]
    else:
        lines = ["Nothing is due for review today."]
    weak = [
        key
        for key, status in built.status.items()
        if status.place == "review"
        and status.checks
        and status.checks[-1].verdict != "strong"
        and when - status.checks[-1].at <= timedelta(days=_WEAK_DAYS)
    ]
    if weak:
        lines.append("Weak lately, weakest first:")
        for key in built.weakest_first(weak)[:_WEAK_SHOWN]:
            skill = built.skills[key]
            lines.append(f"- {skill.name}: {skills.why(skill, built.status[key], when)}")
    if view["learn"]:
        lines.append("To learn first (not studied yet, so Review doesn't ask about them):")
        lines += [f"- {each['name']}: {each['why']}" for each in view["learn"][:_LEARN_SHOWN]]
    return lines


def brief(config: Config, built: Built, chat: Chat, when: datetime) -> str:
    """What Buddy needs for the open topic: how it stands, what was asked before, and the material
    the learner studied, so the question is about that. Buddy gets the next topic only when it
    finishes this one, so no answer goes by without being noted."""
    topics = _plan(chat)["topics"]
    number = _open(topics)
    if number is None:
        return ""
    topic = topics[number - 1]
    kind, _, ref = topic["key"].partition(":")
    status = built.status.get(ref) if kind == "skill" else None
    known = status is not None and status.state in ("solid", "fading")
    lines = [
        f"{number}. {topic['name']} (studied in: {topic['where']})",
        f"   Ask: {_NEW_ANGLE if known else _CENTRAL_IDEA}",
    ]
    if kind == "skill":
        lines += _skill_brief(config, built, ref, when)
    elif kind == "item":
        lines += _item_brief(config, built, ref)
    else:
        lines += _paper_brief(config, built, ref)
    return "\n".join(lines)


def progress(chat: Chat) -> str:
    """Where the review is, for every message to Buddy."""
    topics = _plan(chat)["topics"]
    number = _open(topics)
    if number is None:
        return f"All {len(topics)} topics are finished."
    return (
        f"Topic {number} of {len(topics)} is open: {topics[number - 1]['name']}. Once they have "
        "answered it, call finish_topic, which also gives you the next one."
    )


def _open(topics: list[dict[str, Any]]) -> int | None:
    """The number of the topic Buddy is asking about: the first that isn't finished."""
    waiting = (number for number, topic in enumerate(topics, start=1) if not topic.get("verdict"))
    return next(waiting, None)


def _topics(built: Built, when: datetime) -> list[Topic]:
    """Every topic Review can ask about, due or not, in the order it would: checked before,
    weakest first; studied but never checked, oldest first; then plan items done but never
    checked, the latest of each lane first, taking the lanes in turn."""
    skilled = [key for key, status in built.status.items() if status.place == "review"]
    known = [_skill_topic(built, key, when) for key in built.weakest_first(skilled)]
    fresh = [topic for topic in known if topic.state == "new"] + _papers(built, when)
    fresh.sort(key=lambda topic: topic.due or when.date())
    return [topic for topic in known if topic.state != "new"] + fresh + _items(built, when)


def _skill_topic(built: Built, key: str, when: datetime) -> Topic:
    skill, status = built.skills[key], built.status[key]
    return Topic(
        key=f"skill:{key}",
        name=skill.name,
        where=_where(built, skill),
        state=status.state,
        why=skills.why(skill, status, when),
        due=status.due,
    )


def _where(built: Built, skill: skills.Skill) -> str:
    """What the learner studied a skill in: a plan item, a paper or a chat, or failing those, the
    interview that showed they know it."""
    for lane, groups in built.plan.lanes:
        for group in groups:
            for item in group.items:
                if (lane.id, item.key) in skill.units:
                    title = plain(item.title)
                    same = skills.skill_id(title) == skill.id  # its own name says nothing new
                    return _placed(item.code or (group.name if same else title), lane.name)
    for chat in built.chats.values():
        if chat.meta.get("paper") in skill.papers and chat.meta.get("title"):
            return f"the paper {chat.meta['title']}"
    lesson = _lesson(built, skill)
    if lesson:
        return f"your chat {lesson[0].title}"
    interview = next((e for e in skill.evidence if e.source == "interview"), None)
    return f"your {interview.what.lower()}" if interview else "your chats with Buddy"


def _placed(name: str, lane: str) -> str:
    return lane if name.casefold() in ("", lane.casefold()) else f"{name} in {lane}"


def _lesson(built: Built, skill: skills.Skill) -> tuple[Chat, datetime] | None:
    """The latest study chat the skill came up in, and when."""
    times = [(at, chat) for at, chat in skill.lessons]
    times += [(e.at, e.chat) for e in skill.evidence if e.source == "chat"]
    held = [(at, built.chats[chat]) for at, chat in times if chat in built.chats]
    at, chat = max(held, key=lambda pair: pair[0], default=(None, None))
    return (chat, at) if chat and at else None


def _items(built: Built, when: datetime) -> list[Topic]:
    lanes: list[list[Topic]] = []
    titles = {  # an item in two lanes is asked about once
        unit["title"].casefold()
        for area in built.areas
        for group in area["groups"]
        for unit in group["units"]
        if unit["skills"]
    }
    for area in built.areas:
        topics = []
        for group in area["groups"]:
            for unit in group["units"]:
                if not unit["done"] or unit["skills"] or unit["title"].casefold() in titles:
                    continue
                titles.add(unit["title"].casefold())
                where = _placed(unit["code"] or group["name"], area["name"])
                why = "Done in your plan, not checked yet."
                key = f"item:{unit['key']}"
                topics.append(Topic(key, unit["title"], where, "new", why, when.date()))
        lanes.append(topics[::-1])
    return [topic for turn in zip_longest(*lanes) for topic in turn if topic]


def _papers(built: Built, when: datetime) -> list[Topic]:
    """Papers read with Buddy that nothing was checked on yet."""
    checked = {slug for skill in built.skills.values() for slug in skill.papers}
    read: dict[str, tuple[datetime, str]] = {}
    for chat in built.chats.values():
        slug, said = str(chat.meta.get("paper") or ""), skills.last_said(chat)
        if chat.kind == "paper" and slug and said and slug not in checked:
            read[slug] = max(read.get(slug, (said, "")), (said, str(chat.meta.get("title"))))
    return [
        Topic(
            key=f"paper:{slug}",
            name=title,
            where="a paper you read with Buddy",
            state="new",
            why=f"Read {skills.ago(said, when)}, not checked yet.",
            due=said.astimezone(when.tzinfo).date() + timedelta(days=1),
        )
        for slug, (said, title) in read.items()
    ]


def _to_learn(built: Built, when: datetime) -> list[dict[str, str]]:
    keys = [key for key, status in built.status.items() if status.place == "learn"]
    return [
        {
            "id": key,
            "name": built.skills[key].name,
            "why": skills.why(built.skills[key], built.status[key], when),
        }
        for key in built.weakest_first(keys)
    ]


def learn_brief(built: Built, key: str, when: datetime) -> str:
    """What is known about a skill to learn, for the chat that teaches it."""
    skill, status = built.skills[key], built.status[key]
    lines = [f"{skill.name}: {skills.why(skill, status, when)}"]
    return "\n".join(lines + _checks(skill))


def _skill_brief(config: Config, built: Built, key: str, when: datetime) -> list[str]:
    skill, status = built.skills.get(key), built.status.get(key)
    if skill is None or status is None:
        return []
    lines = [f"   How it stands: {status.state}. {skills.why(skill, status, when)}"]
    lines += _checks(skill)
    for unit in sorted(skill.units):
        lines += _material(config, built, unit)
    for slug in sorted(skill.papers):
        lines += _paper_files(config, slug)
    lesson = _lesson(built, skill)
    return lines + (_excerpt(*lesson) if lesson else [])


def _checks(skill: skills.Skill) -> list[str]:
    lines = []
    for each in skill.evidence[::-1][:4]:
        day = each.at.astimezone().date().isoformat()
        asked = f' You asked: "{each.question}"' if each.question else ""
        lines.append(f"   - {day}, {each.what}: {each.verdict}. {each.note}{asked}".rstrip())
    return lines


def _item_brief(config: Config, built: Built, ref: str) -> list[str]:
    lane, _, key = ref.rpartition(":")
    item = built.plan.items.get((lane, key))
    if item is None:
        return []
    lines = _material(config, built, (lane, key))
    chat = built.chats.get(item_chat(built.chats.values(), lane, key, item.code))
    said = skills.last_said(chat) if chat else None
    return lines + (_excerpt(chat, said) if chat and said else [])


def _material(config: Config, built: Built, unit: skills.Unit) -> list[str]:
    """A plan item, and what the plan gives to study it from."""
    lane, item = config.lane(unit[0]), built.plan.items.get(unit)
    if lane is None or item is None:
        return []
    detail = f": {plain(item.detail)}" if item.detail else ""
    lines = [f"   - Plan item {label(item)}{detail} (in {lane.file})"]
    return lines + [f"   - {each}" for each in item_material(lane, item)]


def _paper_brief(config: Config, built: Built, slug: str) -> list[str]:
    chats = [chat for chat in built.chats.values() if chat.meta.get("paper") == slug]
    said = [(at, chat) for chat in chats if (at := skills.last_said(chat))]
    at, chat = max(said, key=lambda pair: pair[0], default=(None, None))
    return _paper_files(config, slug) + (_excerpt(chat, at) if chat and at else [])


def _paper_files(config: Config, slug: str) -> list[str]:
    return [f"   - The paper's text: {config.papers.folder / slug / 'paper.md'} (slug: {slug})"]


def _excerpt(chat: Chat, until: datetime) -> list[str]:
    """The end of what was said in a chat up to then: what the learner covered there."""
    said: list[str] = []
    for message in chat.messages:
        if message["role"] == "learner":
            at = skills.read_time(message.get("at"))
            if at and at > until:
                break
            if not message.get("prompted"):
                said.append(f"Learner: {message['text']}")
        else:
            text = "\n".join(p["text"] for p in message["parts"] if p["kind"] == "text").strip()
            if text:
                said.append(f"Buddy: {text}")
    text = "\n".join(said)[-_EXCERPT:].strip()
    if not text:
        return []
    return [
        f'   - From the lesson, in the chat "{chat.title}":',
        "   <lesson>",
        text,
        "   </lesson>",
    ]


def _reviews(built: Built, day: date) -> list[Chat]:
    """The reviews started on ``day``, newest first."""
    chats = [chat for chat in built.chats.values() if chat.kind == "review"]
    return [chat for chat in chats if _plan(chat)["day"] == day.isoformat()]


def _plan(chat: Chat) -> dict[str, Any]:
    return chat.meta.get("review") or {"day": "", "due": False, "topics": []}


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"
