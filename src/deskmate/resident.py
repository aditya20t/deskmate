"""A model kept in memory while it is in use, and let go once it hasn't been used for a while, so
the app gives the memory back between interviews and study sessions."""

from __future__ import annotations

import gc
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Generic, TypeVar

Model = TypeVar("Model")


class Resident(Generic[Model]):
    """Loads the model on first use and lets it go after ``idle`` seconds without one. Uses run
    one at a time: the models are heavy enough that two at once would only be slower."""

    def __init__(self, load: Callable[[], Model], idle: float) -> None:
        self._load = load
        self._idle = idle
        self._lock = threading.Lock()
        self._model: Model | None = None
        self._used = 0.0
        self._timer: threading.Timer | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @contextmanager
    def use(self) -> Iterator[Model]:
        with self._lock:
            if self._model is None:
                self._model = self._load()
            try:
                yield self._model
            finally:
                self._used = time.monotonic()
                self._schedule()

    def release(self) -> None:
        with self._lock:
            self._drop()

    def _schedule(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(self._idle, self._release_if_idle)
        self._timer.daemon = True  # never keeps the app from quitting
        self._timer.start()

    def _release_if_idle(self) -> None:
        with self._lock:
            if time.monotonic() - self._used >= self._idle:
                self._drop()

    def _drop(self) -> None:
        if self._model is not None:
            self._model = None
            gc.collect()
