"""The app's own actions, offered to Buddy as tools: skill notes, reviews, interviews, papers,
plans."""

from __future__ import annotations

import asyncio
import json
import re
import urllib.parse
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any, Protocol

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from . import days, handles, papers, pieces, profiles, review, skills
from .chats import Chat
from .config import PLATFORMS, Config, ConfigError
from .files import StudyFileError
from .mock_types import MOCK_TYPES
from .tutor_prompt import PAPER_GUIDE

SERVER = "study"
PREFIX = f"mcp__{SERVER}__"
MOCK_MINUTES = (15, 30, 45, 60)
VERDICTS = ("strong", "shaky", "gap")  # how a topic of an interview went


class Host(Protocol):
    """What the tools need from the chat they run in."""

    config: Config
    chat: Chat

    def show(self, part: dict[str, Any]) -> None: ...

    def new_mock(self, kind: str, focus: str, minutes: int, brief: str) -> Chat: ...

    def finish_mock(self, result: dict[str, Any]) -> None: ...

    def plan_interview(self, topics: list[str]) -> None: ...

    def note_topic(self, topic: str, verdict: str, note: str) -> None: ...

    def today(self) -> date: ...

    def finish_topic(
        self, number: int, verdict: str, **said: str
    ) -> tuple[dict[str, Any], str]: ...


def tool_names(chat: Chat) -> list[str]:
    return [PREFIX + name for name in _names(chat)]


def specs(host: Callable[[], Host], chat: Chat) -> list[SdkMcpTool[Any]]:
    """The tools for a chat. ``host`` gives the reply that is running when a tool is called."""
    tools = {spec.name: spec for spec in _tools(host)}
    return [tools[name] for name in _names(chat)]


def server(host: Callable[[], Host], chat: Chat) -> McpSdkServerConfig:
    """The tools for a chat, as Claude Code takes them."""
    return create_sdk_mcp_server(SERVER, tools=specs(host, chat))


_STUDY = (
    "note_skill",
    "create_mock",
    "add_paper",
    "show_figure",
    "show_page",
    "set_day_plan",
    "tick_task",
    "save_coding_profiles",
)
_INTERVIEW = ("plan_interview", "note_topic", "finish_mock")
_ITEM = ("split_item", "finish_piece")  # only in the chat of a plan item, which has the pieces


def _names(chat: Chat) -> tuple[str, ...]:
    if chat.kind == "mock":
        return _INTERVIEW
    if chat.kind == "review":  # finish_topic notes each answer, and twice would count twice
        return ("finish_topic", *(name for name in _STUDY if name != "note_skill"))
    return (*_STUDY, *_ITEM) if chat.meta.get("item") else _STUDY


_REGION = {
    "top": {"type": "number", "minimum": 0, "maximum": 1, "description": "Fraction of the page."},
    "bottom": {"type": "number", "minimum": 0, "maximum": 1},
    "left": {"type": "number", "minimum": 0, "maximum": 1},
    "right": {"type": "number", "minimum": 0, "maximum": 1},
}


def _tools(host: Callable[[], Host]) -> list[SdkMcpTool[Any]]:
    @tool(
        "note_skill",
        "Note how the learner did on a skill, as soon as an answer of theirs shows it, and when "
        "you teach one without checking it. It goes on their skill map, and Review asks "
        "about it again just before they would forget it. The learner sees each note as it is "
        "made.",
        {
            "type": "object",
            "properties": {
                "skill": {
                    "type": "string",
                    "description": "The skill in a few words, such as KV cache: as the skill map "
                    "in the snapshot names it, when it is the same idea.",
                },
                "verdict": {
                    "type": "string",
                    "enum": list(skills.VERDICTS),
                    "description": "strong: right, without help. shaky: partly right, vague, or "
                    "it needed a hint. gap: they didn't know, or it was wrong. studied: you "
                    "taught it but haven't checked it yet.",
                },
                "note": {
                    "type": "string",
                    "description": "One sentence to the learner: what they showed and what was "
                    "missing. Write math as $...$.",
                },
                "unit": {
                    "type": "string",
                    "description": "The plan item the skill belongs to, by its code (such as "
                    "C1-K2) or title. Leave it out for the item this chat was started for.",
                },
                "track": {
                    "type": "string",
                    "description": "Short subject name, such as nlp, math or dsa.",
                },
            },
            "required": ["skill", "verdict", "note"],
        },
    )
    async def note_skill(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        name = " ".join(_text(args["skill"]).split())
        verdict = str(args["verdict"]).strip().lower()
        filed = await asyncio.to_thread(
            skills.note,
            current.config,
            current.chat,
            name,
            verdict,
            _text(args["note"]),
            _text(args.get("unit", "")),
            _text(args.get("track", "")),
        )
        current.show({"kind": "step", "text": f"Noted on your skill map: {name}, {verdict}"})
        return _reply(f"Noted under {filed}." if filed else "Noted.")

    @tool(
        "create_mock",
        "Set up a practice interview with the AI interviewer, for the learner to start when "
        "ready. Types: "
        + "; ".join(f"{key}: {name}" for key, (name, _) in MOCK_TYPES.items())
        + ".",
        {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": list(MOCK_TYPES)},
                "focus": {"type": "string", "description": "What to test, in a few words."},
                "minutes": {"type": "integer", "enum": list(MOCK_MINUTES)},
                "brief": {
                    "type": "string",
                    "description": "For the interviewer, who never sees this chat: what the "
                    "learner covered here, what they got right, where they were shaky or wrong, "
                    "and what to probe. A few short lines.",
                },
            },
            "required": ["type", "focus", "minutes", "brief"],
        },
    )
    async def create_mock(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        mock = current.new_mock(
            args["type"], _text(args["focus"]), int(args["minutes"]), _text(args.get("brief", ""))
        )
        current.show(
            {"kind": "mock", "id": mock.id, "title": mock.title, **_mock_fields(mock.meta)}
        )
        return _reply(
            "Set up. The learner can start it now from its card in this chat, or later from "
            "Today. Reply in a line or two, and leave the questions to the interviewer."
        )

    @tool(
        "add_paper",
        "Save a paper to the learner's library from an arXiv or OpenReview link, or a PDF link, "
        "and get its text file and list of figures.",
        {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "An arXiv or OpenReview link, or a link to a PDF.",
                }
            },
            "required": ["source"],
        },
    )
    async def add_paper(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        try:
            meta = await asyncio.to_thread(
                papers.add_paper, current.config.papers.folder, args["source"]
            )
        except papers.PaperError as exc:
            if not exc.save_from:
                raise
            page = "/papers?" + urllib.parse.urlencode({"link": args["source"]})
            return _reply(
                f"{exc}\nThe Papers page walks the learner through it: open the PDF, save it, "
                f"upload it. Give them this link, written exactly so: [Open it on Papers]({page}). "
                "Once it is uploaded, the paper is in their library and you can read it together.",
                error=True,
            )
        current.show(_paper_part(meta))
        return _reply(_paper_brief(current.config, meta) + "\n\n" + PAPER_GUIDE)

    @tool(
        "show_figure",
        "Show the learner a real figure or table from a saved paper, by its label.",
        {
            "type": "object",
            "properties": {
                "paper": {"type": "string", "description": "The paper's slug from add_paper."},
                "label": {"type": "string", "description": 'Such as "Figure 2" or "Table 1".'},
            },
            "required": ["paper", "label"],
        },
    )
    async def show_figure(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        folder = current.config.papers.folder
        found = await asyncio.to_thread(papers.figure, folder, args["paper"], args["label"])
        current.show({"kind": "figure", "paper": args["paper"], "label": args["label"], **found})
        return _reply(f"Shown: {args['label']} (page {found['page']}).")

    @tool(
        "show_page",
        "Show the learner part of a page from a saved paper. The region is given as fractions "
        "of the page; it is widened to whole lines.",
        {
            "type": "object",
            "properties": {
                "paper": {"type": "string"},
                "page": {"type": "integer", "minimum": 1},
                **_REGION,
                "caption": {"type": "string", "description": "What the learner is looking at."},
            },
            "required": ["paper", "page"],
        },
    )
    async def show_page(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        meta = papers.get_paper(current.config.papers.folder, args["paper"])
        if meta is None:
            return _reply(f"No saved paper called {args['paper']}.", error=True)
        page = int(args["page"])
        if not 1 <= page <= meta["pages"]:
            return _reply(f"The paper has pages 1 to {meta['pages']}.", error=True)
        region = {key: float(args.get(key, default)) for key, default in _FULL_PAGE.items()}
        if region["top"] >= region["bottom"] or region["left"] >= region["right"]:
            return _reply(
                "The region is empty: top must be above bottom, left of right.", error=True
            )
        caption = args.get("caption", "")
        current.show(
            {"kind": "figure", "paper": args["paper"], "label": f"Page {page}", "page": page}
            | region
            | {"caption": caption}
        )
        return _reply(f"Shown: page {page}.")

    @tool(
        "plan_interview",
        "Plan the interview before your first question: the topics you will cover, in order. "
        "The candidate sees how many there are and which one you're on, never their names. Call "
        "it again to change the topics still ahead; those already noted stay.",
        {
            "type": "object",
            "properties": {
                "topics": {
                    "type": "array",
                    "items": {"type": "string", "description": "A few words naming the topic."},
                    "minItems": 1,
                    "maxItems": 8,
                }
            },
            "required": ["topics"],
        },
    )
    async def plan_interview(args: dict[str, Any]) -> dict[str, Any]:
        host().plan_interview([_text(topic) for topic in args["topics"] if _text(topic)])
        return _reply("Planned. The candidate sees only how many topics there are.")

    @tool(
        "note_topic",
        "When you leave a topic, note how it went, before the next topic's first question. The "
        "candidate sees the notes only when the interview is over, in its report.",
        {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "The topic, as you planned it."},
                "verdict": {
                    "type": "string",
                    "enum": list(VERDICTS),
                    "description": "strong: at the bar, without help. shaky: partly right, "
                    "vague, or it needed a hint. gap: they didn't know, or it was wrong.",
                },
                "note": {
                    "type": "string",
                    "description": "One sentence to the candidate, as you: what they showed and "
                    "what was missing. Write math as $...$.",
                },
            },
            "required": ["topic", "verdict", "note"],
        },
    )
    async def note_topic(args: dict[str, Any]) -> dict[str, Any]:
        verdict = str(args["verdict"]).strip().lower()
        if verdict not in VERDICTS:
            return _reply(f"The verdict must be one of: {', '.join(VERDICTS)}.", error=True)
        host().note_topic(_text(args["topic"]), verdict, _text(args["note"]))
        return _reply("Noted.")

    @tool(
        "finish_mock",
        "End the mock interview with the scorecard. Write math as $...$ and code as `code`.",
        {
            "type": "object",
            "properties": {
                "score": {"type": "integer", "minimum": 0, "maximum": 10},
                "summary": {"type": "string", "description": "Two sentences."},
                "strengths": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                "fixes": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                "better_answer": {
                    "type": "string",
                    "description": "For the weakest moment: what a strong answer would have said.",
                },
            },
            "required": ["score", "summary", "strengths", "fixes", "better_answer"],
        },
    )
    async def finish_mock(args: dict[str, Any]) -> dict[str, Any]:
        result = {
            "score": int(args["score"]),
            "summary": _text(args["summary"]),
            "strengths": [_text(text) for text in args["strengths"]],
            "fixes": [_text(text) for text in args["fixes"]],
            "better_answer": _text(args.get("better_answer", "")),
        }
        host().finish_mock(result)
        return _reply("Scorecard saved and shown to the learner.")

    @tool(
        "set_day_plan",
        "Save the learner's plan for today. It shows at the top of Today and replaces a plan "
        "made earlier today. Lane and review items tick themselves as the work gets done.",
        {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": _PLAN_ITEM,
                    "minItems": 1,
                    "maxItems": days.MAX_ITEMS,
                },
                "start": {
                    "type": "string",
                    "description": "When the learner said they would start, in their words, such "
                    'as "8 pm" or "after lunch".',
                },
                "note": {
                    "type": "string",
                    "description": "One line on what was dropped or moved to a later day, if "
                    "anything.",
                },
            },
            "required": ["items", "start"],
        },
    )
    async def set_day_plan(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        plan = await asyncio.to_thread(
            days.save_plan,
            current.config,
            current.today(),
            list(args["items"]),
            start=_text(args.get("start", "")),
            note=_text(args.get("note", "")),
            chat=current.chat.id,
        )
        current.show({"kind": "dayplan", **_plan_part(plan)})
        return _reply(
            "Saved. The learner sees it at the top of Today, where its items tick themselves as "
            "the work gets done. Confirm in a line or two; don't repeat the plan."
        )

    @tool(
        "tick_task",
        "Tick a task on today's plan once the learner has finished it, or untick one. Only "
        "tasks: lane and review items tick themselves.",
        {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "The task's text, as the snapshot shows it.",
                },
                "done": {"type": "boolean", "description": "False to untick it."},
            },
            "required": ["task"],
        },
    )
    async def tick_task(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        done = args.get("done", True) is not False
        await asyncio.to_thread(
            days.tick_task, current.config, current.today(), _text(args["task"]), done
        )
        return _reply("Done. Today shows it at once.")

    @tool(
        "split_item",
        "Split the plan item this chat is for into pieces of 10 to 15 minutes, in the order to "
        "do them, so the learner can get on with it whenever they have a little time. Finished "
        "pieces stay, so to change the rest, send only the pieces still to do.",
        {
            "type": "object",
            "properties": {
                "pieces": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "description": "What the piece covers, in about six words and without "
                        "a colon, such as Why the mask goes before the softmax. Write math as "
                        "$...$.",
                    },
                    "minItems": 1,
                    "maxItems": pieces.MAX,
                }
            },
            "required": ["pieces"],
        },
    )
    async def split_item(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        names = [piece["text"] for piece in pieces.split(current.chat, map(_text, args["pieces"]))]
        current.show({"kind": "pieces", "pieces": names})
        return _reply(
            f"Split. {pieces.describe(current.chat)} The learner sees the list, so don't repeat "
            "it. Go on with the next piece."
        )

    @tool(
        "finish_piece",
        "Tick a piece of this chat's plan item, as soon as the learner has shown that they have "
        "it. Today shows how far the item is.",
        {
            "type": "object",
            "properties": {
                "piece": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "The piece's number.",
                }
            },
            "required": ["piece"],
        },
    )
    async def finish_piece(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        number = int(args["piece"])
        piece = pieces.finish(current.chat, number, current.today())
        total = len(pieces.of(current.chat))
        done = f"Finished piece {number} of {total}: {piece['text']}"
        current.show({"kind": "step", "text": done})
        said = f"Ticked. {pieces.describe(current.chat)} "
        if pieces.view(current.chat)["next"]:
            said += "Don't start it in this reply: ask whether they want to go on now."
        else:
            said += (
                "So the whole item is done: propose ticking it in its plan file, or if that is "
                "read-only, say that they can tick it."
            )
        return _reply(said)

    @tool(
        "save_coding_profiles",
        "Save the learner's usernames on LeetCode, Codeforces or AtCoder, when they give you one "
        "and want it saved. Progress then shows their stats, and plan items that link to a "
        "problem they solved tick themselves. Each new username is looked up on its site first. "
        "Pass only the sites to change; an empty string removes one. Never guess a username.",
        {
            "type": "object",
            "properties": {
                platform: {
                    "type": "string",
                    "description": f"Username on {profiles.site_name(platform)}, or a link to "
                    "the profile.",
                }
                for platform in PLATFORMS
            },
        },
    )
    async def save_coding_profiles(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        changes = {name: args[name] for name in PLATFORMS if isinstance(args.get(name), str)}
        if not changes:
            return _reply("Name at least one site to change.", error=True)
        saved = await asyncio.to_thread(handles.update, current.config, changes)
        said = [
            f"{profiles.site_name(name)} {saved[name]}"
            if name in saved
            else f"{profiles.site_name(name)} removed"
            for name in PLATFORMS
            if name in changes
        ]
        current.show({"kind": "step", "text": f"Updated your coding profiles: {', '.join(said)}"})
        listed = ", ".join(f"{profiles.site_name(name)} {handle}" for name, handle in saved.items())
        return _reply(f"Saved. Coding profiles now: {listed or 'none'}. Progress shows them.")

    @tool(
        "finish_topic",
        "Finish the open topic of this review by noting how it went, and get the next one. The "
        "learner sees the result, and when the topic comes back. Finishing a topic again replaces "
        "its note, such as when you misjudged an answer.",
        {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "The topic's number in this review.",
                },
                "verdict": {
                    "type": "string",
                    "enum": list(review.OUTCOMES),
                    "description": "What they knew before you taught anything. strong: right on "
                    "their own; asking for other words or background doesn't change that. shaky: "
                    "partly right, vague, or it needed a hint. gap: they didn't know, or it was "
                    "wrong. Or why it wasn't asked: skipped: they want to leave it for another "
                    "day. unstudied: they say they haven't studied it, so it waits until they "
                    "have. dropped: there is nothing in it to ask about, such as a diagnostic or "
                    "a setup step, or they don't want to be asked about it again.",
                },
                "skill": {
                    "type": "string",
                    "description": "Only when the topic is a plan item or a paper: the skill your "
                    "question checked, in a few words, such as KV cache. It comes back as that.",
                },
                "question": {
                    "type": "string",
                    "description": "The question you asked, in one line, so the next review asks "
                    "a different one.",
                },
                "note": {
                    "type": "string",
                    "description": "One short, plain sentence to the learner, about 20 words: "
                    "what they knew or what was missing. They see it again when the topic is "
                    "next up.",
                },
            },
            "required": ["topic", "verdict"],
        },
    )
    async def finish_topic(args: dict[str, Any]) -> dict[str, Any]:
        current = host()
        topic, following = await asyncio.to_thread(
            current.finish_topic,
            int(args["topic"]),
            str(args["verdict"]).strip().lower(),
            skill=_text(args.get("skill", "")),
            question=_text(args.get("question", "")),
            note=_text(args.get("note", "")),
        )
        current.show({"kind": "reviewed", **topic})
        said = f"Noted. {review.progress(current.chat)}"
        return _reply(f"{said}\n\n{following}" if following else said)

    specs = (
        finish_topic,
        note_skill,
        create_mock,
        add_paper,
        show_figure,
        show_page,
        set_day_plan,
        tick_task,
        save_coding_profiles,
        split_item,
        finish_piece,
    )
    interview = (plan_interview, note_topic, finish_mock)
    return [_safe(spec) for spec in (*specs, *interview)]


_FULL_PAGE = {"top": 0.0, "bottom": 1.0, "left": 0.0, "right": 1.0}


def _safe(spec: SdkMcpTool[Any]) -> SdkMcpTool[Any]:
    """Turn the app's own errors into a message Buddy can act on."""
    handler: Callable[[Any], Awaitable[dict[str, Any]]] = spec.handler

    async def run(args: Any) -> dict[str, Any]:
        try:
            return await handler(args)
        except (
            StudyFileError,
            ConfigError,
            review.ReviewError,
            papers.PaperError,
            days.PlanError,
            pieces.PieceError,
            handles.HandleError,
            skills.SkillError,
        ) as exc:
            return _reply(str(exc), error=True)

    spec.handler = run
    return spec


_PLAN_ITEM = {
    "type": "object",
    "properties": {
        "kind": {
            "type": "string",
            "enum": list(days.KINDS),
            "description": "lane: an item from one of the lanes in the study snapshot, to finish "
            "today or, with piece, to do one piece of. reviews: today's review. task: anything "
            "else, such as a video or a paper section.",
        },
        "lane": {"type": "string", "description": "For lane: the lane, such as DSA."},
        "item": {
            "type": "string",
            "description": "For lane: the item's code, such as C1-D7, or its title.",
        },
        "piece": {
            "type": "boolean",
            "description": "For lane: true when there is time today for one piece of the item, of "
            "10 to 15 minutes, rather than all of it. It ticks itself once a piece is finished "
            "today; without it, once the whole item is done.",
        },
        "text": {
            "type": "string",
            "description": "What to do, in a few words. Required for a task.",
        },
        "minutes": {"type": "integer", "minimum": 5, "maximum": days.MAX_MINUTES},
    },
    "required": ["kind", "minutes"],
}


def _plan_part(plan: dict[str, Any]) -> dict[str, Any]:
    fields = ("date", "start", "note", "done", "total", "minutes")
    items = [
        {key: item.get(key) for key in ("text", "minutes", "carried", "done")}
        for item in plan["items"]
    ]
    return {key: plan.get(key) for key in fields} | {"items": items}


def _text(value: Any) -> str:
    """A text argument, trimmed. Claude sometimes sends a text field JSON-encoded a second time
    (in quotes, with every backslash doubled), which would show the learner broken math."""
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            return _single(text)
        if isinstance(decoded, str):
            return decoded.strip()
    return _single(text)


_MATH = re.compile(r"\$\$.+?\$\$|\$[^$\n]+\$", re.DOTALL)
_DOUBLED = re.compile(r"\\\\(?=[A-Za-z])")


def _single(text: str) -> str:
    r"""Math with its backslashes doubled, as Claude sometimes writes it in one field of many
    ($q \\cdot k$ for $q \cdot k$), set right. Math reads \\ as a new line, so the learner would
    see "cdot" where a dot belongs; a new line right before a letter is never meant."""
    return _MATH.sub(lambda math: _DOUBLED.sub(r"\\", math.group()), text)


def _reply(text: str, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "is_error": error}


def _mock_fields(meta: dict[str, Any]) -> dict[str, Any]:
    return {key: meta.get(key) for key in ("type", "focus", "minutes", "state")}


def _paper_part(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "paper",
        "slug": meta["slug"],
        "title": meta["title"],
        "authors": meta["authors"][:6],
        "published": meta["published"],
        "pages": meta["pages"],
    }


def _paper_brief(config: Config, meta: dict[str, Any]) -> str:
    text_file = config.papers.folder / meta["slug"] / "paper.md"
    figures = ", ".join(f"{f['label']} (p. {f['page']})" for f in meta.get("figures", []))
    return (
        f"Saved {meta['title']} as {meta['slug']}, {meta['pages']} pages.\n"
        f"Its text, with page markers: {text_file}\n"
        f"The PDF, for looking at pages: {text_file.with_name('paper.pdf')}\n"
        f"Figures and tables: {figures or 'none found'}."
    )
