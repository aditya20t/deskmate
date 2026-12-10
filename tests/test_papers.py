from __future__ import annotations

import io
import json
import struct
import threading
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

import pytest

from study_app import papers
from study_app.papers import PaperError

# Test PDFs --------------------------------------------------------------------------------------

_FONTS = {"F1": "Helvetica", "F2": "Courier", "F3": "Helvetica-Bold"}
_COLUMN = 78  # characters of 10pt Courier that fill a 468pt column


def _pdf(pages: list[str], *, info: dict[str, str] | None = None, locked: bool = False) -> bytes:
    """A minimal PDF with one content stream per letter-size page."""
    objects: list[bytes] = [b"", b""]  # the catalog and page tree, filled in below

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    fonts = " ".join(
        f"/{name} {add(f'<< /Type /Font /Subtype /Type1 /BaseFont /{base} >>'.encode())} 0 R"
        for name, base in _FONTS.items()
    )
    kids = []
    for content in pages:
        data = content.encode("latin-1")
        stream = add(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
        kids.append(
            add(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << {fonts} >> >> /Contents {stream} 0 R >>".encode()
            )
        )
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = (
        f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] "
        f"/Count {len(kids)} >>".encode()
    )
    trailer = "/Root 1 0 R"
    if info:
        fields = " ".join(f"/{key} ({_escape(value)})" for key, value in info.items())
        trailer += f" /Info {add(f'<< {fields} >>'.encode())} 0 R"
    if locked:
        # Any owner and user keys will do: no empty password opens them.
        handler = f"<< /Filter /Standard /V 1 /R 2 /O <{'ab' * 32}> /U <{'cd' * 32}> /P -4 >>"
        trailer += f" /Encrypt {add(handler.encode())} 0 R /ID [<{'00' * 16}> <{'00' * 16}>]"
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} {trailer} >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _text(x: float, y: float, text: str, *, font: str = "F1", size: float = 9) -> str:
    return f"BT /{font} {size} Tf {x} {y} Td ({_escape(text)}) Tj ET\n"


def _body(y: float, words: str, *, x: float = 72, width: int = _COLUMN) -> str:
    """A justified body line: 10pt Courier padded with filler to the column's width."""
    line = words
    while len(line) < width:
        line += " and so on"
    return _text(x, y, line[: width - 1] + ".", font="F2", size=10)


def _paragraph(top: float, count: int, *, x: float = 72, width: int = _COLUMN) -> str:
    return "".join(
        _body(top - 12 * i, f"Line {i + 1} of a paragraph", x=x, width=width) for i in range(count)
    )


# Page 1: a figure with its caption below it, then a table with its caption above it.
_PAGE_ONE = (
    _text(150, 730, "Boxes and Tables: A Test Paper", font="F3", size=16)
    + _text(72, 700, "Abstract", font="F3", size=10)
    + _body(684, "We draw a box and a table so that a program can find them")
    + _paragraph(672, 2)
    + _text(72, 636, "1 Introduction", font="F3", size=10)
    + _body(620, "Figure 1 shows a box that stands in for a chart in a real paper")
    + _paragraph(608, 2)
    + "206 440 200 130 re S\n236 460 40 80 re f\n"
    + _text(300, 500, "accuracy", size=7)
    + _text(214, 420, "Figure 1: A box that stands in for a chart.")
    + _paragraph(396, 3)
    + _text(222, 348, "Table 1: Scores of three made-up models.")
    + "200 340 m 412 340 l S\n200 322 m 412 322 l S\n200 280 m 412 280 l S\n"
    + _text(210, 328, "Model")
    + _text(360, 328, "Score")
    + _text(210, 310, "Alpha")
    + _text(360, 310, "0.91")
    + _text(210, 298, "Beta")
    + _text(360, 298, "0.84")
    + _text(210, 286, "Gamma")
    + _text(360, 286, "0.77")
    + _paragraph(256, 13)
)
# Page 2: a figure whose caption sits above it.
_PAGE_TWO = (
    _paragraph(720, 5)
    + _text(218, 648, "Figure 2: A caption set above its picture.")
    + "206 500 200 130 re S\n"
    + _paragraph(470, 30)
)
# Page 3: a black block taller than the distance a crop edge may snap.
_PAGE_THREE = "100 100 412 600 re f\n"

_PAPER = _pdf(
    [_PAGE_ONE, _PAGE_TWO, _PAGE_THREE],
    info={"Author": "Ada Lovelace and Alan Turing"},
)

# Two columns, with a figure in the right one beside a full left column.
_TWO_COLUMNS = _pdf(
    [
        _paragraph(720, 52, width=37)
        + _paragraph(720, 10, x=318, width=37)
        + "340 430 180 150 re S\n"
        + _text(318, 410, "Figure 1: A box in the right column, set beside a")
        + _text(318, 399, "full column of text on the left of the page.")
        + _paragraph(380, 24, x=318, width=37)
    ]
)

# A page tree that points at a page object the file does not have.
_MISSING_PAGE = _pdf([_PAGE_THREE]).replace(b"/Kids [7 0 R]", b"/Kids [9 0 R]")

_LINE_TOP = 1 - 690.5 / 792  # just above the first abstract line
_LINE_MIDDLE = 1 - 687 / 792


# Web samples ------------------------------------------------------------------------------------

_ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <title type="html">ArXiv Query: id_list=2401.12345</title>
  <entry>
    <id>http://arxiv.org/abs/2401.12345v2</id>
    <updated>2024-02-01T10:00:00Z</updated>
    <published>2024-01-22T18:59:59Z</published>
    <title>Boxes and Tables:
      Finding Figures in Papers</title>
    <summary>  We draw a box
  and a table.
</summary>
    <author><name>Ada Lovelace</name></author>
    <author><name>Alan  Turing</name></author>
    <arxiv:comment>Accepted at ACL 2024 (main). 9 pages, 4 figures</arxiv:comment>
    <link href="http://arxiv.org/abs/2401.12345v2" rel="alternate" type="text/html"/>
    <arxiv:primary_category term="cs.CL" scheme="http://arxiv.org/schemas/atom"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/hep-th/9901001v1</id>
    <published>1999-01-04T00:00:00Z</published>
    <title>An Old Paper</title>
    <summary>Strings.</summary>
    <author><name>Someone</name></author>
    <arxiv:journal_ref>Phys. Rev.  D 60 (1999)</arxiv:journal_ref>
  </entry>
</feed>
"""
_ATOM_ERROR = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/api/errors#incorrect_id_format_for_1234</id>
    <title>Error</title>
    <summary>incorrect id format for 1234</summary>
  </entry>
</feed>
"""
_OPENREVIEW_V2 = json.dumps(
    {
        "notes": [
            {
                "id": "YicbFdNTTy",
                "content": {
                    "title": {"value": "An Image is Worth 16x16 Words"},
                    "authors": {"value": ["Alexey Dosovitskiy", "Lucas Beyer"]},
                    "abstract": {"value": "While the Transformer\n architecture..."},
                    "venue": {"value": "ICLR 2021 Oral"},
                },
                "cdate": 1601308800000,
                "pdate": 1610409600000,
            }
        ]
    }
).encode()
_OPENREVIEW_V1 = json.dumps(
    {
        "notes": [
            {
                "id": "YicbFdNTTy",
                "content": {
                    "title": "An Image is Worth 16x16 Words",
                    "authors": ["Alexey Dosovitskiy"],
                    "abstract": "While the Transformer architecture...",
                },
                "cdate": 1601308800000,
            }
        ]
    }
).encode()
_DAILY = json.dumps(
    [
        {
            "paper": {
                "id": "2612.15175",
                "title": "vMF-CLIP",
                "summary": "Concentrations\nthrough norms.",
                "authors": [{"name": "A. Author", "hidden": False}, {"_id": "no name"}],
                "publishedAt": "2026-12-08T10:00:00.000Z",
                "upvotes": 5,
            }
        },
        {"paper": {"id": "not-an-arxiv-id", "title": "Skipped", "upvotes": 99}},
        {
            "paper": {
                "id": "2612.15402",
                "title": "MAPP",
                "summary": "Alignment.",
                "authors": [],
                "publishedAt": "2026-12-09T10:00:00.000Z",
                "upvotes": 42,
            }
        },
        "junk",
    ]
).encode()


# Fixtures ---------------------------------------------------------------------------------------


class _Web:
    """Stands in for papers._http_get: answers by URL prefix and records every call."""

    def __init__(self) -> None:
        self.routes: dict[str, bytes | Exception] = {}
        self.calls: list[str] = []

    def get(self, url: str, *, max_bytes: int = papers._MAX_API_BYTES) -> bytes:
        self.calls.append(url)
        for prefix, answer in self.routes.items():
            if url.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                if len(answer) > max_bytes:
                    raise PaperError("too large")
                return answer
        raise PaperError(f"offline in tests: {url}")

    def query(self, index: int = -1) -> dict[str, str]:
        return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.calls[index]).query))


class _NoNetwork:
    def open(self, request, timeout):
        raise AssertionError(f"a test reached the network: {request.full_url}")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(papers, "_OPENER", _NoNetwork())
    monkeypatch.setattr(papers, "_ARXIV_THROTTLE", papers._Throttle(0))


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> _Web:
    fake = _Web()
    monkeypatch.setattr(papers, "_http_get", fake.get)
    return fake


@pytest.fixture
def library(tmp_path: Path) -> Path:
    return tmp_path / "papers"


@pytest.fixture
def paper(library: Path) -> str:
    return papers.add_paper(library, upload=_PAPER, filename="boxes.pdf")["slug"]


def _png(data: bytes) -> tuple[int, int, list[bytes]]:
    """Width, height and pixel rows of a PNG written by papers (8-bit, filter 0)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height, _, color_type = struct.unpack(">IIBB", data[16:26])
    channels = 3 if color_type == 2 else 1
    body, chunks = b"", data[8:]
    while chunks:
        (length,) = struct.unpack(">I", chunks[:4])
        if chunks[4:8] == b"IDAT":
            body += chunks[8 : 8 + length]
        chunks = chunks[12 + length :]
    raw = zlib.decompress(body)
    stride = 1 + width * channels
    rows = [raw[y * stride + 1 : (y + 1) * stride] for y in range(height)]
    assert all(raw[y * stride] == 0 for y in range(height))
    return width, height, rows


def _blank(row: bytes) -> bool:
    return min(row) >= 0xF0


# Links ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "kind", "paper_id"),
    [
        ("https://arxiv.org/abs/2401.12345", "arxiv", "2401.12345"),
        ("https://arxiv.org/abs/2401.12345v2", "arxiv", "2401.12345v2"),
        ("http://arxiv.org/pdf/2401.12345v3.pdf", "arxiv", "2401.12345v3"),
        ("https://arxiv.org/pdf/2401.12345", "arxiv", "2401.12345"),
        ("https://arxiv.org/html/2401.12345v1", "arxiv", "2401.12345v1"),
        ("https://arxiv.org/html/2401.12345v1/", "arxiv", "2401.12345v1"),
        ("https://www.arxiv.org/abs/2401.12345?context=cs.CL#S2", "arxiv", "2401.12345"),
        ("https://export.arxiv.org/abs/1706.03762", "arxiv", "1706.03762"),
        ("arxiv.org/abs/1706.03762", "arxiv", "1706.03762"),
        ("https://arxiv.org/abs/0704.0001", "arxiv", "0704.0001"),
        ("https://arxiv.org/abs/hep-th/9901001", "arxiv", "hep-th/9901001"),
        ("https://arxiv.org/pdf/math.GT/0309136v1", "arxiv", "math.GT/0309136v1"),
        ("2401.12345", "arxiv", "2401.12345"),
        ("arXiv:2401.12345v2", "arxiv", "2401.12345v2"),
        ("  <https://arxiv.org/abs/2401.12345>  ", "arxiv", "2401.12345"),
        ("hep-th/9901001", "arxiv", "hep-th/9901001"),
        ("https://openreview.net/forum?id=YicbFdNTTy", "openreview", "YicbFdNTTy"),
        ("https://openreview.net/pdf?id=YicbFdNTTy", "openreview", "YicbFdNTTy"),
        (
            "https://openreview.net/forum?id=Ab_c-1&noteId=xyz&referrer=%5BAuthor%20Console%5D",
            "openreview",
            "Ab_c-1",
        ),
        ("openreview.net/forum?id=YicbFdNTTy", "openreview", "YicbFdNTTy"),
        ("https://www.openreview.net/pdf/?id=YicbFdNTTy", "openreview", "YicbFdNTTy"),
        ("https://example.org/papers/boxes.pdf", "pdf", ""),
        ("HTTP://Example.org/download?file=7", "pdf", ""),
    ],
)
def test_resolve_link_shapes(source: str, kind: str, paper_id: str) -> None:
    ref = papers.resolve(source)
    assert (ref["kind"], ref["id"]) == (kind, paper_id)
    if kind == "arxiv":
        assert ref["pageUrl"] == f"https://arxiv.org/abs/{paper_id}"
        assert ref["pdfUrl"] == f"https://arxiv.org/pdf/{paper_id}"
    if kind == "openreview":
        assert ref["pageUrl"] == f"https://openreview.net/forum?id={paper_id}"
        assert ref["pdfUrl"] == f"https://openreview.net/pdf?id={paper_id}"


def test_resolve_keeps_a_pdf_link_without_its_fragment() -> None:
    ref = papers.resolve("https://example.org/papers/boxes.pdf?v=2#page=3")
    assert ref["pdfUrl"] == ref["pageUrl"] == "https://example.org/papers/boxes.pdf?v=2"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("", "doesn't look like a paper link"),
        ("attention is all you need", "doesn't look like a paper link"),
        ("ftp://example.org/boxes.pdf", "doesn't look like a paper link"),
        ("file:///etc/passwd", "doesn't look like a paper link"),
        ("javascript:alert(1)", "doesn't look like a paper link"),
        ("https://exa mple.org/boxes.pdf", "doesn't look like a paper link"),
        ("2401.123", "doesn't look like a paper link"),
        ("https://arxiv.org/list/cs.CL/recent", "arXiv link doesn't point to a paper"),
        ("https://arxiv.org/abs/", "arXiv link doesn't point to a paper"),
        ("https://arxiv.org/abs/2401.12345/../../etc", "arXiv link doesn't point to a paper"),
        ("https://openreview.net/group?id=ICLR.cc", "OpenReview link doesn't point"),
        ("https://openreview.net/forum", "OpenReview link doesn't point"),
        ("https://openreview.net/forum?id=../../x", "id Study App doesn't recognize"),
    ],
)
def test_resolve_refuses_what_is_not_a_paper(source: str, message: str) -> None:
    with pytest.raises(PaperError, match=message):
        papers.resolve(source)


# Metadata ---------------------------------------------------------------------------------------


def test_arxiv_feed_entries() -> None:
    first, second = papers._parse_arxiv_feed(_ATOM)
    assert first == {
        "id": "2401.12345v2",
        "title": "Boxes and Tables: Finding Figures in Papers",
        "authors": ["Ada Lovelace", "Alan Turing"],
        "published": "2024-01-22",
        "summary": "We draw a box and a table.",
        "venue": "ACL 2024",
    }
    assert second["id"] == "hep-th/9901001v1"
    assert second["venue"] == "Phys. Rev. D 60 (1999)"


def test_arxiv_feed_skips_error_entries_and_refuses_garbage() -> None:
    assert papers._parse_arxiv_feed(_ATOM_ERROR) == []
    with pytest.raises(PaperError, match="arXiv sent an answer Study App could not read"):
        papers._parse_arxiv_feed(b"<html>rate limited")


def test_openreview_notes_both_api_versions() -> None:
    assert papers._parse_openreview(_OPENREVIEW_V2, "YicbFdNTTy") == {
        "title": "An Image is Worth 16x16 Words",
        "authors": ["Alexey Dosovitskiy", "Lucas Beyer"],
        "abstract": "While the Transformer architecture...",
        "venue": "ICLR 2021 Oral",
        "published": "2021-01-12",
    }
    v1 = papers._parse_openreview(_OPENREVIEW_V1, "YicbFdNTTy")
    assert (v1["authors"], v1["venue"], v1["published"]) == (
        ["Alexey Dosovitskiy"],
        "",
        "2020-09-28",
    )
    assert papers._parse_openreview(_OPENREVIEW_V2, "SomeOtherId") == {}


# Search -----------------------------------------------------------------------------------------


def test_a_busy_arxiv_is_left_alone_for_a_minute(
    web: _Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [100.0]
    monkeypatch.setattr(papers.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(papers, "_ARXIV_THROTTLE", papers._Throttle(0, backoff=60))
    web.routes[papers._ARXIV_API] = PaperError(papers._status_message("arXiv", 429), status=429)
    for _ in range(3):
        with pytest.raises(PaperError, match="too many requests"):
            papers.search("attention")
    assert len(web.calls) == 1  # the later two never reached arXiv
    clock[0] += 61
    web.routes[papers._ARXIV_API] = _ATOM
    assert papers.search("attention")
    assert len(web.calls) == 2


def test_other_arxiv_failures_do_not_pause_it(web: _Web) -> None:
    web.routes[papers._ARXIV_API] = PaperError("nothing there", status=404)
    for _ in range(2):
        with pytest.raises(PaperError):
            papers.search("attention")
    assert len(web.calls) == 2


@pytest.mark.parametrize(
    ("query", "clause"),
    [
        ("RAG calibration and provenance", "all:rag AND all:calibration AND all:provenance"),
        (
            "robustness under distribution shift",
            "all:robustness AND all:distribution AND all:shift",
        ),
        ("and or not", "all:not"),
        ("the of", "all:the AND all:of"),  # all filler: keep what was typed
    ],
)
def test_search_leaves_out_filler_words(query: str, clause: str) -> None:
    assert papers._search_clause(query) == clause


def test_search_needs_every_word_and_ranks_by_relevance(web: _Web) -> None:
    web.routes[papers._ARXIV_API] = _ATOM
    results = papers.search("Retrieval-augmented generation, calibration", limit=5)
    assert len(web.calls) == 1
    assert web.query() == {
        "search_query": "all:retrieval AND all:augmented AND all:generation AND all:calibration",
        "start": "0",
        "max_results": "5",
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    assert results[0] == {
        "id": "2401.12345",
        "title": "Boxes and Tables: Finding Figures in Papers",
        "authors": ["Ada Lovelace", "Alan Turing"],
        "published": "2024-01-22",
        "summary": "We draw a box and a table.",
        "pageUrl": "https://arxiv.org/abs/2401.12345",
        "pdfUrl": "https://arxiv.org/pdf/2401.12345",
    }
    assert results[1]["id"] == "hep-th/9901001"


def test_search_recent_ors_several_queries_in_one_request(web: _Web) -> None:
    web.routes[papers._ARXIV_API] = _ATOM
    papers.search(["speech translation", "  ", "OR and", "calibration"], limit=500, recent=True)
    assert len(web.calls) == 1
    query = web.query()
    assert query["search_query"] == (
        "(all:speech AND all:translation) OR (all:or AND all:and) OR (all:calibration)"
    )
    assert (query["sortBy"], query["sortOrder"], query["max_results"]) == (
        "submittedDate",
        "descending",
        "100",
    )


@pytest.mark.parametrize("query", ["", "  ...  ", [], ["", "?"]])
def test_search_without_words(web: _Web, query: str | list[str]) -> None:
    with pytest.raises(PaperError, match="Type a few words"):
        papers.search(query)
    assert web.calls == []


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_arxiv_calls_wait_three_seconds_apart(web: _Web, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(papers, "time", clock)
    monkeypatch.setattr(papers, "_ARXIV_THROTTLE", papers._Throttle(papers._ARXIV_INTERVAL))
    web.routes[papers._ARXIV_API] = _ATOM
    papers.search("boxes")
    clock.now += 1
    papers.search("tables", recent=True)
    assert clock.sleeps == [pytest.approx(2.0)]
    clock.now += 10
    papers.search("figures")
    assert len(clock.sleeps) == 1
    assert len(web.calls) == 3


def test_trending_most_upvoted_first(web: _Web) -> None:
    web.routes[papers._HF_DAILY] = _DAILY
    results = papers.trending(limit=20)
    assert [r["id"] for r in results] == ["2612.15402", "2612.15175"]
    assert results[1] == {
        "id": "2612.15175",
        "title": "vMF-CLIP",
        "authors": ["A. Author"],
        "published": "2026-12-08",
        "summary": "Concentrations through norms.",
        "pageUrl": "https://arxiv.org/abs/2612.15175",
        "pdfUrl": "https://arxiv.org/pdf/2612.15175",
        "upvotes": 5,
    }
    assert [r["id"] for r in papers.trending(limit=1)] == ["2612.15402"]


def test_trending_unreadable_answer(web: _Web) -> None:
    web.routes[papers._HF_DAILY] = b'{"error": "maintenance"}'
    with pytest.raises(PaperError, match="Hugging Face sent an answer"):
        papers.trending()


# Adding papers ----------------------------------------------------------------------------------


def test_add_from_arxiv_link(web: _Web, library: Path) -> None:
    web.routes["https://export.arxiv.org/api/query?id_list=2401.12345"] = _ATOM
    web.routes["https://arxiv.org/pdf/2401.12345"] = _PAPER
    meta = papers.add_paper(library, "https://arxiv.org/abs/2401.12345")
    assert meta["slug"] == "arxiv-2401.12345"
    assert {k: meta[k] for k in ("kind", "id", "title", "authors", "published", "venue")} == {
        "kind": "arxiv",
        "id": "2401.12345",
        "title": "Boxes and Tables: Finding Figures in Papers",
        "authors": ["Ada Lovelace", "Alan Turing"],
        "published": "2024-01-22",
        "venue": "ACL 2024",
    }
    assert meta["abstract"] == "We draw a box and a table."
    assert meta["pageUrl"] == "https://arxiv.org/abs/2401.12345"
    assert meta["pdfUrl"] == "https://arxiv.org/pdf/2401.12345"
    assert meta["pages"] == 3
    assert meta["figures"] == [
        {"label": "Figure 1", "page": 1, "caption": "A box that stands in for a chart."},
        {"label": "Figure 2", "page": 2, "caption": "A caption set above its picture."},
        {"label": "Table 1", "page": 1, "caption": "Scores of three made-up models."},
    ]
    added = datetime.fromisoformat(meta["added"])
    assert added.tzinfo is not None and added.microsecond == 0
    folder = library / "arxiv-2401.12345"
    assert sorted(p.name for p in folder.iterdir()) == ["meta.json", "paper.md", "paper.pdf"]
    assert (folder / "paper.pdf").read_bytes() == _PAPER
    assert json.loads((folder / "meta.json").read_text()) == meta
    assert papers.get_paper(library, "arxiv-2401.12345") == meta


def test_paper_text_for_the_tutor(web: _Web, library: Path) -> None:
    web.routes["https://export.arxiv.org/api/query"] = _ATOM
    web.routes["https://arxiv.org/pdf/"] = _PAPER
    papers.add_paper(library, "2401.12345")
    text = (library / "arxiv-2401.12345" / "paper.md").read_text()
    assert text.startswith(
        "# Boxes and Tables: Finding Figures in Papers\n"
        "- Authors: Ada Lovelace, Alan Turing\n"
        "- Published: 2024-01-22\n"
        "- Venue: ACL 2024\n"
        "- Link: https://arxiv.org/abs/2401.12345\n\n"
        "## Abstract\n\nWe draw a box and a table.\n\n## Page 1\n\n"
    )
    assert text.index("## Page 1") < text.index("1 Introduction") < text.index("## Page 2")
    assert "\n## Page 3\n\n(no text on this page)\n" in text
    assert text.endswith(
        "## Figures and tables\n\n"
        "- Figure 1 (page 1): A box that stands in for a chart.\n"
        "- Figure 2 (page 2): A caption set above its picture.\n"
        "- Table 1 (page 1): Scores of three made-up models.\n"
    )


def test_readding_a_paper_downloads_nothing(web: _Web, library: Path) -> None:
    web.routes["https://export.arxiv.org/api/query"] = _ATOM
    web.routes["https://arxiv.org/pdf/"] = _PAPER
    first = papers.add_paper(library, "https://arxiv.org/abs/2401.12345")
    calls = len(web.calls)
    for again in ("arXiv:2401.12345", "https://arxiv.org/pdf/2401.12345.pdf"):
        assert papers.add_paper(library, again) == first
    assert len(web.calls) == calls
    assert papers.add_paper(library, "2401.12345v2")["slug"] == "arxiv-2401.12345v2"


def test_add_keeps_going_when_arxiv_details_fail(web: _Web, library: Path) -> None:
    web.routes["https://export.arxiv.org/api/query"] = PaperError("arXiv is down")
    web.routes["https://arxiv.org/pdf/"] = _PAPER
    meta = papers.add_paper(library, "2401.12345")
    assert meta["title"] == "Boxes and Tables: A Test Paper"  # the largest text on page 1
    assert meta["authors"] == ["Ada Lovelace", "Alan Turing"]  # the PDF's own metadata
    assert meta["abstract"].startswith("We draw a box and a table so that a program")
    assert (meta["published"], meta["venue"]) == ("", "")


def test_add_from_openreview(web: _Web, library: Path) -> None:
    web.routes["https://api2.openreview.net/notes?id=YicbFdNTTy"] = _OPENREVIEW_V2
    web.routes["https://openreview.net/pdf?id=YicbFdNTTy"] = _PAPER
    meta = papers.add_paper(library, "https://openreview.net/forum?id=YicbFdNTTy&noteId=x")
    assert meta["slug"] == "openreview-YicbFdNTTy"
    assert (meta["title"], meta["venue"], meta["published"]) == (
        "An Image is Worth 16x16 Words",
        "ICLR 2021 Oral",
        "2021-01-12",
    )
    assert meta["pageUrl"] == "https://openreview.net/forum?id=YicbFdNTTy"


def test_openreview_falls_back_to_the_older_api(web: _Web, library: Path) -> None:
    web.routes["https://api2.openreview.net/"] = PaperError("OpenReview is down")
    web.routes["https://api.openreview.net/notes?id=YicbFdNTTy"] = _OPENREVIEW_V1
    web.routes["https://openreview.net/pdf?id=YicbFdNTTy"] = _PAPER
    meta = papers.add_paper(library, "https://openreview.net/pdf?id=YicbFdNTTy")
    assert (meta["title"], meta["authors"]) == (
        "An Image is Worth 16x16 Words",
        ["Alexey Dosovitskiy"],
    )


def test_add_from_pdf_link(web: _Web, library: Path) -> None:
    web.routes["https://example.org/boxes.pdf"] = _PAPER
    web.routes["https://mirror.example.org/copy.pdf"] = _PAPER
    meta = papers.add_paper(library, "https://example.org/boxes.pdf#page=2")
    assert meta["slug"] == f"pdf-{papers._digest(_PAPER)}"
    assert meta["id"] == papers._digest(_PAPER)
    assert meta["pdfUrl"] == meta["pageUrl"] == "https://example.org/boxes.pdf"
    assert meta["title"] == "Boxes and Tables: A Test Paper"
    assert papers.add_paper(library, "https://example.org/boxes.pdf") == meta
    assert web.calls == ["https://example.org/boxes.pdf"]
    # The same file from elsewhere, or uploaded, is still the same paper.
    assert papers.add_paper(library, "https://mirror.example.org/copy.pdf") == meta
    assert papers.add_paper(library, upload=_PAPER) == meta
    assert len(papers.list_papers(library)) == 1


def _refused(site: str) -> PaperError:
    return PaperError(papers._status_message(site, 403), status=403)


def test_a_refused_download_says_where_a_browser_can_get_it(web: _Web, library: Path) -> None:
    # OpenReview now asks for a browser check, so its API and its PDFs refuse Study App.
    web.routes["https://api2.openreview.net/"] = _refused("OpenReview")
    web.routes["https://api.openreview.net/"] = _refused("OpenReview")
    web.routes["https://openreview.net/pdf?id=YicbFdNTTy"] = _refused("OpenReview")
    with pytest.raises(PaperError, match="Open the PDF in your browser") as caught:
        papers.add_paper(library, "https://openreview.net/forum?id=YicbFdNTTy")
    assert caught.value.save_from == "https://openreview.net/pdf?id=YicbFdNTTy"
    assert papers.list_papers(library) == []


def test_a_web_page_instead_of_a_pdf_can_be_saved_from_a_browser(web: _Web, library: Path) -> None:
    web.routes["https://example.org/paper.pdf"] = b"<html>Checking your browser</html>"
    with pytest.raises(PaperError, match="didn't lead to a PDF") as caught:
        papers.add_paper(library, "https://example.org/paper.pdf")
    assert caught.value.save_from == "https://example.org/paper.pdf"


def test_other_failures_offer_no_browser_copy(web: _Web, library: Path) -> None:
    web.routes["https://example.org/gone.pdf"] = PaperError("gone", status=404)
    with pytest.raises(PaperError) as caught:
        papers.add_paper(library, "https://example.org/gone.pdf")
    assert caught.value.save_from == ""


def test_an_upload_saved_from_a_link_keeps_the_link(web: _Web, library: Path) -> None:
    web.routes["https://api2.openreview.net/"] = _refused("OpenReview")
    web.routes["https://api.openreview.net/"] = _refused("OpenReview")
    link = "https://openreview.net/forum?id=YicbFdNTTy"
    meta = papers.add_paper(library, link, upload=_PAPER, filename="vit.pdf")
    assert (meta["slug"], meta["kind"], meta["id"]) == (
        "openreview-YicbFdNTTy",
        "openreview",
        "YicbFdNTTy",
    )
    assert meta["pageUrl"] == link
    assert meta["title"] == "Boxes and Tables: A Test Paper"  # from the PDF, as the API refused
    calls = len(web.calls)
    assert papers.add_paper(library, link) == meta  # the link now finds it, with no download
    assert len(web.calls) == calls


def test_an_upload_saved_from_a_pdf_link_is_found_by_that_link(web: _Web, library: Path) -> None:
    meta = papers.add_paper(library, "https://example.org/paper.pdf", upload=_PAPER)
    assert meta["slug"] == f"pdf-{papers._digest(_PAPER)}"
    assert meta["pdfUrl"] == "https://example.org/paper.pdf"
    assert papers.add_paper(library, "https://example.org/paper.pdf") == meta
    assert web.calls == []


@pytest.mark.parametrize(
    ("printed", "shown"),
    [
        (
            "AN IMAGE IS WORTH 16X16 WORDS: TRANSFORMERS FOR IMAGE RECOGNITION AT SCALE",
            "An Image Is Worth 16x16 Words: Transformers for Image Recognition at Scale",
        ),
        ("SELF-ATTENTION WITH RELATIVE POSITION", "Self-Attention with Relative Position"),
        ("THE (SURPRISING) POWER OF GPT-4", "The (Surprising) Power of GPT-4"),
        ("Attention Is All You Need", "Attention Is All You Need"),  # already readable
        ("BERT", "Bert"),
        ("1234", "1234"),
    ],
)
def test_all_capital_titles_become_title_case(printed: str, shown: str) -> None:
    assert papers._unshout(printed) == shown


def test_add_from_upload(library: Path) -> None:
    data = _pdf([_PAGE_ONE], info={"Title": "Boxes, Tables (and More)", "Author": "Ada; Alan"})
    meta = papers.add_paper(library, upload=data, filename="boxes.pdf")
    assert meta["slug"] == f"pdf-{papers._digest(data)}"
    assert (meta["kind"], meta["pdfUrl"], meta["pageUrl"]) == ("pdf", "", "")
    assert (meta["title"], meta["authors"]) == ("Boxes, Tables (and More)", ["Ada", "Alan"])
    assert papers.add_paper(library, upload=data) == meta


def test_upload_title_falls_back_to_the_file_name(library: Path) -> None:
    pictures = _pdf([_PAGE_THREE], info={"Title": "Microsoft Word - draft7.docx"})
    meta = papers.add_paper(library, upload=pictures, filename="my_great-paper.pdf")
    assert meta["title"] == "my great-paper"
    assert (meta["abstract"], meta["authors"], meta["figures"]) == ("", [], [])
    other = papers.add_paper(library, upload=_pdf([_PAGE_THREE, _PAGE_THREE]))
    assert other["title"] == "Untitled paper"


def test_adds_at_the_same_time_write_one_paper(library: Path) -> None:
    results: list[dict] = []

    def add() -> None:
        results.append(papers.add_paper(library, upload=_PAPER))

    threads = [threading.Thread(target=add) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({r["added"] for r in results}) == 1
    assert [p.name for p in library.iterdir()] == [results[0]["slug"]]
    assert sorted(p.name for p in (library / results[0]["slug"]).iterdir()) == [
        "meta.json",
        "paper.md",
        "paper.pdf",
    ]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "Paste a link or upload a PDF"),
        ({"source": "not a link", "upload": _PAPER}, "doesn't look like"),
        ({"upload": b"<html>hello</html>"}, "That file is not a PDF"),
        ({"upload": b""}, "That file is not a PDF"),
        ({"upload": b"%PDF-1.4\nnot really\n%%EOF"}, "could not be opened; it may be damaged"),
        ({"upload": _pdf([_PAGE_ONE], locked=True)}, "locked with a password"),
        ({"upload": _pdf([])}, "could not be opened; it may be damaged"),
        ({"upload": _MISSING_PAGE}, "Part of this PDF is damaged"),
    ],
)
def test_add_refuses_bad_input(library: Path, kwargs: dict, message: str) -> None:
    with pytest.raises(PaperError, match=message):
        papers.add_paper(library, **kwargs)
    assert papers.list_papers(library) == []


def test_a_damaged_pdf_after_a_locked_one_is_not_called_locked(library: Path) -> None:
    for data, message in [
        (_pdf([_PAGE_ONE], locked=True), "locked with a password"),
        (_pdf([]), "could not be opened"),
    ]:
        with pytest.raises(PaperError, match=message):
            papers.add_paper(library, upload=data)


def test_link_that_is_not_a_pdf(web: _Web, library: Path) -> None:
    web.routes["https://example.org/"] = b"<!doctype html><title>Paper</title>"
    with pytest.raises(PaperError, match="That link didn't lead to a PDF file"):
        papers.add_paper(library, "https://example.org/paper")


def test_too_large(monkeypatch: pytest.MonkeyPatch, library: Path) -> None:
    monkeypatch.setattr(papers, "MAX_PDF_BYTES", 100)
    with pytest.raises(PaperError, match="larger than 60 MB"):
        papers.add_paper(library, upload=_PAPER)


def test_unsaveable_library(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    with pytest.raises(PaperError, match="Could not save the paper"):
        papers.add_paper(blocked, upload=_PAPER)


# The web ----------------------------------------------------------------------------------------


class _Response(io.BytesIO):
    def __init__(self, body: bytes, length: int | None = None) -> None:
        super().__init__(body)
        self.headers = {} if length is None else {"Content-Length": str(length)}


class _Opener:
    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.requests: list[urllib.request.Request] = []

    def open(self, request: urllib.request.Request, timeout: float) -> object:
        self.requests.append(request)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://arxiv.org/pdf/1", code, "error", {}, None)  # type: ignore[arg-type]


def test_http_get_sends_a_generic_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    opener = _Opener(_Response(b"hello"))
    monkeypatch.setattr(papers, "_OPENER", opener)
    assert papers._http_get("https://example.org/a") == b"hello"
    assert opener.requests[0].get_header("User-agent") == "study-app"


@pytest.mark.parametrize(
    ("outcome", "message"),
    [
        (_http_error(404), "arXiv has nothing at that address \\(error 404\\)"),
        (_http_error(403), "would not let Study App download this .* upload it here"),
        (_http_error(429), "too many requests right now"),
        (_http_error(503), "arXiv is having trouble right now \\(error 503\\)"),
        (_http_error(418), "refused the request \\(error 418\\)"),
        (urllib.error.URLError(ConnectionRefusedError(61, "refused")), "Could not reach arXiv"),
        (urllib.error.URLError(TimeoutError()), "arXiv took too long"),
        (TimeoutError(), "arXiv took too long"),
        (ConnectionResetError(), "The connection to arXiv broke off"),
    ],
)
def test_http_failures_become_plain_messages(
    monkeypatch: pytest.MonkeyPatch, outcome: BaseException, message: str
) -> None:
    monkeypatch.setattr(papers, "_OPENER", _Opener(outcome))
    with pytest.raises(PaperError, match=message) as caught:
        papers._http_get("https://arxiv.org/pdf/1")
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    assert caught.value.status == getattr(outcome, "code", 0)


def test_download_size_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(papers, "_OPENER", _Opener(_Response(b"x" * 10, length=10**9)))
    with pytest.raises(PaperError, match="larger than 60 MB"):
        papers._http_get("https://example.org/a.pdf", max_bytes=papers.MAX_PDF_BYTES)
    # A server that sends no length is cut off while streaming.
    monkeypatch.setattr(papers, "_OPENER", _Opener(_Response(b"x" * 200_000)))
    with pytest.raises(PaperError, match="far more data than expected"):
        papers._http_get("https://example.org/a.json", max_bytes=100_000)


def test_only_web_addresses() -> None:
    with pytest.raises(PaperError, match="doesn't look like a paper link"):
        papers._http_get("file:///etc/passwd")
    handler = papers._WebOnlyRedirects()
    request = urllib.request.Request("https://example.org/a.pdf")
    with pytest.raises(PaperError, match="tried to send Study App to a non-web address"):
        handler.redirect_request(request, None, 302, "Found", {}, "file:///etc/passwd")
    moved = handler.redirect_request(request, None, 301, "Moved", {}, "https://example.com/b.pdf")
    assert moved.full_url == "https://example.com/b.pdf"


def test_download_errors_reach_the_learner(web: _Web, library: Path) -> None:
    web.routes["https://arxiv.org/"] = PaperError("arXiv has nothing at that address")
    with pytest.raises(PaperError, match="arXiv has nothing at that address"):
        papers.add_paper(library, "https://arxiv.org/abs/2401.12345")
    assert papers.list_papers(library) == []


# Library ----------------------------------------------------------------------------------------


def test_list_newest_first_and_skip_damaged(library: Path) -> None:
    older = papers.add_paper(library, upload=_PAPER)
    newer = papers.add_paper(library, upload=_TWO_COLUMNS)
    meta_path = library / older["slug"] / "meta.json"
    meta_path.write_text(json.dumps({**older, "added": "2020-01-01T09:00:00+00:00"}))
    assert [p["slug"] for p in papers.list_papers(library)] == [newer["slug"], older["slug"]]
    (library / "stray.txt").write_text("not a paper")
    (library / "half-added").mkdir()
    (library / "broken").mkdir()
    (library / "broken" / "meta.json").write_text("{not json")
    (library / newer["slug"] / "paper.pdf").unlink()
    assert [p["slug"] for p in papers.list_papers(library)] == [older["slug"]]
    assert papers.list_papers(library / "missing") == []


@pytest.mark.parametrize(
    "slug", ["", ".", "..", "../papers", "a/b", "a\\b", ".pages", "a..b", "-x", "x" * 101, None, 7]
)
def test_slugs_cannot_leave_the_library(library: Path, paper: str, slug: object) -> None:
    (library.parent / "meta.json").write_text(json.dumps({"slug": slug}))
    assert papers.get_paper(library, slug) is None  # type: ignore[arg-type]
    with pytest.raises(PaperError, match="not in your library"):
        papers.render_page(library, slug, 1)  # type: ignore[arg-type]


def test_a_paper_whose_meta_names_another_slug(library: Path, paper: str) -> None:
    (library / "copy").mkdir()
    for name in ("meta.json", "paper.pdf"):
        (library / "copy" / name).write_bytes((library / paper / name).read_bytes())
    assert papers.get_paper(library, "copy") is None


# Pages and crops --------------------------------------------------------------------------------


def test_render_page(library: Path, paper: str) -> None:
    png = papers.render_page(library, paper, 1)
    assert _png(png)[:2] == (1224, 1584)
    assert (library / paper / ".pages" / "page-1-2x.png").read_bytes() == png
    assert papers.render_page(library, paper, 1) == png
    assert _png(papers.render_page(library, paper, 3, scale=1))[:2] == (612, 792)
    assert _png(papers.render_page(library, paper, 2, scale=100))[:2] == (2448, 3168)


@pytest.mark.parametrize(
    ("page", "message"),
    [
        (0, "numbered from 1"),
        (-1, "numbered from 1"),
        ("1", "numbered from 1"),
        ("../../meta", "numbered from 1"),
        (True, "numbered from 1"),
        (1.0, "numbered from 1"),
        (4, "This paper has 3 pages, so there is no page 4"),
    ],
)
def test_render_page_numbers(library: Path, paper: str, page: object, message: str) -> None:
    with pytest.raises(PaperError, match=message):
        papers.render_page(library, paper, page)  # type: ignore[arg-type]
    with pytest.raises(PaperError, match=message):
        papers.crop(library, paper, page, 0.1, 0.2)  # type: ignore[arg-type]


def test_crop_on_blank_rows_keeps_the_band(library: Path, paper: str) -> None:
    # 0.125 and 23/128 of the page fall on blank paper above and below the abstract.
    width, height, rows = _png(papers.crop(library, paper, 1, 0.125, 23 / 128, 0.25, 0.75))
    margin = papers._CROP_MARGIN
    assert (width, height) == (612 + 2 * margin, 87 + 2 * margin)
    assert any(not _blank(row) for row in rows)


def test_crop_starting_mid_line_grows_to_the_blank_row(library: Path, paper: str) -> None:
    margin = papers._CROP_MARGIN
    _, cut, _ = _png(papers.crop(library, paper, 1, _LINE_TOP, 0.25))
    _, grown, rows = _png(papers.crop(library, paper, 1, _LINE_MIDDLE, 0.25))
    asked = round(0.25 * 1584) - int(_LINE_MIDDLE * 1584)
    assert grown - 2 * margin > asked
    assert grown == cut  # it grew to just where the line begins
    assert _blank(rows[margin]) and not _blank(rows[margin + 3])
    # The bottom edge grows down the same way.
    _, down, rows = _png(papers.crop(library, paper, 1, 0.05, _LINE_MIDDLE))
    assert down - 2 * margin > int(_LINE_MIDDLE * 1584) - int(0.05 * 1584)
    assert _blank(rows[-margin - 1]) and not _blank(rows[-margin - 4])


def test_crop_snapping_is_capped(library: Path, paper: str) -> None:
    reach = round(papers._SNAP_LIMIT * 1584)
    _, height, rows = _png(papers.crop(library, paper, 3, 0.5, 0.6))
    asked = round(0.6 * 1584) - int(0.5 * 1584)
    assert height == asked + 2 * reach + 2 * papers._CROP_MARGIN
    assert not _blank(rows[papers._CROP_MARGIN])


@pytest.mark.parametrize(
    ("top", "bottom", "left", "right"),
    [(0.5, 0.5, 0, 1), (0.6, 0.5, 0, 1), (-0.1, 0.5, 0, 1), (0, 1.2, 0, 1), (0, 1, 0.7, 0.2)],
)
def test_crop_refuses_empty_bands(
    library: Path, paper: str, top: float, bottom: float, left: float, right: float
) -> None:
    with pytest.raises(PaperError, match="empty or off the page"):
        papers.crop(library, paper, 1, top, bottom, left, right)


# Figures ----------------------------------------------------------------------------------------


def _fraction(y: float) -> float:
    return 1 - y / 792


def test_figure_above_its_caption(library: Path, paper: str) -> None:
    box = papers.figure(library, paper, "Figure 1")
    assert box["page"] == 1
    assert box["caption"] == "A box that stands in for a chart."
    assert box["top"] == pytest.approx(_fraction(570.5), abs=0.003)  # the box's top edge
    assert box["bottom"] == pytest.approx(_fraction(418), abs=0.005)  # the caption's last line
    assert box["left"] == pytest.approx(205.5 / 612, abs=0.003)
    assert box["right"] == pytest.approx(406.5 / 612, abs=0.003)


def test_table_below_its_caption(library: Path, paper: str) -> None:
    box = papers.figure(library, paper, "Table 1")
    assert box["page"] == 1
    assert box["caption"] == "Scores of three made-up models."
    assert box["top"] == pytest.approx(_fraction(355), abs=0.005)  # the caption's first line
    assert box["bottom"] == pytest.approx(_fraction(279.5), abs=0.003)  # the bottom rule
    assert box["left"] == pytest.approx(199.5 / 612, abs=0.003)
    assert box["right"] == pytest.approx(412.5 / 612, abs=0.003)


def test_figure_below_its_caption(library: Path, paper: str) -> None:
    box = papers.figure(library, paper, "fig. 2")
    assert box["page"] == 2
    assert box["top"] == pytest.approx(_fraction(655), abs=0.005)
    assert box["bottom"] == pytest.approx(_fraction(499.5), abs=0.003)


def test_figure_in_one_of_two_columns(library: Path) -> None:
    slug = papers.add_paper(library, upload=_TWO_COLUMNS)["slug"]
    box = papers.figure(library, slug, "Figure 1")
    assert box["caption"] == (
        "A box in the right column, set beside a full column of text on the left of the page."
    )
    assert box["left"] == pytest.approx(318 / 612, abs=0.005)  # the caption's left edge
    assert box["right"] <= 541 / 612
    assert box["top"] == pytest.approx(_fraction(580.5), abs=0.003)
    assert box["bottom"] == pytest.approx(_fraction(397), abs=0.005)


def test_figure_region_crops_whole(library: Path, paper: str) -> None:
    box = papers.figure(library, paper, "Table 1")
    width, height, _ = _png(
        papers.crop(
            library, paper, box["page"], box["top"], box["bottom"], box["left"], box["right"]
        )
    )
    margin = papers._CROP_MARGIN
    # The box hugs the ink, so the crop only steps out to the blank rows beside it.
    assert width - 2 * margin == pytest.approx((box["right"] - box["left"]) * 1224, abs=2)
    assert 0 <= height - 2 * margin - (box["bottom"] - box["top"]) * 1584 <= 4


@pytest.mark.parametrize(
    "label", ["Figure 1", "figure 1", "Fig. 1", "FIG 1", "Figure I", " fig.1 "]
)
def test_figure_label_spellings(library: Path, paper: str, label: str) -> None:
    assert papers.figure(library, paper, label)["page"] == 1


@pytest.mark.parametrize(
    ("label", "message"),
    [
        ("Figure 9", "Could not find Figure 9 in this paper"),
        ("Table 2", "Could not find Table 2 in this paper"),
        ("the box", 'Ask for a figure or table by its label, like "Figure 2"'),
        ("", "Ask for a figure or table by its label"),
    ],
)
def test_figure_not_found(library: Path, paper: str, label: str, message: str) -> None:
    with pytest.raises(PaperError, match=message):
        papers.figure(library, paper, label)


# Text -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("exam\x02ple of hyphen\x02ation", "example of hyphenation"),
        ("GPT\x024 and Llama\x02Guard", "GPT-4 and Llama-Guard"),
        ("e\ufb03cient \ufb02ow\r\nnext line  \r\n", "efficient flow\nnext line"),
        ("a\x00b\x07c", "abc"),
    ],
)
def test_clean_text(raw: str, clean: str) -> None:
    assert papers._clean_text(raw) == clean


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("Figure 2: A chart.", ("Figure 2", 3)),
        ("Fig. 3 | Results", ("Figure 3", 3)),
        ("TABLE IV", ("Table 4", 2)),
        ("Table A.2 \u2013 Extra results", ("Table A.2", 2)),
        ("Figure B3: Appendix plot.", ("Figure B3", 3)),
        ("Figure 5. Errors by length.", ("Figure 5", 1)),
        ("Figure 5 shows the errors.", None),
        ("Tables are hard.", None),
    ],
)
def test_caption_lines(line: str, found: tuple[str, int] | None) -> None:
    assert papers._caption_strength(line) == found
