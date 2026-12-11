"""The web API for the paper library: adding, searching, reading and showing figures."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, StringConstraints

from . import papers
from .chats import Chat
from .config import Config
from .files import StudyFileError, write_text
from .tutor import Tutor, TutorError

_MAX_UPLOAD = 60 * 1024 * 1024
_LISTS_SECONDS = 60 * 60  # arXiv and Hugging Face lists change about once a day
_SEARCH_SECONDS = 15 * 60
_IMAGE_HEADERS = {"Cache-Control": "private, max-age=86400"}


class NewPaper(BaseModel):
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


def paper_router(config: Callable[[], Config], tutor: Tutor) -> APIRouter:
    router = APIRouter(prefix="/api/papers")
    # Lists are kept on disk too, so the page has them at once after a restart.
    lists = _Recent(_LISTS_SECONDS, folder=lambda: config().cache)
    searches = _Recent(_SEARCH_SECONDS)

    def library() -> Any:
        return config().papers.folder

    @router.get("")
    async def list_saved() -> list[dict[str, Any]]:
        saved = await asyncio.to_thread(papers.list_papers, library())
        chats = await asyncio.to_thread(tutor.chats)
        latest = {}
        for chat in reversed(chats):  # oldest first, so the newest chat wins
            for slug in _papers_in(chat):
                latest[slug] = chat.id
        return [_card(meta) | {"chat": latest.get(meta["slug"])} for meta in saved]

    @router.post("")
    async def add(paper: NewPaper) -> dict[str, Any]:
        return _card(await _paper(papers.add_paper, library(), paper.source))

    @router.post("/upload")
    async def upload(request: Request, filename: str = "", source: str = "") -> dict[str, Any]:
        """A PDF from the learner's computer; source is the link it was saved from, if any."""
        data = await request.body()
        if len(data) > _MAX_UPLOAD:
            raise HTTPException(413, "That PDF is over 60 MB.")
        return _card(
            await _paper(
                papers.add_paper, library(), source.strip() or None, upload=data, filename=filename
            )
        )

    @router.get("/search")
    async def search(q: str, recent: bool = False) -> list[dict[str, Any]]:
        if not q.strip():
            return []
        words = " ".join(q.split())
        return await searches.get(
            (words.lower(), recent), lambda: _paper(papers.search, words, 12, recent=recent)
        )

    @router.get("/suggested")
    async def suggested() -> list[dict[str, Any]]:
        interests = list(config().papers.interests)
        if not interests:
            return []
        return await lists.get(
            ("suggested", *interests), lambda: _paper(papers.search, interests, 12, recent=True)
        )

    @router.get("/trending")
    async def trending() -> list[dict[str, Any]]:
        return await lists.get(("trending",), lambda: _paper(papers.trending, 20))

    @router.post("/{slug}/read")
    async def read(slug: str) -> dict[str, Any]:
        meta = _require(library(), slug)
        try:
            chat = tutor.start(
                "Walk me through this paper.",
                kind="paper",
                meta={"paper": slug, "title": meta["title"]},
                prompted=True,
            )
        except TutorError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"id": chat.id}

    @router.get("/{slug}/pdf")
    async def pdf(slug: str) -> FileResponse:
        _require(library(), slug)
        path = library() / slug / "paper.pdf"
        return FileResponse(path, content_disposition_type="inline", filename=f"{slug}.pdf")

    @router.get("/{slug}/crop")
    async def crop(
        slug: str, page: int, top: float = 0, bottom: float = 1, left: float = 0, right: float = 1
    ) -> Response:
        meta = _require(library(), slug)
        if not 1 <= page <= meta["pages"]:
            raise HTTPException(404, f"The paper has pages 1 to {meta['pages']}.")
        image = await _paper(papers.crop, library(), slug, page, top, bottom, left, right)
        return Response(image, media_type="image/png", headers=_IMAGE_HEADERS)

    return router


class _Recent:
    """Answers from arXiv and Hugging Face, kept for a while.

    They change slowly, arXiv's API is often slow, and it turns away clients that ask too often
    (error 429). When a site fails, the last good answer is better than none, however old.
    With a folder, answers are also kept on disk, one file per kind of answer (key[0]).
    """

    def __init__(
        self, seconds: float, size: int = 64, folder: Callable[[], Path] | None = None
    ) -> None:
        self.seconds = seconds
        self.size = size
        self.folder = folder
        self.saved: dict[tuple[Any, ...], tuple[float, Any]] = {}

    async def get(self, key: tuple[Any, ...], fetch: Callable[[], Awaitable[Any]]) -> Any:
        kept = self.saved.get(key) or self._load(key)
        if kept and time.time() - kept[0] < self.seconds:
            return kept[1]
        try:
            answer = await fetch()
        except papers.PaperError:
            if kept:
                return kept[1]
            raise
        self._keep(key, (time.time(), answer))
        return answer

    def _keep(self, key: tuple[Any, ...], entry: tuple[float, Any]) -> None:
        self.saved.pop(key, None)
        self.saved[key] = entry
        while len(self.saved) > self.size:
            del self.saved[next(iter(self.saved))]  # the oldest
        path = self._path(key)
        if path is not None:
            with contextlib.suppress(OSError, StudyFileError):  # the copy on disk only saves time
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                write_text(path, json.dumps({"key": list(key), "at": entry[0], "answer": entry[1]}))

    def _load(self, key: tuple[Any, ...]) -> tuple[float, Any] | None:
        path = self._path(key)
        if path is None:
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["key"] != list(key):
                return None  # asked about something else, such as interests since changed
            entry = (float(data["at"]), data["answer"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        self.saved[key] = entry
        return entry

    def _path(self, key: tuple[Any, ...]) -> Path | None:
        return self.folder() / f"papers-{key[0]}.json" if self.folder else None


async def _paper(action: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run a papers call off the event loop. Its errors become 422s (see paper_problem)."""
    return await asyncio.to_thread(action, *args, **kwargs)


def paper_problem(_: Request, exc: Exception) -> JSONResponse:
    """A paper error for the page, with the address to save the PDF from when there is one."""
    body: dict[str, str] = {"detail": str(exc)}
    if isinstance(exc, papers.PaperError) and exc.save_from:
        body["saveFrom"] = exc.save_from
    return JSONResponse(body, status_code=422)


def _require(folder: Any, slug: str) -> dict[str, Any]:
    meta = papers.get_paper(folder, slug)
    if meta is None:
        raise HTTPException(404, "That paper isn't in your library.")
    return meta


def _papers_in(chat: Chat) -> set[str]:
    """The papers a chat is about: its own, for a paper session, and any saved in it."""
    slugs = {str(chat.meta["paper"])} if chat.kind == "paper" and chat.meta.get("paper") else set()
    for message in chat.messages:
        for part in message.get("parts") or []:
            if part.get("kind") == "paper" and part.get("slug"):
                slugs.add(part["slug"])
    return slugs


def _card(meta: dict[str, Any]) -> dict[str, Any]:
    keys = ("slug", "kind", "title", "authors", "published", "venue", "abstract", "pageUrl")
    return {key: meta.get(key) for key in keys} | {
        "added": meta.get("added"),
        "pages": meta.get("pages"),
        "figures": len(meta.get("figures", [])),
    }
