"""The web API for chats and mock interviews."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any, Literal, TypeVar

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints

from . import reviews
from .chats import Chat
from .live import Streams
from .tutor import END_MOCK, ChatNotFound, Tutor, TutorError
from .tutor_tools import MOCK_MINUTES

T = TypeVar("T")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50_000)]


class Voice(BaseModel):
    seconds: float = Field(ge=0, le=3600)
    wpm: int = Field(ge=0, le=1000)
    fillers: int = Field(ge=0, le=10_000)


CardId = Annotated[str, StringConstraints(min_length=1, max_length=40)]


class NewChat(BaseModel):
    text: Text
    continues: str = ""  # an imported chat to carry on from
    cards: list[CardId] = Field(default=[], max_length=50)  # just missed in Review, to go over
    check_in: bool = False  # planning the day, from Today
    title: str = ""  # a name for the chat, when the app wrote its first message
    prompted: bool = False  # the app wrote the text, from a button, so it isn't study on its own
    look_back: bool = False  # looking back at the cycle that is ending, from Today


class NewMessage(BaseModel):
    text: Text
    voice: Voice | None = None
    prompted: bool = False
    listening: bool = False  # in an interview: the reply is read aloud


class Answer(BaseModel):
    allow: bool


class NewMock(BaseModel):
    type: Literal["concept", "coding", "design", "research"]
    focus: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    minutes: int


class StartMock(BaseModel):
    style: Literal["real", "coach"] = "real"
    listening: bool = False


class EndMock(BaseModel):
    listening: bool = False


def tutor_router(tutor: Tutor, streams: Streams) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/chats")
    async def list_chats() -> list[dict[str, Any]]:
        chats = await asyncio.to_thread(tutor.chats)
        return [_summary(chat) for chat in chats]

    @router.post("/chats")
    async def start_chat(message: NewChat) -> dict[str, Any]:
        meta = {}
        if message.continues:
            _find(tutor, message.continues)
            meta["continues"] = message.continues
        if message.cards:
            meta["cards"] = list(dict.fromkeys(message.cards))
        if message.check_in:
            meta["checkIn"] = True
        if message.look_back:
            meta["lookBack"] = _act(tutor.look_back_cycle)
        return _view(
            tutor,
            _act(
                lambda: tutor.start(
                    message.text, meta=meta, prompted=message.prompted, title=message.title
                )
            ),
        )

    @router.get("/chats/{chat_id}")
    async def get_chat(chat_id: str) -> dict[str, Any]:
        return _view(tutor, _find(tutor, chat_id))

    @router.post("/chats/{chat_id}/messages")
    async def send_message(chat_id: str, message: NewMessage) -> dict[str, Any]:
        voice = message.voice.model_dump() if message.voice else None
        return _view(
            tutor,
            _act(
                lambda: tutor.send(
                    chat_id, message.text, voice, message.prompted, message.listening
                )
            ),
        )

    @router.post("/chats/{chat_id}/wrap-up")
    async def wrap_up(chat_id: str) -> dict[str, Any]:
        return _view(tutor, _act(lambda: tutor.wrap_up(chat_id)))

    @router.post("/chats/{chat_id}/wrap-up/skip")
    async def skip_wrap_up(chat_id: str) -> dict[str, bool]:
        _act(lambda: tutor.skip_wrap(chat_id))
        return {"ok": True}

    @router.get("/chats/{chat_id}/live")
    async def follow_chat(chat_id: str) -> StreamingResponse:
        _find(tutor, chat_id)

        async def events() -> AsyncIterator[str]:
            async for chat in tutor.follow(chat_id):
                yield f"data: {json.dumps(_view(tutor, chat), ensure_ascii=False)}\n\n"

        return streams.respond(events())

    @router.post("/chats/{chat_id}/changes/{change_id}")
    async def answer_change(chat_id: str, change_id: str, answer: Answer) -> dict[str, bool]:
        _act(lambda: tutor.answer(chat_id, change_id, answer.allow))
        return {"ok": True}

    @router.post("/chats/{chat_id}/cards/{card_id}/remove")
    async def remove_card(chat_id: str, card_id: str) -> dict[str, Any]:
        try:
            return _view(tutor, _act(lambda: tutor.remove_card(chat_id, card_id)))
        except reviews.ReviewConflict as exc:
            raise HTTPException(409, str(exc)) from None

    @router.post("/chats/{chat_id}/stop")
    async def stop_reply(chat_id: str) -> dict[str, bool]:
        await tutor.stop(chat_id)
        return {"ok": True}

    @router.delete("/chats/{chat_id}")
    async def delete_chat(chat_id: str) -> dict[str, bool]:
        await tutor.delete(chat_id)
        return {"ok": True}

    @router.post("/mocks")
    async def create_mock(mock: NewMock) -> dict[str, Any]:
        if mock.minutes not in MOCK_MINUTES:
            raise HTTPException(422, "Choose 15, 30, 45 or 60 minutes.")
        return _view(tutor, _act(lambda: tutor.create_mock(mock.type, mock.focus, mock.minutes)))

    @router.post("/mocks/{chat_id}/start")
    async def start_mock(chat_id: str, start: StartMock | None = None) -> dict[str, Any]:
        start = start or StartMock()
        return _view(tutor, _act(lambda: tutor.start_mock(chat_id, start.style, start.listening)))

    @router.post("/mocks/{chat_id}/review")
    async def review_mock(chat_id: str) -> dict[str, str]:
        return {"chat": _act(lambda: tutor.review_mock(chat_id))}

    @router.post("/mocks/{chat_id}/end")
    async def end_mock(chat_id: str, end: EndMock | None = None) -> dict[str, Any]:
        chat = _find(tutor, chat_id)
        if chat.kind != "mock" or chat.meta.get("state") != "running":
            raise HTTPException(409, "This interview isn't running.")
        listening = bool(end and end.listening)
        return _view(
            tutor, _act(lambda: tutor.send(chat_id, END_MOCK, prompted=True, listening=listening))
        )

    return router


def _find(tutor: Tutor, chat_id: str) -> Chat:
    try:
        return tutor.chat(chat_id)
    except ChatNotFound:
        raise HTTPException(404, "That chat no longer exists.") from None


def _act(action: Callable[[], T]) -> T:
    try:
        return action()
    except ChatNotFound:
        raise HTTPException(404, "That chat no longer exists.") from None
    except TutorError as exc:
        raise HTTPException(409, str(exc)) from None


def _summary(chat: Chat) -> dict[str, Any]:
    return {
        "id": chat.id,
        "title": chat.title,
        "updated": chat.updated,
        "kind": chat.kind,
        "meta": _public(chat.meta),
    }


def _view(tutor: Tutor, chat: Chat) -> dict[str, Any]:
    """The chat as the page shows it, with what it links to as it is now."""
    view = _summary(chat) | {"readOnly": chat.read_only, "messages": _linked(tutor, chat)}
    if chat.kind == "mock":
        source = tutor.find(str(chat.meta.get("from") or ""))
        briefed = bool(chat.meta.get("brief"))  # the brief itself stays with the interviewer
        view["source"] = (
            {"id": source.id, "title": source.title, "briefed": briefed} if source else None
        )
        view |= _interview(chat.meta)
    return view


def _interview(meta: dict[str, Any]) -> dict[str, Any]:
    """How far an interview is through its plan and, once it's over, how each topic went. The
    topics themselves stay hidden until then, as a real interviewer's would."""
    plan, notes = meta.get("plan") or [], meta.get("notes") or []
    view: dict[str, Any] = {}
    if plan:
        # A topic can be noted under a name the plan doesn't have, so count both.
        view["progress"] = {"topics": max(len(plan), len(notes)), "done": len(notes)}
    if meta.get("state") == "done":
        view["results"] = notes
    return view


def _linked(tutor: Tutor, chat: Chat) -> list[dict[str, Any]]:
    """The messages, with each mock interview card showing where that interview is now:
    a card made when it was set up would otherwise say "ready" for ever."""
    messages = []
    for message in chat.messages:
        parts = message.get("parts")
        if parts and any(part["kind"] == "mock" for part in parts):
            message = message | {"parts": [_mock_now(tutor, part) for part in parts]}
        messages.append(message)
    return messages


def _mock_now(tutor: Tutor, part: dict[str, Any]) -> dict[str, Any]:
    if part["kind"] != "mock":
        return part
    mock = tutor.find(part["id"])
    if mock is None:
        return part | {"state": "deleted"}
    return part | {"state": mock.meta.get("state", "ready"), "score": mock.meta.get("score")}


def _public(meta: dict[str, Any]) -> dict[str, Any]:
    return {key: meta[key] for key in _PUBLIC if key in meta}


# What the page may see of a chat's meta: a mock's brief and scorecard stay out of it.
_PUBLIC = (
    *("type", "focus", "minutes", "style", "state", "started", "finished", "score"),  # a mock's
    *("paper", "title"),  # a paper chat's
    "checkIn",  # planning the day
    "lookBack",  # looking back at a cycle
)
