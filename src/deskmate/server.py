"""The local web server. It only listens on this computer."""

from __future__ import annotations

import asyncio
import json
import re
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import (
    accounts,
    apps,
    days,
    grading,
    handles,
    lookback,
    papers,
    profiles,
    reviews,
    skills,
    speech,
    voice,
    wrapup,
)
from .cards import parse_deck
from .chats import Chat, ChatStore, item_chat
from .config import Config, ConfigError, LaneConfig, load_config
from .files import StudyFileError, read_text, write_text
from .live import Streams
from .paper_routes import paper_problem, paper_router
from .plan import Group, Item, label, set_done
from .progress import progress
from .review_views import card_views, review_session, review_summary
from .tutor import Tutor, TutorError
from .tutor_routes import tutor_router
from .views import lane_view, linked_platforms, module, plan_groups, solved_problems

STATIC = Path(__file__).parent / "static"
CLIENT_HEADER = "x-deskmate"
_EVENT_SECONDS = 1.5
# Today asks the coding sites again when the learner comes back to it, at most this often.
_SOLVED_CHECK_AGE = timedelta(seconds=30)
_MAX_PIECE = 1024 * 1024  # of a spoken answer: half a minute of audio


class Rating(BaseModel):
    seen: str
    grade: Literal["missed", "partly", "right"]
    answer: Annotated[str, StringConstraints(max_length=20_000)] = ""


_Field = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]


class Side(BaseModel):
    question: _Field
    answer: _Field


class CardEdit(BaseModel):
    version: str
    topic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    question: _Field
    answer: _Field
    split: Side | None = None  # a second question and answer, to make a new card


class CardVersion(BaseModel):
    version: str


class Check(BaseModel):
    answer: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)
    ]


class TutorChoice(BaseModel):
    app: apps.App


class Words(BaseModel):
    text: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]


class Completion(BaseModel):
    done: bool


_Handle = Annotated[str, StringConstraints(max_length=300)]


_Name = Annotated[str, StringConstraints(max_length=200)]


class Practice(BaseModel):
    """Skills from the skill map by ID, and plan items by their key on it."""

    skills: Annotated[list[_Name], Field(max_length=20)] = []
    units: Annotated[list[_Name], Field(max_length=20)] = []


class Handles(BaseModel):
    """Coding profile usernames or links. A site left out keeps its username; "" removes it."""

    leetcode: _Handle | None = None
    codeforces: _Handle | None = None
    atcoder: _Handle | None = None


def create_app(folder: Path, today: Callable[[], date] = date.today) -> FastAPI:
    def config() -> Config:
        # Read on every request, so edits to the settings show up on refresh.
        return load_config(folder)

    tutor = Tutor(config, today)
    build = _build()
    streams = Streams()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await tutor.close()

    app = FastAPI(
        title="Deskmate", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.state.streams = streams  # the command line ends them when it is asked to stop
    plan_lock = threading.Lock()

    # Rejecting other host names stops a website from reaching this server through DNS tricks.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def only_our_page_can_write(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Another site cannot add a custom header without permission this server never gives.
        if request.method not in {"GET", "HEAD"} and CLIENT_HEADER not in request.headers:
            return JSONResponse({"detail": "Open the app to make changes."}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(StudyFileError)
    @app.exception_handler(ConfigError)
    async def file_problem(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=500)

    app.add_exception_handler(papers.PaperError, paper_problem)

    @app.exception_handler(reviews.ReviewConflict)
    async def conflict(_: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/api/version")
    def get_version() -> dict[str, str]:
        # The page compares these, so it can tell the learner to restart after an update.
        return {"running": build, "installed": _build()}

    @app.get("/api/events")
    async def events(request: Request) -> StreamingResponse:
        """Tell open pages when the learner's files change or a new day starts, so they refresh
        on their own."""

        async def stream() -> AsyncIterator[str]:
            seen = None
            while not await request.is_disconnected():
                current = await asyncio.to_thread(_signature, config(), today())
                if current != seen:
                    if seen is not None:
                        yield "data: changed\n\n"
                    seen = current
                else:
                    yield ": still here\n\n"  # lets a closed page end this loop
                await asyncio.sleep(_EVENT_SECONDS)

        return streams.respond(stream())

    @app.get("/api/today")
    def get_today() -> dict[str, Any]:
        current, day = config(), today()
        phase = current.phase(day)
        chats = ChatStore(current.chats).list()
        solved = solved_problems(current)
        return {
            "date": day.isoformat(),
            "folder": current.folder.name,
            "phase": phase and {"name": phase.name, "daysLeft": (phase.end - day).days},
            "reviews": review_summary(current, day),
            "lanes": [_lane(lane, solved, chats) for lane in current.lanes],
            "checkIn": _check_in(days.check_in(current, day), chats),
            "mocks": [
                {"id": chat.id, "title": chat.title, **_mock(chat.meta)}
                for chat in chats
                if chat.kind == "mock" and chat.meta.get("state") in {"ready", "running"}
            ],
            "newCards": _new_cards(chats, day),
            "unwrapped": wrapup.unwrapped(chats, datetime.now().astimezone()),
            "lookBack": lookback.due(current, day, chats),
        }

    @app.get("/api/review")
    def get_review() -> dict[str, Any]:
        return review_session(config(), today())

    @app.post("/api/review/undo")
    def undo_rating() -> dict[str, str]:
        return {"card": reviews.undo(config())}

    @app.post("/api/review/{card_id}")
    def rate_card(card_id: str, rating: Rating) -> dict[str, bool]:
        when = skills.moment(today())
        reviews.rate(config(), card_id, rating.seen, rating.grade, when, rating.answer.strip())
        return {"ok": True}

    @app.put("/api/cards/{card_id}")
    def edit_card(card_id: str, edit: CardEdit) -> dict[str, Any]:
        split = (edit.split.question, edit.split.answer) if edit.split else None
        current = config()
        ids = reviews.edit(
            current, card_id, edit.version, edit.topic, edit.question, edit.answer, split
        )
        return {"cards": card_views(current, ids, today())}

    @app.post("/api/cards/{card_id}/retire")
    def retire_card(card_id: str, body: CardVersion) -> dict[str, bool]:
        reviews.retire(config(), card_id, body.version)
        return {"ok": True}

    @app.post("/api/cards/{card_id}/delete")
    def delete_card(card_id: str, body: CardVersion) -> dict[str, bool]:
        reviews.delete(config(), card_id, body.version)
        return {"ok": True}

    @app.post("/api/review/{card_id}/check")
    async def check_answer(card_id: str, check: Check) -> dict[str, str]:
        current = config()
        card = parse_deck(read_text(current.deck.path)).find(card_id)
        if card is None:
            raise HTTPException(404, f"{card_id} is no longer in the deck.")
        try:
            return await grading.check(current, card.question, card.answer, check.answer)
        except grading.GradingError as exc:
            raise HTTPException(502, str(exc)) from None

    @app.post("/api/lanes/{lane_id}/items/{key}")
    def complete_item(lane_id: str, key: str, completion: Completion) -> dict[str, Any]:
        lane = _require_lane(config(), lane_id)
        if lane.read_only:
            raise HTTPException(403, f"{lane.name} is read-only in your settings.")
        with plan_lock:
            text = read_text(lane.file)
            item = _find_item(plan_groups(lane, text), key)
            if item is None:
                raise HTTPException(409, "That item changed in your plan. Refresh to see it.")
            write_text(lane.file, set_done(text, item, completion.done))
        current = config()
        return _lane(lane, solved_problems(current), ChatStore(current.chats).list())

    @app.post("/api/lanes/{lane_id}/items/{key}/study")
    async def study_item(lane_id: str, key: str) -> dict[str, str]:
        """The chat for a lane's item: the one it was studied in before, or a new one."""
        lane = _require_lane(config(), lane_id)
        item = _find_item(plan_groups(lane, read_text(lane.file)), key)
        if item is None:
            raise HTTPException(409, "That item changed in your plan. Refresh to see it.")
        try:
            return {"chat": tutor.study(lane.id, item.key, item.code, label(item))}
        except TutorError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/api/lanes/{lane_id}/library/{ref}")
    def open_module(lane_id: str, ref: str) -> FileResponse:
        path = module(_require_lane(config(), lane_id), ref)
        if path is None:
            raise HTTPException(404, f"No library file for module {ref}.")
        return FileResponse(path, content_disposition_type="inline", filename=path.name)

    @app.get("/api/progress")
    def get_progress() -> dict[str, Any]:
        return progress(config(), today())

    @app.get("/api/skills")
    def get_skills() -> dict[str, Any]:
        return skills.skill_map(config(), skills.moment(today()))

    @app.post("/api/skills/practise")
    async def practise(choice: Practice) -> dict[str, str]:
        """A chat with Buddy that checks these skills and plan items with fresh questions."""
        picked = skills.practice(config(), skills.moment(today()), choice.skills, choice.units)
        if not picked.names:
            raise HTTPException(409, "Those skills aren't on your map any more. Refresh to see it.")
        try:
            return {"chat": tutor.practise(picked)}
        except TutorError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/api/progress/coding")
    async def get_coding(refresh: bool = False) -> dict[str, Any]:
        current = config()
        if not current.profiles:
            return {"profiles": []}
        stats = await asyncio.to_thread(
            profiles.coding_stats,
            current.profiles,
            current.profile_cache,
            refresh=refresh,
            max_age=timedelta(hours=3),
        )
        return {"profiles": stats}

    @app.put("/api/progress/coding")
    async def save_coding(update: Handles) -> Any:
        """Save the coding profiles, each new one looked up on its site first."""
        current = config()
        try:
            saved = await asyncio.to_thread(
                handles.update, current, update.model_dump(exclude_none=True)
            )
        except handles.HandleError as exc:
            return JSONResponse({"detail": str(exc), "fields": exc.fields}, status_code=422)
        stats = await asyncio.to_thread(
            profiles.coding_stats, saved, current.profile_cache, max_age=timedelta(hours=3)
        )
        return {"profiles": stats}

    def _check_in(check: dict[str, Any], chats: list[Chat]) -> dict[str, Any]:
        return check | {"plan": check["plan"] and _plan(check["plan"], chats)}

    @app.post("/api/today/plan/{index}")
    def tick_task(index: int, completion: Completion) -> dict[str, Any]:
        """Tick one of today's free tasks; lane and review items tick themselves."""
        current = config()
        try:
            plan = days.set_task_done(current, today(), index, completion.done)
        except days.PlanError as exc:
            raise HTTPException(409, str(exc)) from None
        return _plan(plan, ChatStore(current.chats).list())

    @app.post("/api/today/plan/{index}/start")
    async def start_item(index: int) -> dict[str, str]:
        """The chat for one of today's items: the one it was started in, or a new one. A lane
        item shares its chat with the item's Study this on Today."""
        current, day = config(), today()
        try:
            item = days.start_item(current, day, index)
        except days.PlanError as exc:
            raise HTTPException(409, str(exc)) from None
        chat = _item_chat(item, ChatStore(current.chats).list())
        if chat:
            return {"chat": chat}
        try:
            if item["kind"] == "lane":
                label = item.get("label") or item["text"]
                chat = tutor.study(item["lane"], item["key"], item.get("code", ""), label)
            else:
                opener = f"Let's work on this from today's plan: {item['text']}."
                chat = tutor.start(opener, prompted=True, title=item["text"]).id
        except TutorError as exc:
            raise HTTPException(409, str(exc)) from None
        days.remember_chat(current, day, index, item, chat)
        return {"chat": chat}

    @app.post("/api/today/check")
    async def check_solved() -> dict[str, list[str]]:
        """Fetch again, if the last fetch is over half a minute old, the profiles of the coding
        sites that Today's open items link problems on, so problems solved since show up."""
        current = config()
        linked = set().union(*(linked_platforms(lane) for lane in current.lanes))
        handles = {site: handle for site, handle in current.profiles.items() if site in linked}
        if handles:
            await asyncio.to_thread(
                profiles.coding_stats,
                handles,
                current.profile_cache,
                max_age=_SOLVED_CHECK_AGE,
            )
        return {"checked": sorted(handles)}

    @app.get("/api/accounts")
    def get_accounts() -> dict[str, Any]:
        """The tutor apps, whether each is signed in, and which one the tutor runs on."""
        return {"accounts": accounts.check_accounts(), "tutor": apps.chosen(config())}

    @app.post("/api/tutor-app")
    def choose_tutor_app(choice: TutorChoice) -> dict[str, str]:
        """Run the tutor on this app from the next message on, in every chat."""
        apps.choose(config(), choice.app)
        return {"tutor": choice.app}

    @app.get("/api/voice")
    async def voice_status() -> dict[str, Any]:
        status = voice.status()
        if status["downloaded"]:
            # Load the model while the learner reads the question. A thread of its own, so
            # stopping the app never waits for a load to finish.
            threading.Thread(target=_warm_up, name="voice-warm-up", daemon=True).start()
        return status

    @app.post("/api/voice/live")
    def start_answer(hint: str = "") -> dict[str, str]:
        """Begin a spoken answer, written down while it is spoken. ``hint`` is the question."""
        return {"id": voice.start(hint)}

    @app.post("/api/voice/live/{key}")
    async def add_audio(key: str, request: Request) -> dict[str, Any]:
        """The next piece of the answer, as 16 kHz mono 16-bit samples, and what it says so far."""
        audio = await request.body()
        if len(audio) > _MAX_PIECE:
            raise HTTPException(413, "Send the recording in smaller pieces.")
        try:
            return await asyncio.to_thread(voice.answer(key).add, audio)
        except voice.VoiceError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.post("/api/voice/live/{key}/finish")
    async def finish_answer(key: str) -> dict[str, Any]:
        """The whole answer written down, with how it was delivered."""
        try:
            return await asyncio.to_thread(voice.finish, key)
        except voice.VoiceError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.delete("/api/voice/live/{key}")
    def drop_answer(key: str) -> dict[str, bool]:
        voice.drop(key)
        return {"ok": True}

    @app.get("/api/speech")
    def speech_status() -> dict[str, Any]:
        """Whether the interviewer's voice is ready, downloading, missing or can't run here."""
        status = speech.status()
        if status["state"] == "ready":
            threading.Thread(target=_warm_speech, name="speech-warm-up", daemon=True).start()
        return status

    @app.post("/api/speech/download")
    def download_speech() -> dict[str, Any]:
        return speech.download()

    @app.post("/api/speech")
    async def speak(words: Words) -> Response:
        """The interviewer's words, spoken."""
        try:
            audio = await asyncio.to_thread(speech.say, words.text)
        except speech.SpeechError as exc:
            raise HTTPException(409, str(exc)) from None
        return Response(audio, media_type="audio/wav")

    app.include_router(tutor_router(tutor, streams))
    app.include_router(paper_router(config, tutor))

    @app.get("/api/{path:path}")
    def unknown_api(path: str) -> None:
        raise HTTPException(404, "Not found.")

    if (STATIC / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

        @app.get("/{path:path}")
        def page(path: str) -> FileResponse:
            icon = STATIC / "icon.svg"
            return FileResponse(icon if path == icon.name else STATIC / "index.html")

    return app


def _build() -> str:
    """The page build on disk, named by its main script."""
    try:
        match = re.search(r"/assets/(index-[\w-]+\.js)", (STATIC / "index.html").read_text())
    except OSError:
        return ""
    return match[1] if match else ""


def _warm_up() -> None:
    with suppress(voice.VoiceError):  # reported when the learner records an answer
        voice.warm_up()


def _warm_speech() -> None:
    with suppress(speech.SpeechError):  # reported when a question is read aloud
        speech.warm_up()


def _signature(config: Config, day: date) -> str:
    """Changes whenever a file the pages show changes, and at midnight."""
    paths = [config.path, config.deck.path, config.review_log, config.skill_log]
    paths += config.activity.logs
    paths += [lane.file for lane in config.lanes]
    folders = [config.chats, config.papers.folder, config.days]
    if config.activity.journal:
        folders.append(config.activity.journal)
    marks = [day.isoformat(), *(_stamp(path) for path in paths)]
    for folder in folders:
        try:
            marks += [_stamp(path) for path in sorted(folder.iterdir())]
        except OSError:
            marks.append(f"{folder}:none")
    return json.dumps(marks)


def _stamp(path: Path) -> str:
    try:
        info = path.stat()
    except OSError:
        return f"{path}:none"
    return f"{path}:{info.st_mtime_ns}:{info.st_size}"


def _mock(meta: dict[str, Any]) -> dict[str, Any]:
    return {key: meta.get(key) for key in ("type", "focus", "minutes", "state")}


def _new_cards(chats: list[Chat], day: date) -> int:
    """Cards Buddy or the interviewer added today that the learner kept, and that come up
    tomorrow rather than waiting for their plan item."""
    return sum(
        not card["removed"] and not card.get("after")
        for chat in chats
        for message in chat.messages
        for part in message.get("parts", [])
        if part["kind"] == "cards" and part.get("at", "")[:10] == day.isoformat()
        for card in part["cards"]
    )


def _lane(lane: LaneConfig, solved: frozenset[str], chats: list[Chat]) -> dict[str, Any]:
    """The lane's view, with the chat its next item was studied in, if any."""
    view = lane_view(lane, solved)
    upcoming = view["next"]
    if upcoming:
        upcoming["chat"] = item_chat(chats, lane.id, upcoming["key"], upcoming["code"])
    return view


def _plan(plan: dict[str, Any], chats: list[Chat]) -> dict[str, Any]:
    """The plan, with the chat each item was started in, while that chat is still there."""
    return plan | {"items": [item | {"chat": _item_chat(item, chats)} for item in plan["items"]]}


def _item_chat(item: dict[str, Any], chats: list[Chat]) -> str:
    """The chat a plan item was started in, or for a lane item, the one its item was studied in
    from the lane. "" when there is none, or it was deleted."""
    started = item.get("chat") or ""
    if any(chat.id == started for chat in chats):
        return started
    if item.get("kind") != "lane":
        return ""
    return item_chat(chats, str(item.get("lane")), str(item.get("key")), item.get("code") or "")


def _find_item(groups: list[Group], key: str) -> Item | None:
    return next((item for group in groups for item in group.items if item.key == key), None)


def _require_lane(config: Config, lane_id: str) -> LaneConfig:
    lane = config.lane(lane_id)
    if lane is None:
        raise HTTPException(404, "No such lane.")
    return lane
