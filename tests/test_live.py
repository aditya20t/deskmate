"""Live streams end at once when the app stops, so Ctrl+C never waits on an open page."""

import asyncio
import threading
from collections.abc import AsyncIterator

import pytest

from study_app.live import Streams


async def _forever(closed: list[str]) -> AsyncIterator[str]:
    try:
        while True:
            yield "data: tick\n\n"
            await asyncio.sleep(3600)  # like a page waiting for the next change
    finally:
        closed.append("closed")


async def _read(response) -> list[str]:
    return [chunk async for chunk in response.body_iterator]


async def test_stop_ends_an_open_stream_at_once():
    streams = Streams()
    closed: list[str] = []
    reading = asyncio.ensure_future(_read(streams.respond(_forever(closed))))
    await asyncio.sleep(0.05)
    assert not reading.done()
    # Ctrl+C arrives on the main thread's signal handler, not as a task of this loop.
    threading.Thread(target=streams.stop).start()
    assert await asyncio.wait_for(reading, 2) == ["data: tick\n\n"]
    assert closed == ["closed"]


async def test_a_stream_opened_while_stopping_ends_at_once():
    streams = Streams()
    streams.stop()
    closed: list[str] = []
    assert await asyncio.wait_for(_read(streams.respond(_forever(closed))), 2) == []
    assert closed == []  # it never started, so there was nothing to close


async def test_a_stream_that_finishes_passes_everything_on():
    async def three() -> AsyncIterator[str]:
        for n in range(3):
            yield f"data: {n}\n\n"

    assert await _read(Streams().respond(three())) == [f"data: {n}\n\n" for n in range(3)]


async def test_a_page_that_goes_away_mid_wait_closes_its_stream_cleanly():
    streams = Streams()
    closed: list[str] = []
    body = streams.respond(_forever(closed)).body_iterator
    assert await body.__anext__() == "data: tick\n\n"
    waiting = asyncio.ensure_future(body.__anext__())
    await asyncio.sleep(0.05)
    waiting.cancel()  # what the server does when the page closes or moves on
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert closed == ["closed"]
