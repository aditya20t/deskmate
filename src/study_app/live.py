"""Live updates for open pages (server-sent events), which end at once when the app stops.

A page keeps its live stream open as long as it is open, and the server waits for open
requests before it stops. Without this, pressing Ctrl+C with a page open would wait, then cut
the stream off with an error. Pages reconnect to the next run on their own.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress

from fastapi.responses import StreamingResponse


class Streams:
    """The app's open live streams."""

    def __init__(self) -> None:
        self.stopped = False
        # Each stream's own event and loop, so stop() can be called from a signal handler.
        self._open: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()

    def respond(self, items: AsyncIterator[str]) -> StreamingResponse:
        return StreamingResponse(self._until_stopped(items), media_type="text/event-stream")

    def stop(self) -> None:
        """End every open stream, and any opened from now on. Safe from any thread."""
        self.stopped = True
        for loop, event in list(self._open):
            with suppress(RuntimeError):  # that loop has already closed
                loop.call_soon_threadsafe(event.set)

    async def _until_stopped(self, items: AsyncIterator[str]) -> AsyncIterator[str]:
        event = asyncio.Event()
        entry = (asyncio.get_running_loop(), event)
        self._open.add(entry)
        if self.stopped:
            event.set()
        stopping = asyncio.ensure_future(event.wait())
        step: asyncio.Future[str] | None = None  # the item being waited for, if any
        try:
            while not event.is_set():
                step = asyncio.ensure_future(items.__anext__())
                await asyncio.wait({step, stopping}, return_when=asyncio.FIRST_COMPLETED)
                if event.is_set():
                    return
                try:
                    item = step.result()
                except StopAsyncIteration:
                    return
                step = None
                yield item
        finally:
            # Stopping, or the page went away mid-wait: the wait for the next item must end
            # before the items can be closed, or closing them fails as "already running".
            self._open.discard(entry)
            stopping.cancel()
            if step is not None and not step.done():
                step.cancel()
                with suppress(asyncio.CancelledError, StopAsyncIteration):
                    await step
            aclose = getattr(items, "aclose", None)
            if aclose is not None:
                await aclose()
