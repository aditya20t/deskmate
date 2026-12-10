"""Papers: save research papers in the study folder and show their pages and figures.

A paper comes from an arXiv or OpenReview link, any PDF link, or an upload. Each one lives in
``<library>/<slug>/`` as ``paper.pdf``, ``meta.json`` and ``paper.md`` (the text the tutor reads).
Pages, bands of pages and named figures or tables are rendered to PNG on demand.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import itertools
import json
import os
import re
import shutil
import statistics
import struct
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

MAX_PDF_BYTES = 60 * 1024 * 1024
_MAX_API_BYTES = 8 * 1024 * 1024
_TIMEOUT = 60  # seconds a server may stay silent before we give up
_DEADLINE = 600  # seconds a whole download may take
_USER_AGENT = "study-app"
_ARXIV_API = "https://export.arxiv.org/api/query"
_ARXIV_INTERVAL = 3.0  # arXiv asks API clients for at most one call every 3 seconds
_OPENREVIEW_APIS = ("https://api2.openreview.net/notes", "https://api.openreview.net/notes")
_HF_DAILY = "https://huggingface.co/api/daily_papers"
_SITES = {
    "arxiv.org": "arXiv",
    "export.arxiv.org": "arXiv",
    "openreview.net": "OpenReview",
    "api.openreview.net": "OpenReview",
    "api2.openreview.net": "OpenReview",
    "huggingface.co": "Hugging Face",
}

_CROP_SCALE = 2.0
_ANALYSIS_SCALE = 2.0
_MAX_PIXELS = 24_000_000
_CROP_MARGIN = 12  # white pixels around a crop
_SNAP_LIMIT = 0.12  # a crop edge may move at most this share of the page height
_PAPER = bytes(range(0xF0, 0x100))  # near-white bytes count as blank paper

_BAD_LINK = (
    "That doesn't look like a paper link. Paste an arXiv link (like "
    "https://arxiv.org/abs/1706.03762), an OpenReview link, or a direct link to a PDF."
)
_TOO_LARGE = (
    f"This PDF is larger than {MAX_PDF_BYTES // 2**20} MB, the most Study App saves. "
    "Try a smaller copy of the paper."
)


class PaperError(Exception):
    """Something went wrong with a paper. The message is shown to the learner.

    save_from is set when a site serves the PDF to a browser but not to Study App (OpenReview
    asks for a browser check, for example): the learner can open that address, save the PDF and
    upload it together with the link.
    """

    def __init__(self, message: str, *, status: int = 0, save_from: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.save_from = save_from


# Links ----------------------------------------------------------------------------------------

_ARXIV_NEW = r"\d{4}\.\d{4,5}(?:v\d+)?"
_ARXIV_OLD = r"[a-z][a-z-]*(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?"
_BARE_ARXIV = re.compile(rf"(?i:arxiv:)?\s*({_ARXIV_NEW}|{_ARXIV_OLD})")
_ARXIV_PATH = re.compile(rf"/(?:abs|pdf|html)/({_ARXIV_NEW}|{_ARXIV_OLD})(?:\.pdf)?/?")
_OPENREVIEW_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def resolve(source: str) -> dict:
    """Work out what kind of paper a link or arXiv id points to, without any network call."""
    text = source.strip().strip("<>").strip()
    if bare := _BARE_ARXIV.fullmatch(text):
        return _arxiv_ref(bare[1])
    if "://" not in text and re.match(r"(?:www\.)?(?:arxiv\.org|openreview\.net)/", text, re.I):
        text = "https://" + text
    url = urllib.parse.urlsplit(text)
    if url.scheme.lower() not in ("http", "https") or not url.hostname or " " in text:
        raise PaperError(_BAD_LINK)
    host = url.hostname.lower().removeprefix("www.")
    if host in ("arxiv.org", "export.arxiv.org"):
        match = _ARXIV_PATH.fullmatch(url.path)
        if not match:
            raise PaperError(
                "That arXiv link doesn't point to a paper. "
                "Use the paper's page, like https://arxiv.org/abs/1706.03762."
            )
        return _arxiv_ref(match[1])
    if host == "openreview.net":
        ids = urllib.parse.parse_qs(url.query).get("id", [])
        if url.path.rstrip("/") not in ("/forum", "/pdf") or not ids:
            raise PaperError(
                "That OpenReview link doesn't point to a paper. "
                "Use the paper's page, like https://openreview.net/forum?id=YicbFdNTTy."
            )
        if not _OPENREVIEW_ID.fullmatch(ids[0]):
            raise PaperError("That OpenReview link has an id Study App doesn't recognize.")
        return {
            "kind": "openreview",
            "id": ids[0],
            "pdfUrl": f"https://openreview.net/pdf?id={ids[0]}",
            "pageUrl": f"https://openreview.net/forum?id={ids[0]}",
        }
    # A plain PDF link gets its id (a hash of the file) once it is downloaded.
    plain = urllib.parse.urlunsplit(url._replace(fragment=""))
    return {"kind": "pdf", "id": "", "pdfUrl": plain, "pageUrl": plain}


def _arxiv_ref(arxiv_id: str) -> dict:
    return {
        "kind": "arxiv",
        "id": arxiv_id,
        "pdfUrl": f"https://arxiv.org/pdf/{arxiv_id}",
        "pageUrl": f"https://arxiv.org/abs/{arxiv_id}",
    }


def _slug_for(ref: dict) -> str:
    return f"{ref['kind']}-{ref['id'].replace('/', '-')}"


def _valid_slug(slug: object) -> bool:
    return isinstance(slug, str) and bool(_SLUG.fullmatch(slug)) and ".." not in slug


# Network --------------------------------------------------------------------------------------


class _WebOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects only to http and https addresses."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme.lower() not in ("http", "https"):
            raise PaperError(
                f"{_site(req.full_url)} tried to send Study App to a non-web address, so the "
                "download was stopped. Save the PDF in your browser and upload it here."
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_WebOnlyRedirects)


def _http_get(url: str, *, max_bytes: int = _MAX_API_BYTES) -> bytes:
    """Fetch a web address and return its body. Every network call in this module goes here."""
    if urllib.parse.urlsplit(url).scheme.lower() not in ("http", "https"):
        raise PaperError(_BAD_LINK)
    site = _site(url)
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    try:
        with _OPENER.open(request, timeout=_TIMEOUT) as response:
            length = response.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > max_bytes:
                raise PaperError(_too_large(max_bytes))
            return _read_capped(response, max_bytes, site)
    except urllib.error.HTTPError as exc:
        raise PaperError(_status_message(site, exc.code), status=exc.code) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise PaperError(_slow_message(site)) from None
        raise PaperError(
            f"Could not reach {site}. Check your internet connection and the link, then try again."
        ) from None
    except TimeoutError:
        raise PaperError(_slow_message(site)) from None
    except (OSError, http.client.HTTPException):
        raise PaperError(f"The connection to {site} broke off. Try again in a minute.") from None


def _read_capped(response, max_bytes: int, site: str) -> bytes:
    chunks: list[bytes] = []
    total = 0
    deadline = time.monotonic() + _DEADLINE
    while chunk := response.read(64 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise PaperError(_too_large(max_bytes))
        if time.monotonic() > deadline:
            raise PaperError(_slow_message(site))
        chunks.append(chunk)
    return b"".join(chunks)


def _site(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "the website").lower().removeprefix("www.")
    return _SITES.get(host, host)


def _too_large(max_bytes: int) -> str:
    if max_bytes == MAX_PDF_BYTES:
        return _TOO_LARGE
    return "The website sent far more data than expected, so Study App stopped. Try again later."


def _slow_message(site: str) -> str:
    return f"{site} took too long to answer. Try again in a minute."


def _status_message(site: str, code: int) -> str:
    if code in (404, 410):
        return (
            f"{site} has nothing at that address (error {code}). "
            "Check that the link is complete and correct."
        )
    if code in (401, 403):
        return (
            f"{site} would not let Study App download this (error {code}). Open the PDF in "
            "your browser, save it, and upload it here."
        )
    if code == 429:
        return (
            f"{site} is getting too many requests right now (error 429). "
            "Wait a minute and try again."
        )
    if code >= 500:
        return f"{site} is having trouble right now (error {code}). Try again in a few minutes."
    return (
        f"{site} refused the request (error {code}). "
        "Check the link, or save the PDF in your browser and upload it here."
    )


class _Throttle:
    """Space out calls to a service that asks clients to pause between requests.

    When the service says it is overloaded (error 429 or 503), calls stop for backoff seconds
    and fail at once with that error, instead of asking again and waiting on a busy server.
    """

    def __init__(self, interval: float, backoff: float = 60.0) -> None:
        self.interval = interval
        self.backoff = backoff
        self._lock = threading.Lock()
        self._next = 0.0
        self._paused: tuple[float, PaperError] | None = None

    def wait(self) -> None:
        with self._lock:
            if self._paused and time.monotonic() < self._paused[0]:
                error = self._paused[1]
                raise PaperError(str(error), status=error.status)
            delay = self._next - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._next = time.monotonic() + self.interval

    def failed(self, error: PaperError) -> None:
        if error.status in (429, 503):
            with self._lock:
                self._paused = (time.monotonic() + self.backoff, error)


_ARXIV_THROTTLE = _Throttle(_ARXIV_INTERVAL)


def _arxiv_get(params: dict) -> bytes:
    _ARXIV_THROTTLE.wait()
    try:
        return _http_get(f"{_ARXIV_API}?{urllib.parse.urlencode(params)}")
    except PaperError as exc:
        _ARXIV_THROTTLE.failed(exc)
        raise


# Metadata -------------------------------------------------------------------------------------

_ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
_VENUES = (
    "ACL|EMNLP|NAACL|EACL|AACL|COLING|LREC|TACL|CoNLL|NeurIPS|NIPS|ICLR|ICML|AISTATS|UAI|COLT|"
    "CVPR|ICCV|ECCV|WACV|AAAI|IJCAI|KDD|WSDM|SIGIR|WWW|TMLR|JMLR|COLM|Interspeech|ICASSP|CoRL"
)
_VENUE = re.compile(rf"\b({_VENUES})\b\W{{0,3}}((?:19|20)\d\d)\b")


def _parse_arxiv_feed(data: bytes) -> list[dict]:
    """Read an arXiv API Atom feed into plain entries (id keeps its version)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise PaperError(
            "arXiv sent an answer Study App could not read. Try again later."
        ) from None
    entries = []
    for entry in root.findall("a:entry", _ATOM):
        match = re.search(r"arxiv\.org/abs/(.+)$", _child_text(entry, "a:id"))
        if not match:  # arXiv reports a bad query as an entry pointing at /api/errors
            continue
        entries.append(
            {
                "id": match[1],
                "title": _squash(_child_text(entry, "a:title")),
                "authors": [_squash(n.text or "") for n in entry.findall("a:author/a:name", _ATOM)],
                "published": _child_text(entry, "a:published")[:10],
                "summary": _squash(_child_text(entry, "a:summary")),
                "venue": _venue(
                    _child_text(entry, "arxiv:journal_ref"), _child_text(entry, "arxiv:comment")
                ),
            }
        )
    return entries


def _child_text(element: ET.Element, path: str) -> str:
    child = element.find(path, _ATOM)
    return (child.text or "") if child is not None else ""


def _venue(journal_ref: str, comment: str) -> str:
    if journal_ref.strip():
        return _squash(journal_ref)
    match = _VENUE.search(comment)
    return f"{match[1]} {match[2]}" if match else ""


def _listing(entry: dict) -> dict:
    """An arXiv entry in the shape search() returns: the unversioned id, so adds stay current."""
    base = re.sub(r"v\d+$", "", entry["id"])
    return {
        "id": base,
        "title": entry["title"],
        "authors": entry["authors"],
        "published": entry["published"],
        "summary": entry["summary"],
        "pageUrl": f"https://arxiv.org/abs/{base}",
        "pdfUrl": f"https://arxiv.org/pdf/{base}",
    }


def _parse_openreview(data: bytes, note_id: str) -> dict:
    """Read an OpenReview notes answer (API v1 or v2) into title, authors and the rest."""
    try:
        notes = json.loads(data).get("notes") or []
    except (ValueError, AttributeError):
        raise PaperError("OpenReview sent an answer Study App could not read.") from None
    note = next((n for n in notes if isinstance(n, dict) and n.get("id") == note_id), None)
    if note is None:
        return {}
    content = note.get("content") if isinstance(note.get("content"), dict) else {}

    def field(name: str) -> object:
        value = content.get(name)
        return value.get("value") if isinstance(value, dict) else value  # v2 wraps every value

    authors = field("authors")
    stamp = next((note[k] for k in ("pdate", "odate", "cdate") if isinstance(note.get(k), int)), 0)
    return {
        "title": _squash(_as_text(field("title"))),
        "authors": [_squash(a) for a in authors if isinstance(a, str)]
        if isinstance(authors, list)
        else [],
        "abstract": _squash(_as_text(field("abstract"))),
        "venue": _squash(_as_text(field("venue"))),
        "published": _date_from_millis(stamp),
    }


def _date_from_millis(stamp: int) -> str:
    if stamp <= 0:
        return ""
    return datetime.fromtimestamp(stamp / 1000, tz=UTC).strftime("%Y-%m-%d")


def _parse_daily(data: bytes) -> list[dict]:
    """Read Hugging Face daily papers into the search() shape plus upvotes, most upvoted first."""
    try:
        items = json.loads(data)
    except ValueError:
        items = None
    if not isinstance(items, list):
        raise PaperError("Hugging Face sent an answer Study App could not read. Try again later.")
    papers = []
    for item in items:
        paper = item.get("paper") if isinstance(item, dict) else None
        if not isinstance(paper, dict) or not re.fullmatch(_ARXIV_NEW, str(paper.get("id", ""))):
            continue
        authors = paper.get("authors") if isinstance(paper.get("authors"), list) else []
        listing = _listing(
            {
                "id": paper["id"],
                "title": _squash(_as_text(paper.get("title") or item.get("title"))),
                "authors": [
                    _squash(a["name"])
                    for a in authors
                    if isinstance(a, dict) and isinstance(a.get("name"), str)
                ],
                "published": _as_text(paper.get("publishedAt"))[:10],
                "summary": _squash(_as_text(paper.get("summary") or item.get("summary"))),
            }
        )
        if isinstance(paper.get("upvotes"), int):
            listing["upvotes"] = paper["upvotes"]
        papers.append(listing)
    return sorted(papers, key=lambda p: -p.get("upvotes", 0))


def _as_text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _squash(text: str) -> str:
    return " ".join(text.split())


def _remote_details(ref: dict) -> dict:
    """Title, authors and the rest from arXiv or OpenReview; empty when the site can't help."""
    if ref["kind"] == "arxiv":
        return _arxiv_details(ref["id"])
    if ref["kind"] == "openreview":
        for api in _OPENREVIEW_APIS:
            details = _openreview_details(api, ref["id"])
            if details.get("title"):
                return details
    return {}


# Missing details are not fatal: the PDF itself still gives a title.


def _arxiv_details(arxiv_id: str) -> dict:
    try:
        entries = _parse_arxiv_feed(_arxiv_get({"id_list": arxiv_id}))
    except PaperError:
        return {}
    return {**entries[0], "abstract": entries[0]["summary"]} if entries else {}


def _openreview_details(api: str, note_id: str) -> dict:
    try:
        return _parse_openreview(
            _http_get(f"{api}?{urllib.parse.urlencode({'id': note_id})}"), note_id
        )
    except PaperError:
        return {}


# Search ---------------------------------------------------------------------------------------


def search(query: str | list[str], limit: int = 10, *, recent: bool = False) -> list[dict]:
    """Search arXiv. Each query needs all its words; a list of queries matches any of them."""
    queries = [query] if isinstance(query, str) else list(query)
    clauses = [clause for clause in map(_search_clause, queries) if clause]
    if not clauses:
        raise PaperError('Type a few words to search for, like "retrieval augmented generation".')
    expression = clauses[0] if len(clauses) == 1 else " OR ".join(f"({c})" for c in clauses)
    params = {
        "search_query": expression,
        "start": 0,
        "max_results": max(1, min(limit, 100)),
        "sortBy": "submittedDate" if recent else "relevance",
        "sortOrder": "descending",
    }
    return [_listing(entry) for entry in _parse_arxiv_feed(_arxiv_get(params))]


# Words that say nothing about a topic. Requiring them would only narrow the results.
_FILLER = frozenset(
    {"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into", "is", "it"}
    | {"of", "on", "or", "over", "the", "to", "under", "via", "vs", "with"}
)


def _search_clause(query: str) -> str:
    words = re.findall(r"\w+", query.lower())
    kept = [word for word in words if word not in _FILLER] or words
    # Lowercase words never read as arXiv's AND/OR/ANDNOT operators.
    return " AND ".join(f"all:{word}" for word in kept)


def trending(limit: int = 20) -> list[dict]:
    """Today's most upvoted papers on Hugging Face daily papers."""
    papers = _parse_daily(_http_get(f"{_HF_DAILY}?limit=100"))
    return papers[: max(1, limit)]


# Library --------------------------------------------------------------------------------------

_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def _locked(library: Path, slug: str) -> Iterator[None]:
    key = f"{library.resolve()}/{slug}"
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(key, threading.Lock())
    with lock:
        yield


def add_paper(
    library: Path, source: str | None = None, *, upload: bytes | None = None, filename: str = ""
) -> dict:
    """Save a paper from a link or an uploaded PDF and return its meta. Re-adding is free."""
    if source is None and upload is None:
        raise PaperError("Paste a link or upload a PDF.")
    library = Path(library)
    if upload is not None:
        data = _require_pdf(upload, uploaded=True)
        ref = {"kind": "pdf", "id": _digest(data), "pdfUrl": "", "pageUrl": ""}
        if source:
            # The PDF the learner saved from a link Study App couldn't download, so the paper
            # keeps that link and adding the link again finds it.
            linked = resolve(source)
            ref = {**linked, "id": linked["id"] or ref["id"]}
        return _add(library, ref, data, filename)
    ref = resolve(source or "")
    if ref["kind"] == "pdf":
        known = next((p for p in list_papers(library) if p.get("pdfUrl") == ref["pdfUrl"]), None)
        if known is not None:
            return known
        data = _download(ref["pdfUrl"])
        return _add(library, {**ref, "id": _digest(data)}, data)
    return _add(library, ref, None)


def _add(library: Path, ref: dict, data: bytes | None, filename: str = "") -> dict:
    slug = _slug_for(ref)
    with _locked(library, slug):
        existing = get_paper(library, slug)
        if existing is not None:
            return existing
        if data is None:
            data = _download(ref["pdfUrl"])
        return _store(library, slug, ref, data, filename)


def _download(url: str) -> bytes:
    try:
        return _require_pdf(_http_get(url, max_bytes=MAX_PDF_BYTES), uploaded=False)
    except PaperError as exc:
        # Refused, or answered with a web page (often a bot check): a browser can likely get it.
        if exc.status in (401, 403) or str(exc) == _NOT_A_PDF:
            raise PaperError(str(exc), status=exc.status, save_from=url) from None
        raise


def _require_pdf(data: bytes, *, uploaded: bool) -> bytes:
    if len(data) > MAX_PDF_BYTES:
        raise PaperError(_TOO_LARGE)
    if b"%PDF-" not in data[:1024]:
        if uploaded:
            raise PaperError("That file is not a PDF. Upload the paper as a .pdf file.")
        raise PaperError(_NOT_A_PDF)
    return data


_NOT_A_PDF = (
    "That link didn't lead to a PDF file. Open it in your browser, save the PDF, "
    "and upload it here."
)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def _store(library: Path, slug: str, ref: dict, data: bytes, filename: str) -> dict:
    info = _read_pdf(data)
    details = _remote_details(ref)
    title = details.get("title") or info.title or _title_from_filename(filename)
    meta = {
        "slug": slug,
        "kind": ref["kind"],
        "id": ref["id"],
        "title": title or "Untitled paper",
        "authors": details.get("authors") or info.authors,
        "published": details.get("published", ""),
        "venue": details.get("venue", ""),
        "abstract": details.get("abstract") or info.abstract,
        "pageUrl": ref["pageUrl"],
        "pdfUrl": ref["pdfUrl"],
        "added": datetime.now().astimezone().isoformat(timespec="seconds"),
        "pages": len(info.texts),
        "figures": info.figures,
    }
    folder = library / slug
    try:
        folder.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(folder / ".pages", ignore_errors=True)
        _write_atomic(folder / "paper.pdf", data)
        _write_atomic(folder / "paper.md", _markdown(meta, info.texts).encode())
        # meta.json goes last: a folder without it is an unfinished add and gets redone.
        _write_atomic(folder / "meta.json", json.dumps(meta, indent=2, ensure_ascii=False).encode())
    except OSError as exc:
        raise PaperError(
            f"Could not save the paper in {folder}: {exc.strerror or exc}. "
            "Check that the study folder exists and the disk has space."
        ) from None
    return meta


def _title_from_filename(filename: str) -> str:
    return " ".join(re.split(r"[_\s]+", Path(filename).stem)).strip()


def _write_atomic(path: Path, data: bytes) -> None:
    """Replace a file in one step, so readers never see it half written."""
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def list_papers(library: Path) -> list[dict]:
    """Every saved paper, newest added first. Damaged folders are skipped."""
    library = Path(library)
    if not library.is_dir():
        return []
    papers = [meta for item in library.iterdir() if (meta := get_paper(library, item.name))]
    return sorted(papers, key=lambda meta: datetime.fromisoformat(meta["added"]), reverse=True)


def get_paper(library: Path, slug: str) -> dict | None:
    """The saved meta of one paper, or None when there is no such paper (or it is damaged)."""
    if not _valid_slug(slug):
        return None
    folder = Path(library) / slug
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        added = datetime.fromisoformat(meta["added"])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if meta.get("slug") != slug or added.tzinfo is None or not (folder / "paper.pdf").is_file():
        return None
    return meta


def _paper_pdf(library: Path, slug: str) -> Path:
    if get_paper(library, slug) is None:
        raise PaperError("That paper is not in your library. Add it again from its link.")
    return Path(library) / slug / "paper.pdf"


# Reading PDFs ---------------------------------------------------------------------------------

_LIGATURES = str.maketrans(
    {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ufffd-\uffff]")
_HYPHEN_BREAK = "\x02"  # pdfium's mark for a word hyphenated across two lines
_SENTENCE_ENDS = (".", ":", ";", "!", "?", ")")
_ABSTRACT = re.compile(
    r"\bA(?:bstract|BSTRACT)\b[\s.:]*(.+?)"
    r"(?=\n\s*(?:\d\.?|I\.)?\s*(?:Introduction|INTRODUCTION)\b|\n\s*(?:Keywords|Index Terms)|\Z)",
    re.S,
)
_JUNK_TITLE = re.compile(r"\.(?:pdf|docx?|tex|dvi|ps)$|^(?:Microsoft Word|untitled|arXiv:)", re.I)


@dataclass(frozen=True)
class _Run:
    """Text on one line, split where a wide gap suggests another column or table cell."""

    text: str
    left: float
    bottom: float
    right: float
    top: float
    size: float  # font size in points, after any scaling

    @property
    def width(self) -> float:
        return self.right - self.left

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass(frozen=True)
class _Caption:
    label: str  # normalized, like "Figure 2" or "Table 1"
    strength: int  # how surely this is a caption rather than a sentence mentioning it
    text: str
    left: float
    bottom: float
    right: float
    top: float
    size: float
    lines: int

    @property
    def kind(self) -> str:
        return self.label.split()[0]


@dataclass(frozen=True)
class _PdfInfo:
    texts: list[str]
    title: str
    authors: list[str]
    abstract: str
    figures: list[dict]


@contextlib.contextmanager
def _open_pdf(source: Path | bytes) -> Iterator[pdfium.PdfDocument]:
    try:
        document = pdfium.PdfDocument(str(source) if isinstance(source, Path) else source)
    except pdfium.PdfiumError as exc:
        # pdfium's error code can linger from an earlier failure, so also look for the lock.
        if exc.err_code == pdfium_c.FPDF_ERR_PASSWORD and _encrypted(source):
            raise PaperError(
                "This PDF is locked with a password. Save an unlocked copy and upload that."
            ) from None
        raise PaperError(
            "This PDF could not be opened; it may be damaged or incomplete. "
            "Try downloading it again, or upload a different copy."
        ) from None
    try:
        if len(document) == 0:
            raise PaperError("This PDF has no pages. Try a different copy of the paper.")
        yield document
    except pdfium.PdfiumError:
        raise PaperError(
            "Part of this PDF is damaged, so Study App could not read it. "
            "Try downloading it again, or upload a different copy."
        ) from None
    finally:
        document.close()


def _encrypted(source: Path | bytes) -> bool:
    # Every encrypted PDF names its /Encrypt dictionary in an uncompressed trailer.
    try:
        data = source.read_bytes() if isinstance(source, Path) else source
    except OSError:
        return False
    return b"/Encrypt" in data


def _check_page_number(number: object) -> None:
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise PaperError("Pages are numbered from 1. Ask for a page by its number.")


@contextlib.contextmanager
def _open_page(document: pdfium.PdfDocument, number: int) -> Iterator[pdfium.PdfPage]:
    _check_page_number(number)
    if number > len(document):
        raise PaperError(f"This paper has {len(document)} pages, so there is no page {number}.")
    page = document[number - 1]
    try:
        yield page
    finally:
        page.close()


def _read_page(document: pdfium.PdfDocument, number: int) -> tuple[str, list[_Run]]:
    with _open_page(document, number) as page:
        textpage = page.get_textpage()
        try:
            return _clean_text(textpage.get_text_bounded()), _text_runs(textpage)
        finally:
            textpage.close()


def _read_pdf(data: bytes) -> _PdfInfo:
    with _open_pdf(data) as document:
        pages = [_read_page(document, number) for number in range(1, len(document) + 1)]
        meta_title = _squash(document.get_metadata_value("Title"))
        meta_author = document.get_metadata_value("Author")
        half_page = document.get_page_size(0)[1] / 2
    texts = [text for text, _ in pages]
    title = meta_title if len(meta_title) >= 6 and not _JUNK_TITLE.search(meta_title) else ""
    abstract = _ABSTRACT.search(texts[0])
    return _PdfInfo(
        texts=texts,
        title=_unshout(title or _largest_text(pages[0][1], half_page)),
        authors=[name for name in map(_squash, re.split(r",|;|\band\b", meta_author)) if name],
        abstract=_squash(abstract[1])[:3000] if abstract else "",
        figures=[
            {"label": label, "page": page, "caption": _shorten(caption.text, 200)}
            for label, (page, caption) in _caption_index([runs for _, runs in pages]).items()
        ],
    )


_MINOR_WORDS = frozenset(
    {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of"}
    | {"on", "or", "over", "per", "the", "to", "via", "vs", "with"}
)


def _unshout(title: str) -> str:
    """An all-capitals title, as some venues print them, in title case.

    Acronyms can't be told from words, so "BERT" becomes "Bert": still easier to read.
    """
    if re.search(r"[a-z]", title) or not re.search(r"[A-Z]", title):
        return title
    words = []
    starts = True  # the first word, and the first after a colon, keep a capital
    for token in title.split(" "):
        if re.search(r"\d", token):
            word = re.sub(r"(?<=\d)X(?=\d)", "x", token)  # 16X16
        elif not starts and token.lower().strip(",;") in _MINOR_WORDS:
            word = token.lower()
        else:
            word = re.sub(r"[a-z]", lambda letter: letter[0].upper(), token.lower(), count=1)
            word = re.sub(r"(?<=-)[a-z]", lambda letter: letter[0].upper(), word)
        words.append(word)
        starts = token.endswith((":", "?", "!", "."))
    return " ".join(words)


def _largest_text(runs: list[_Run], above: float) -> str:
    """The biggest horizontal text in the top half of a page: usually the title."""
    candidates = [r for r in runs if r.bottom > above and len(r.text) >= 3 and r.width > r.size]
    if not candidates:
        return ""
    biggest = max(run.size for run in candidates)
    lines = sorted((r for r in candidates if r.size >= biggest - 0.5), key=lambda r: -r.top)
    return _shorten(_join_lines([run.text for run in lines]), 300)


def _clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").translate(_LIGATURES)
    # Keep the hyphen before digits and capitals ("GPT-4"), drop it inside ordinary words.
    text = re.sub(rf"{_HYPHEN_BREAK}\s*(?=[A-Z0-9])", "-", text)
    text = _CONTROL.sub("", text.replace(_HYPHEN_BREAK, ""))
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def _join_lines(lines: list[str]) -> str:
    joined = ""
    for line in lines:
        if joined.endswith(_HYPHEN_BREAK):
            joined = joined[:-1] + ("-" if line[:1].isupper() or line[:1].isdigit() else "")
        elif joined:
            joined += " "
        joined += line
    return _squash(_clean_text(joined))


def _shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def _text_runs(textpage: pdfium.PdfTextPage) -> list[_Run]:
    """Group the page's characters into runs of text that share a line."""
    runs: list[_Run] = []
    chars: list[str] = []
    boxes: list[tuple[float, float, float, float]] = []
    sizes: list[float] = []

    def flush() -> None:
        text = "".join(chars).strip()
        if boxes and text:
            runs.append(
                _Run(
                    text,
                    min(b[0] for b in boxes),
                    min(b[1] for b in boxes),
                    max(b[2] for b in boxes),
                    max(b[3] for b in boxes),
                    statistics.median(sizes),
                )
            )
        chars.clear()
        boxes.clear()
        sizes.clear()

    matrix = pdfium_c.FS_MATRIX()
    glyph = ""  # the last visible character, which decides how wide a gap may be
    for index in range(textpage.count_chars()):
        char = chr(pdfium_c.FPDFText_GetUnicode(textpage.raw, index))
        if char in "\r\n" or char == _HYPHEN_BREAK:
            chars.append(char.strip())
            flush()
            continue
        box = textpage.get_charbox(index)
        if char.isspace() or box[2] <= box[0] or box[3] <= box[1]:
            chars.append(" " if char.isspace() else char)
            continue
        size = _font_size(textpage, index, matrix)
        if boxes and _starts_new_run(boxes[-1], box, max(size, sizes[-1]), glyph):
            flush()
        chars.append(char)
        boxes.append(box)
        sizes.append(size)
        glyph = char
    flush()
    return runs


def _font_size(textpage: pdfium.PdfTextPage, index: int, matrix: pdfium_c.FS_MATRIX) -> float:
    # pdfium reports the size before the text matrix, which some writers use to scale 1pt fonts.
    size = pdfium_c.FPDFText_GetFontSize(textpage.raw, index)
    if pdfium_c.FPDFText_GetMatrix(textpage.raw, index, matrix):
        size *= abs(matrix.a * matrix.d - matrix.b * matrix.c) ** 0.5
    return size


def _starts_new_run(previous: tuple, box: tuple, size: float, before: str) -> bool:
    # Justified lines stretch the space after a sentence far more than between words.
    widest = (2.2 if before in _SENTENCE_ENDS else 0.9) * size
    if box[0] - previous[2] > widest or box[2] < previous[0] - size:
        return True
    return abs((box[1] + box[3]) - (previous[1] + previous[3])) / 2 > 0.8 * size


def _markdown(meta: dict, texts: list[str]) -> str:
    """The paper as one Markdown file for the tutor: details, then each page, then figures."""
    facts = [
        ("Authors", ", ".join(meta["authors"])),
        ("Published", meta["published"]),
        ("Venue", meta["venue"]),
        ("Link", meta["pageUrl"]),
    ]
    sections = ["\n".join([f"# {meta['title']}", *(f"- {k}: {v}" for k, v in facts if v)])]
    if meta["abstract"]:
        sections.append(f"## Abstract\n\n{meta['abstract']}")
    for number, text in enumerate(texts, 1):
        # A page line starting with "#" (like "#L = layers") must not read as a heading.
        body = re.sub(r"(?m)^#", r"\\#", text) or "(no text on this page)"
        sections.append(f"## Page {number}\n\n{body}")
    if meta["figures"]:
        listed = [f"- {f['label']} (page {f['page']}): {f['caption']}" for f in meta["figures"]]
        sections.append("## Figures and tables\n\n" + "\n".join(listed))
    return "\n\n".join(sections) + "\n"


# Captions -------------------------------------------------------------------------------------

_CAPTION_START = re.compile(
    r"(?P<kind>Figure|Fig\.|FIGURE|FIG\.|Table|TABLE|Tab\.)\s*"
    r"(?P<number>(?:[A-Z]\.?)?\d+(?:\.\d+)*|[IVXL]+)(?P<rest>.*)",
    re.S,
)
_LABEL = re.compile(
    r"\s*(fig(?:ure)?|tab(?:le)?)\.?\s*((?:[a-z]\.?)?\d+(?:\.\d+)*|[ivxl]+)[a-z]?\s*", re.I
)
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50}


def _parse_label(label: str) -> str:
    match = _LABEL.fullmatch(label or "")
    if not match:
        raise PaperError('Ask for a figure or table by its label, like "Figure 2" or "Table 1".')
    kind = "Figure" if match[1].lower().startswith("f") else "Table"
    return f"{kind} {_normal_number(match[2])}"


def _normal_number(number: str) -> str:
    if not re.fullmatch(r"[IVXL]+", number.upper()):
        return number.upper()
    values = [_ROMAN[char] for char in number.upper()]
    total = sum(-v if v < after else v for v, after in zip(values, [*values[1:], 0], strict=True))
    return str(total)


def _caption_strength(text: str) -> tuple[str, int] | None:
    """The label a line starts with if it reads like a caption, with how sure that is."""
    match = _CAPTION_START.match(text)
    if not match:
        return None
    rest = match["rest"].lstrip()
    if rest[:1] in (":", "|"):
        strength = 3
    elif not rest or rest[:1] in ("\u2013", "\u2014", "-"):
        strength = 2  # "TABLE I" alone on its line, or a dash
    elif rest[:1] == ".":
        strength = 1  # also how a sentence ends: "... shown in Figure 2."
    else:
        return None
    kind = "Figure" if match["kind"].lower().startswith("f") else "Table"
    return f"{kind} {_normal_number(match['number'])}", strength


def _captions(runs: list[_Run]) -> list[_Caption]:
    captions = []
    for run in runs:
        found = _caption_strength(run.text)
        if found:
            captions.append(_caption_block(runs, run, *found))
    return captions


def _caption_block(runs: list[_Run], first: _Run, label: str, strength: int) -> _Caption:
    """Follow a caption's first line down through the lines that continue it."""
    size = first.size
    left, bottom, right, top = first.left, first.bottom, first.right, first.top
    lines = [first]
    for run in sorted((r for r in runs if r.middle < first.middle), key=lambda r: -r.middle):
        if abs(run.size - size) > 0.15 * size or run.right < left - size or run.left > right + size:
            continue  # other text beside the caption: another column or float
        if abs(run.middle - lines[-1].middle) < 0.5 * size:
            continue  # same line, across a gap too wide to be a space
        if lines[-1].middle - run.middle > 1.65 * size or _caption_strength(run.text):
            break
        lines.append(run)
        left, bottom = min(left, run.left), min(bottom, run.bottom)
        right, top = max(right, run.right), max(top, run.top)
    joined = _join_lines([line.text for line in lines])
    text = _CAPTION_START.match(joined)["rest"].lstrip(" :.|\u2013\u2014-")
    return _Caption(label, strength, text, left, bottom, right, top, size, len(lines))


def _caption_index(pages: list[list[_Run]]) -> dict[str, tuple[int, _Caption]]:
    """The most caption-like line for each label with its 1-based page: figures, then tables."""
    best: dict[str, tuple[int, _Caption]] = {}
    for number, runs in enumerate(pages, 1):
        for caption in sorted(_captions(runs), key=lambda c: -c.top):
            if caption.label not in best or caption.strength > best[caption.label][1].strength:
                best[caption.label] = (number, caption)
    return dict(sorted(best.items(), key=lambda item: _label_order(item[0])))


def _label_order(label: str) -> tuple:
    kind, number = label.split(" ", 1)
    parts = [(0, int(part)) if part.isdigit() else (1, part) for part in number.split(".")]
    return kind != "Figure", parts


# Rendering ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Raster:
    """Rendered page pixels, top row first; one byte per channel."""

    data: bytes
    width: int
    height: int
    stride: int
    channels: int

    def span(self, y: int, x0: int, x1: int) -> tuple[int, int] | None:
        """The first and one-past-last inked pixel of row y within [x0, x1)."""
        start = y * self.stride
        row = self.data[start + x0 * self.channels : start + x1 * self.channels]
        inked = row.rstrip(_PAPER)
        if not inked:
            return None
        first = len(row) - len(row.lstrip(_PAPER))
        return x0 + first // self.channels, x0 + -(-len(inked) // self.channels)

    def blank(self, y: int, x0: int, x1: int) -> bool:
        return self.span(y, x0, x1) is None

    def png(self, x0: int, y0: int, x1: int, y1: int, margin: int = 0) -> bytes:
        c = self.channels
        pad = b"\xff" * (margin * c)
        blank = b"\x00" + b"\xff" * ((x1 - x0 + 2 * margin) * c)
        rows = [blank] * margin
        for y in range(y0, y1):
            start = y * self.stride
            rows.append(b"\x00" + pad + self.data[start + x0 * c : start + x1 * c] + pad)
        rows += [blank] * margin
        color_type = 2 if c == 3 else 0
        header = struct.pack(">IIBBBBB", x1 - x0 + 2 * margin, len(rows), 8, color_type, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", header)
            + _png_chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
            + _png_chunk(b"IEND", b"")
        )


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _render(page: pdfium.PdfPage, scale: float, *, gray: bool = False) -> _Raster:
    width, height = page.get_size()
    scale = min(scale, (_MAX_PIXELS / (width * height)) ** 0.5)
    bitmap = page.render(scale=scale, grayscale=gray, rev_byteorder=True, draw_annots=False)
    try:
        return _Raster(
            bytes(bitmap.buffer), bitmap.width, bitmap.height, bitmap.stride, bitmap.n_channels
        )
    finally:
        bitmap.close()


def render_page(library: Path, slug: str, page: int, *, scale: float = 2.0) -> bytes:
    """A whole page as PNG (page is 1-based). Renders are cached next to the paper."""
    _check_page_number(page)
    pdf = _paper_pdf(library, slug)
    scale = round(max(0.5, min(float(scale), 4.0)), 2)
    cached = pdf.parent / ".pages" / f"page-{page}-{scale:g}x.png"
    with contextlib.suppress(OSError):
        return cached.read_bytes()
    with _open_pdf(pdf) as document, _open_page(document, page) as pdf_page:
        raster = _render(pdf_page, scale)
    png = raster.png(0, 0, raster.width, raster.height)
    with contextlib.suppress(OSError):  # a cache that can't be written only costs speed
        cached.parent.mkdir(exist_ok=True)
        _write_atomic(cached, png)
    return png


def crop(
    library: Path,
    slug: str,
    page: int,
    top: float,
    bottom: float,
    left: float = 0.0,
    right: float = 1.0,
) -> bytes:
    """A band of a page as PNG, given as fractions of the page, grown so no line is cut."""
    if not (0 <= top < bottom <= 1 and 0 <= left < right <= 1):
        raise PaperError("That part of the page is empty or off the page. Pick a band inside it.")
    pdf = _paper_pdf(library, slug)
    with _open_pdf(pdf) as document, _open_page(document, page) as pdf_page:
        raster = _render(pdf_page, _CROP_SCALE)
    x0, x1 = _pixel_range(left, right, raster.width)
    y0, y1 = _pixel_range(top, bottom, raster.height)
    reach = round(_SNAP_LIMIT * raster.height)
    y0 = _snap(raster, y0, x0, x1, step=-1, stop=max(0, y0 - reach))
    y1 = _snap(raster, y1 - 1, x0, x1, step=1, stop=min(raster.height - 1, y1 - 1 + reach)) + 1
    return raster.png(x0, y0, x1, y1, margin=_CROP_MARGIN)


def _pixel_range(start: float, end: float, size: int) -> tuple[int, int]:
    first = min(int(start * size), size - 1)
    return first, max(first + 1, round(end * size))


def _snap(raster: _Raster, y: int, x0: int, x1: int, *, step: int, stop: int) -> int:
    """Move an edge row outward until it lies on blank paper (or reaches stop)."""
    while y != stop and not raster.blank(y, x0, x1):
        y += step
    return y


# Figures --------------------------------------------------------------------------------------

_GRAPHICS = (
    pdfium_c.FPDF_PAGEOBJ_PATH,
    pdfium_c.FPDF_PAGEOBJ_IMAGE,
    pdfium_c.FPDF_PAGEOBJ_SHADING,
    pdfium_c.FPDF_PAGEOBJ_FORM,
)
_SECTION_NUMBER = re.compile(r"(?:\d+(?:\.\d+)*|[A-Z](?:\.\d+)*)\.?")
_OTHER_CAPTION = re.compile(r"(?:Algorithm|Listing)\s+\d+\s*[:.]")
_WHOLE_PAGE = {"top": 0.0, "bottom": 1.0, "left": 0.0, "right": 1.0}
_HEADING = re.compile(
    r"(?:\d+(?:\.\d+)*\.?|[A-Z](?:\.\d+)+\.?|[IVX]+\.)\s+[A-Z]"
    r"|(?:Abstract|Acknowledg|References|Appendix|Conclusions?|Limitations|Ethics)\b"
)


@dataclass(frozen=True)
class _Style:
    """How the paper sets its body text: size, columns, and the top and bottom of the text."""

    body: float
    columns: tuple[tuple[float, float], ...]
    top: float
    bottom: float


@dataclass(frozen=True)
class _View:
    """One page prepared for finding a figure: text runs, graphics and pixels."""

    runs: list[_Run]
    graphics: list[tuple[float, float, float, float]]
    raster: _Raster
    bbox: tuple[float, float, float, float]
    style: _Style

    def px_x(self, x: float) -> int:
        left, _, right, _ = self.bbox
        return min(
            self.raster.width, max(0, round((x - left) * self.raster.width / (right - left)))
        )

    def px_y(self, y: float) -> int:
        _, bottom, _, top = self.bbox
        return min(
            self.raster.height, max(0, round((top - y) * self.raster.height / (top - bottom)))
        )


def figure(library: Path, slug: str, label: str) -> dict:
    """Where a figure or table sits on its page, as fractions, with its caption included."""
    wanted = _parse_label(label)
    pdf = _paper_pdf(library, slug)
    with _open_pdf(pdf) as document:
        pages = [_read_page(document, n)[1] for n in range(1, len(document) + 1)]
        found = _caption_index(pages).get(wanted)
        if found is None:
            raise PaperError(
                f"Could not find {wanted} in this paper. Check the label in the paper's text, "
                "or ask for the page instead."
            )
        number, caption = found
        style = _style([*pages[:4], pages[number - 1]])
        with _open_page(document, number) as page:
            if page.get_rotation() % 360:  # turned pages: show the whole page
                return {"page": number, "caption": caption.text, **_WHOLE_PAGE}
            view = _View(
                pages[number - 1],
                _graphic_boxes(page),
                _render(page, _ANALYSIS_SCALE, gray=True),
                page.get_bbox(),
                style,
            )
    x0, y0, x1, y1 = _locate(view, caption)
    width, height = view.raster.width, view.raster.height
    return {
        "page": number,
        "top": round(y0 / height, 4),
        "bottom": round(y1 / height, 4),
        "left": round(x0 / width, 4),
        "right": round(x1 / width, 4),
        "caption": caption.text,
    }


def _graphic_boxes(page: pdfium.PdfPage) -> list[tuple[float, float, float, float]]:
    left, bottom, right, top = page.get_bbox()
    boxes = []
    for item in page.get_objects(filter=_GRAPHICS, max_depth=1):
        box = item.get_bounds()
        if box[0] < left - 2 or box[1] < bottom - 2 or box[2] > right + 2 or box[3] > top + 2:
            continue  # bounds that leave the page belong to clipped content and mislead
        if box[2] - box[0] > 0.9 * (right - left) and box[3] - box[1] > 0.9 * (top - bottom):
            continue  # a page background tells nothing about where figures are
        boxes.append(box)
    return boxes


def _style(pages: list[list[_Run]]) -> _Style:
    """Measure the body text: the commonest size, and the columns its full lines fill."""
    sizes = Counter()
    for runs in pages:
        for run in runs:
            sizes[round(run.size * 2) / 2] += len(run.text)
    body = sizes.most_common(1)[0][0] if sizes else 10.0
    lines = [r for runs in pages for r in runs if _body_size(r, body) and len(r.text) >= 25]
    if not lines:
        return _Style(body, ((0.0, 1e6),), 1e6, -1e6)
    width = Counter(round(r.width / 2) * 2 for r in lines).most_common(1)[0][0]
    full = sorted((r for r in lines if r.width >= 0.92 * width), key=lambda r: r.left)
    groups: list[list[_Run]] = []
    for run in full:
        if groups and run.left < groups[-1][0].left + width / 2:
            groups[-1].append(run)
        else:
            groups.append([run])
    columns = tuple(
        (statistics.median(r.left for r in g), statistics.median(r.right for r in g))
        for g in groups
    )
    return _Style(body, columns, max(r.top for r in full), min(r.bottom for r in full))


def _body_size(run: _Run, body: float) -> bool:
    return abs(run.size - body) <= 0.08 * body


@dataclass(frozen=True)
class _Side:
    """What lies on one side of a caption, out to the nearest body text."""

    box: tuple[int, int, int, int]
    boxed_in: bool  # another caption ends it, so the content may be that caption's
    gap: int  # blank pixel rows between the caption and the content


def _locate(view: _View, caption: _Caption) -> tuple[int, int, int, int]:
    """Pixel box of the figure or table with its caption.

    Figures usually sit above their captions and tables below. A side that runs into another
    caption may hold that caption's float, so a side ending in body text wins over it. Between
    two equal sides, a caption sits closer to its own float than to what follows the float.
    """
    band = _band(view, caption)
    preferred = caption.kind == "Figure"
    sides = [_grow(view, band, caption, upward=upward) for upward in (preferred, not preferred)]
    found = [side for side in sides if side is not None]
    if not found:
        x0, x1 = view.px_x(caption.left), view.px_x(caption.right)
        return x0, view.px_y(caption.top), x1, view.px_y(caption.bottom)
    candidates = [side for side in found if not side.boxed_in] or found
    usual = candidates[0]
    return min(candidates, key=lambda side: side.gap - (_px(4) if side is usual else 0)).box


def _band(view: _View, caption: _Caption) -> tuple[float, float]:
    """The horizontal strip the float lives in: its column(s), or the box its caption is set in."""
    style = view.style
    touched = [c for c in style.columns if c[0] < caption.right and caption.left < c[1]]
    if not touched:
        return caption.left - style.body, caption.right + style.body
    left, right = min(c[0] for c in touched), max(c[1] for c in touched)
    width = right - left
    if caption.lines > 1 and caption.right - caption.left < 0.85 * width:
        return caption.left - 6, caption.right + 6  # a narrow box: side-by-side or wrapped
    center = (caption.left + caption.right) / 2
    if caption.lines == 1 and abs(center - (left + right) / 2) > 0.15 * width:
        half = min(center - left, right - center)
        return center - half - 6, center + half + 6
    gutters = [b[0] - a[1] for a, b in itertools.pairwise(style.columns)]
    pad = min([18.0, *(0.45 * g for g in gutters if g > 0)])
    return left - pad, right + pad


def _grow(
    view: _View, band: tuple[float, float], caption: _Caption, *, upward: bool, nested: bool = False
) -> _Side | None:
    """The caption and what lies beyond it on one side, up to body text; None if nothing does."""
    style, raster = view.style, view.raster
    x0, x1 = view.px_x(band[0]), view.px_x(band[1])
    nearest = _nearest_blocker(view, band, caption, upward=upward)
    near = view.px_y(caption.top if upward else caption.bottom)
    step = -1 if upward else 1
    boxed_in = False
    if nearest is None:
        edge = view.px_y(
            style.top + 0.6 * style.body if upward else style.bottom - 0.6 * style.body
        )
    else:
        edge = view.px_y(_inner_edge(view, nearest, upward=upward))
        boxed_in = not nested and _holds_its_float_here(view, nearest, upward=upward)
        if boxed_in:  # the two floats share the space between their captions
            edge = _widest_gap(raster, x0, x1, near, edge, step)
        else:
            edge = _past_residue(raster, x0, x1, edge, -step, limit=_px(0.5 * style.body))
    start = _past_residue(raster, x0, x1, near, step, limit=_px(0.5 * style.body))
    # A float never holds a blank band several lines tall: past one is something else.
    edge = _end_at_wide_gap(raster, x0, x1, start, edge, step, _px(3.5 * style.body))
    if _ink_rows(raster, x0, x1, *sorted((near, edge))) < _px(0.4 * style.body):
        return None
    far = view.px_y(caption.bottom if upward else caption.top)
    box = _ink_box(raster, x0, x1, *sorted((edge, far)))
    if box is None:
        return None
    return _Side(box, boxed_in, _blank_rows(raster, x0, x1, start, step))


def _nearest_blocker(
    view: _View, band: tuple[float, float], caption: _Caption, *, upward: bool
) -> _Run | None:
    in_band = [r for r in view.runs if r.right > band[0] and r.left < band[1]]
    if upward:
        above = [r for r in in_band if r.bottom > caption.top - 1 and _blocks(r, view, in_band)]
        return min(above, key=lambda r: r.bottom, default=None)
    below = [r for r in in_band if r.top < caption.bottom + 1 and _blocks(r, view, in_band)]
    return max(below, key=lambda r: r.top, default=None)


def _inner_edge(view: _View, run: _Run, *, upward: bool) -> float:
    """Where a blocking run ends on our side: a caption above runs on through its later lines."""
    found = _caption_strength(run.text) if upward else None
    if found:
        return _caption_block(view.runs, run, *found).bottom
    return run.bottom if upward else run.top


def _holds_its_float_here(view: _View, run: _Run, *, upward: bool) -> bool:
    """Whether a neighboring caption has nothing on its far side, so its float lies toward us."""
    found = _caption_strength(run.text)
    if not found:
        return False
    other = _caption_block(view.runs, run, *found)
    return _grow(view, _band(view, other), other, upward=upward, nested=True) is None


def _px(points: float) -> int:
    return round(points * _ANALYSIS_SCALE)


def _blocks(run: _Run, view: _View, neighbors: list[_Run]) -> bool:
    """Whether a run is body text, a heading or another caption: where a float must end."""
    if _ends_float(run.text):
        return True
    style, body = view.style, view.style.body
    if run.size < 0.92 * body or _inside_graphic(run, view.graphics):
        return False
    column = next((c for c in style.columns if c[0] - 0.6 * body <= run.left < c[1]), None)
    if column is None:
        return False
    at_left = abs(run.left - column[0]) <= 0.6 * body
    if at_left and (
        run.size >= 1.08 * body or _HEADING.match(run.text) or _titled(run, neighbors, body)
    ):
        return True
    if not _body_size(run, body):
        return False
    if run.right >= column[1] - 0.6 * body and run.left <= column[0] + 2.5 * body:
        return True  # a justified line of a paragraph
    return at_left and any(
        other is not run
        and _body_size(other, body)
        and abs(other.left - column[0]) <= 2.5 * body
        and 0.8 * body <= abs(other.middle - run.middle) <= 1.7 * body
        and not _inside_graphic(other, view.graphics)
        for other in neighbors
    )


def _titled(run: _Run, neighbors: list[_Run], body: float) -> bool:
    """Whether a run is a lone section number ("C.1") with its title further along the line."""
    return bool(_SECTION_NUMBER.fullmatch(run.text)) and any(
        0 < other.left - run.right < 3 * body
        and abs(other.middle - run.middle) < 0.3 * body
        and other.size >= 0.7 * body  # small capitals are often set in a smaller font
        for other in neighbors
    )


def _inside_graphic(run: _Run, graphics: list[tuple[float, float, float, float]]) -> bool:
    x, y = (run.left + run.right) / 2, run.middle
    return any(
        b[2] - b[0] > 8
        and b[3] - b[1] > 8
        and b[0] - 2 <= x <= b[2] + 2
        and b[1] - 2 <= y <= b[3] + 2
        for b in graphics
    )


def _ends_float(text: str) -> bool:
    return bool(_caption_strength(text) or _OTHER_CAPTION.match(text))


def _widest_gap(raster: _Raster, x0: int, x1: int, near: int, far: int, step: int) -> int:
    """The middle of the widest blank stretch between two rows: where two floats part."""
    best, best_length, start = far, 0, None
    for y in range(near, far, step):
        if raster.blank(y, x0, x1):
            start = y if start is None else start
            if abs(y - start) + 1 > best_length:
                best, best_length = (start + y) // 2, abs(y - start) + 1
        else:
            start = None
    return best


def _end_at_wide_gap(
    raster: _Raster, x0: int, x1: int, start: int, end: int, step: int, widest: int
) -> int:
    """The row where content first gives way to a blank band of `widest` rows, else end."""
    seen_ink, blank_from = False, None
    for y in range(start, end, step):
        if not raster.blank(y, x0, x1):
            seen_ink, blank_from = True, None
        elif seen_ink:
            blank_from = y if blank_from is None else blank_from
            if abs(y - blank_from) + 1 >= widest:
                return blank_from
    return end


def _past_residue(raster: _Raster, x0: int, x1: int, y: int, step: int, limit: int) -> int:
    """Step off the edge of a blocking line: skip its last inked rows onto blank paper."""
    for _ in range(limit):
        if not 0 <= y < raster.height or raster.blank(y, x0, x1):
            break
        y += step
    return y


def _blank_rows(raster: _Raster, x0: int, x1: int, y: int, step: int) -> int:
    """How many blank rows follow row y in one direction."""
    count = 0
    while 0 <= y < raster.height and raster.blank(y, x0, x1):
        count, y = count + 1, y + step
    return count


def _ink_rows(raster: _Raster, x0: int, x1: int, y0: int, y1: int) -> int:
    return sum(1 for y in range(max(0, y0), min(raster.height, y1)) if not raster.blank(y, x0, x1))


def _ink_box(
    raster: _Raster, x0: int, x1: int, y0: int, y1: int
) -> tuple[int, int, int, int] | None:
    rows = [
        (y, span)
        for y in range(max(0, y0), min(raster.height, y1))
        if (span := raster.span(y, x0, x1))
    ]
    if not rows:
        return None
    return (
        min(span[0] for _, span in rows),
        rows[0][0],
        max(span[1] for _, span in rows),
        rows[-1][0] + 1,
    )
