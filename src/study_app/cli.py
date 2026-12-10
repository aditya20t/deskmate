"""The ``study-app`` command."""

from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from contextlib import suppress
from pathlib import Path
from types import FrameType

import uvicorn

from .config import ConfigError, load_config
from .live import Streams
from .server import STATIC, create_app
from .workspace import remember, remembered, set_up

HOST = "127.0.0.1"
DEFAULT_PORT = 8321


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="study-app", description="Open your study desk in the browser."
    )
    parser.add_argument(
        "folder",
        nargs="?",
        type=Path,
        help="your study folder (default: the one opened last time); a new folder gets a sample",
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = parser.parse_args()

    folder = args.folder.expanduser().resolve() if args.folder else remembered()
    if folder is None:
        sys.exit("study-app: choose your study folder, for example: study-app ~/study")
    if folder.exists() and not folder.is_dir():
        sys.exit(f"study-app: {folder} is a file, not a folder.")
    for path in set_up(folder):
        print(f"Created {path}")
    try:
        load_config(folder)
    except ConfigError as exc:
        sys.exit(f"study-app: {exc}")
    if not (STATIC / "index.html").is_file():
        sys.exit(
            "study-app: the web page is not built. Run: cd web && npm install && npm run build"
        )
    if _port_in_use(args.port):
        sys.exit(f"study-app: port {args.port} is busy. Try: study-app --port {args.port + 1}")
    remember(folder)

    url = f"http://{HOST}:{args.port}"
    print(f"Study App is running at {url} for {folder} (press Ctrl+C to stop)", flush=True)
    if not args.no_open:
        threading.Timer(0.8, webbrowser.open, [url]).start()
    app = create_app(folder)
    config = uvicorn.Config(
        app, host=HOST, port=args.port, log_level="warning", timeout_graceful_shutdown=2
    )
    with suppress(KeyboardInterrupt):  # Ctrl+C is the way to stop; it needs no traceback
        _Server(config, app.state.streams).run()


class _Server(uvicorn.Server):
    """Ends the pages' live streams as soon as it is asked to stop.

    Otherwise Ctrl+C with a page open waits for the stream, then cuts it off with an error.
    """

    def __init__(self, config: uvicorn.Config, streams: Streams) -> None:
        super().__init__(config)
        self.streams = streams

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        self.streams.stop()
        super().handle_exit(sig, frame)


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        return probe.connect_ex((HOST, port)) == 0
