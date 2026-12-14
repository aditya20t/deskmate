"""Runs chats on the learner's own Codex, through its app server.

Codex keeps the sign-in. The tutor gets no shell and none of the learner's own Codex plugins or
MCP servers: it reads, searches and changes the study folder only through the app's tools, under
the same rules as with Claude Code, and every change waits for the learner's approval. Anything
Codex asks to run or change on its own is declined.

With no shell, Codex can't read the study folder's AGENTS.md itself, so the app passes it on.
Codex still adds the learner's own ~/.codex/AGENTS.md, as in every Codex session.
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import tomllib
from collections import deque
from contextlib import suppress
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_agent_sdk import SdkMcpTool

from . import file_tools, tutor_tools
from .config import Config
from .files import StudyFileError, read_text

if TYPE_CHECKING:
    from .chats import Chat
    from .tutor import Turn, _Setup

# Codex's own tools and add-ons a tutor must not have: a shell, the learner's apps and plugins,
# computer and browser control, sub-agents, image making.
_OFF = (
    "shell_tool",
    "unified_exec",
    "apps",
    "plugins",
    "browser_use",
    "computer_use",
    "in_app_browser",
    "goals",
    "hooks",
    "memories",
    "multi_agent",
    "image_generation",
    "view_image",
    "sleep_tool",
    "tool_suggest",
    "skill_search",
)
_SETTINGS = {
    "web_search": '"live"',
    "sandbox_mode": '"read-only"',
    "approval_policy": '"on-request"',
}
# The study folder's teaching rules, whichever app they were written for, and as much of them
# as Codex itself would read.
_RULES = ("AGENTS.md", "CLAUDE.md")
_RULES_LIMIT = 32 * 1024
# What Codex may ask the app to approve, and the answer each always gets.
_DECLINE = {
    "item/commandExecution/requestApproval": {"decision": "decline"},
    "item/fileChange/requestApproval": {"decision": "decline"},
    "execCommandApproval": {"decision": "denied"},
    "applyPatchApproval": {"decision": "denied"},
    "item/tool/requestUserInput": {"answers": {}},
    "mcpServer/elicitation/request": {"action": "decline"},
}
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_STREAM_LIMIT = 64 * 1024 * 1024  # one message can carry a whole tool result


class CodexError(Exception):
    """Codex refused a request or stopped. The message says why."""

    def __init__(self, message: str, kind: str = "") -> None:
        super().__init__(message)
        self.kind = kind


def home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def has_thread(thread_id: str) -> bool:
    """Whether Codex still keeps this thread, so a chat can carry on in it."""
    if not thread_id or not re.fullmatch(r"[0-9a-f-]+", thread_id):
        return False
    return bool(glob.glob(str(home() / "sessions" / "*" / "*" / "*" / f"*{thread_id}.jsonl")))


def folder_rules(folder: Path) -> str:
    """The study folder's own teaching rules, as a section for the tutor's instructions."""
    for name in _RULES:
        try:
            text = read_text(folder / name).strip()
        except (StudyFileError, OSError):
            continue
        if text:
            return f"\nThe study folder's {name}, with its teaching rules:\n{text[:_RULES_LIMIT]}\n"
    return ""


def command_line(executable: str) -> list[str]:
    """The app server, with everything a tutor must not have turned off."""
    args = [executable, "app-server"]
    for feature in _OFF:
        args += ["-c", f"features.{feature}=false"]
    for key, value in _SETTINGS.items():
        args += ["-c", f"{key}={value}"]
    for name in _own_servers():
        key = name if _BARE_KEY.match(name) else json.dumps(name)
        args += ["-c", f"mcp_servers.{key}.enabled=false"]
    return args


def _own_servers() -> list[str]:
    """The MCP servers in the learner's own Codex settings. Only their names are read."""
    try:
        with (home() / "config.toml").open("rb") as handle:
            servers = tomllib.load(handle).get("mcp_servers", {})
    except (OSError, tomllib.TOMLDecodeError):
        return []
    return sorted(servers) if isinstance(servers, dict) else []


class CodexConnection:
    """One chat's open Codex thread. Its tools act on whichever reply is running."""

    def __init__(self, setup: _Setup) -> None:
        self.setup = setup
        self.turn: Turn | None = None
        self.closer: asyncio.TimerHandle | None = None
        self.thread = ""
        self._process: asyncio.subprocess.Process | None = None
        self._tasks: list[asyncio.Task[None]] = []
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next = 0
        self._turn_id = ""
        self._finished: asyncio.Future[dict[str, Any]] | None = None
        self._texts: dict[str, dict[str, Any]] = {}
        self._error = ""
        self._log: deque[str] = deque(maxlen=20)
        self._tools: dict[str, SdkMcpTool[Any]] = {}
        self._serving: set[asyncio.Task[None]] = set()

    @property
    def ready(self) -> bool:
        return self._process is not None and self._process.returncode is None

    def current(self) -> Turn:
        if self.turn is None:
            raise RuntimeError("No reply is running.")
        return self.turn

    async def open(self, executable: str, config: Config, chat: Chat, resume: str | None) -> bool:
        """Start Codex and the chat's thread: the one it had, if Codex still keeps it. Returns
        False when that thread is gone, so the reply has to bring the chat back in itself."""
        self._process = await asyncio.create_subprocess_exec(
            *command_line(executable),
            cwd=config.folder,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=_STREAM_LIMIT,
        )
        self._tasks = [asyncio.create_task(self._read()), asyncio.create_task(self._drain())]
        self._tools = {spec.name: spec for spec in tutor_tools.specs(self.current, chat.kind)}
        await self._request(
            "initialize",
            {
                "clientInfo": {"name": "deskmate", "title": "Deskmate", "version": _version()},
                "capabilities": {"experimentalApi": True},
            },
        )
        await self._send({"method": "initialized"})
        thread = {
            "cwd": str(config.folder),
            "model": config.tutor.codex_model,
            "baseInstructions": self.setup.prompt + folder_rules(config.folder),
            "sandbox": "read-only",
            "approvalPolicy": "on-request",
        }
        if resume:
            with suppress(CodexError):
                result = await self._request("thread/resume", {"threadId": resume, **thread})
                self.thread = result["thread"]["id"]
                return True
        tools = [
            *file_tools.SPECS,
            *(
                {
                    "type": "function",
                    "name": spec.name,
                    "description": spec.description,
                    "inputSchema": spec.input_schema,
                }
                for spec in self._tools.values()
            ),
        ]
        result = await self._request(
            "thread/start", {**thread, "environments": [], "dynamicTools": tools}
        )
        self.thread = result["thread"]["id"]
        return not resume

    async def run(self, turn: Turn, prompt: str) -> None:
        """Send one message and show the reply until it ends."""
        turn.chat.session = self.thread
        self._error, self._texts = "", {}
        self._finished = _future()
        started = await self._request(
            "turn/start",
            {"threadId": self.thread, "input": [{"type": "text", "text": prompt}]},
        )
        self._turn_id = started["turn"]["id"]
        ended = await self._finished
        if ended.get("status") == "failed" and not turn.stopping:
            error = ended.get("error") or {}
            turn.error_kind = _kind(error.get("codexErrorInfo"))
            turn.fail(error.get("message") or self._error)

    async def interrupt(self) -> None:
        if self.thread and self._turn_id:
            await self._request(
                "turn/interrupt", {"threadId": self.thread, "turnId": self._turn_id}
            )

    async def close(self) -> None:
        if self.closer:
            self.closer.cancel()
        process, self._process = self._process, None
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        for task in self._tasks:
            task.cancel()
        self._stopped("Codex was closed.")

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        self._next += 1
        answer: asyncio.Future[Any] = _future()
        self._pending[self._next] = answer
        await self._send({"id": self._next, "method": method, "params": params})
        return await answer

    async def _send(self, message: dict[str, Any]) -> None:
        process = self._process
        if process is None or process.stdin is None or process.returncode is not None:
            raise CodexError(self._why_stopped())
        process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        await process.stdin.drain()

    async def _read(self) -> None:
        process = self._process
        assert process is not None and process.stdout is not None
        try:
            while line := await process.stdout.readline():
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if "method" not in message:
                    self._answered(message)
                elif "id" in message:
                    task = asyncio.create_task(self._serve(message))
                    self._serving.add(task)
                    task.add_done_callback(self._serving.discard)
                else:
                    self._notified(message["method"], message.get("params") or {})
        finally:
            self._stopped(self._why_stopped())

    async def _drain(self) -> None:
        process = self._process
        assert process is not None and process.stderr is not None
        while line := await process.stderr.readline():
            self._log.append(line.decode(errors="replace").strip())

    def _answered(self, message: dict[str, Any]) -> None:
        answer = self._pending.pop(message.get("id", -1), None)
        if answer is None or answer.done():
            return
        if "error" in message:
            answer.set_exception(CodexError(str(message["error"].get("message", "Codex refused."))))
        else:
            answer.set_result(message.get("result"))

    def _notified(self, method: str, params: dict[str, Any]) -> None:
        turn = self.turn
        if method == "turn/completed":
            if self._finished and not self._finished.done():
                self._finished.set_result(params.get("turn") or {})
            return
        if method == "error" and not params.get("willRetry"):
            self._error = str((params.get("error") or {}).get("message", ""))
        if turn is None:
            return
        item = params.get("item") or {}
        if method == "item/started" and item.get("type") == "agentMessage":
            part = {"kind": "text", "text": ""}
            self._texts[item["id"]] = part
            turn.show(part)
        elif method == "item/agentMessage/delta":
            part = self._texts.get(params.get("itemId", ""))
            if part is None:
                part = self._texts[params.get("itemId", "")] = {"kind": "text", "text": ""}
                turn.show(part)
            part["text"] += params.get("delta", "")
            turn.changed()
        elif method == "item/completed" and item.get("type") == "agentMessage":
            part = self._texts.pop(item["id"], None)
            if part is None:
                turn.settle(item.get("text", ""))
            else:
                part["text"] = item.get("text") or part["text"]
                turn.changed()
        elif method == "item/completed" and item.get("type") == "webSearch":
            query = item.get("query") or (item.get("action") or {}).get("query") or ""
            if query:
                turn.step("WebSearch", {"query": query})

    async def _serve(self, message: dict[str, Any]) -> None:
        """Answer a request from Codex: run one of the app's tools, or decline."""
        method, params = message["method"], message.get("params") or {}
        try:
            if method == "item/tool/call":
                result: dict[str, Any] = await self._tool(params)
            elif method in _DECLINE:
                result = _DECLINE[method]
            else:
                await self._send(
                    {"id": message["id"], "error": {"code": -32601, "message": "Not available."}}
                )
                return
            await self._send({"id": message["id"], "result": result})
        except CodexError:
            pass  # Codex has stopped, so there is no one to answer.

    async def _tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name, values = str(params.get("tool", "")), params.get("arguments") or {}
        turn = self.turn
        if turn is None or not isinstance(values, dict):
            return _result("No reply is running.", False)
        if name in file_tools.NAMES:
            turn.step(name, values)
            content, worked = await file_tools.call(turn, name, values)
            return {"contentItems": content, "success": worked}
        spec = self._tools.get(name)
        if spec is None:
            return _result(f"There is no tool called {name}.", False)
        turn.step(tutor_tools.PREFIX + name, values)
        try:
            output = await spec.handler(values)
        except Exception as exc:
            return _result(f"That didn't work: {exc}", False)
        return {
            "contentItems": [_content(block) for block in output.get("content", [])],
            "success": not output.get("is_error"),
        }

    def _stopped(self, why: str) -> None:
        for answer in self._pending.values():
            if not answer.done():
                answer.set_exception(CodexError(why))
        self._pending.clear()
        if self._finished and not self._finished.done():
            self._finished.set_exception(CodexError(why))

    def _why_stopped(self) -> str:
        last = next((line for line in reversed(self._log) if line), "")
        return f"Codex stopped: {last}" if last else "Codex stopped without an answer."


def _future() -> asyncio.Future[Any]:
    """A future whose error is reported by whoever waits for it, or by no one, when Codex
    stopped before anyone did."""
    future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    future.add_done_callback(lambda done: done.cancelled() or done.exception())
    return future


def _content(block: dict[str, Any]) -> dict[str, str]:
    if block.get("type") == "image":
        image = f"data:{block.get('mimeType', 'image/png')};base64,{block.get('data', '')}"
        return {"type": "inputImage", "imageUrl": image}
    return {"type": "inputText", "text": str(block.get("text", ""))}


def _result(text: str, worked: bool) -> dict[str, Any]:
    return {"contentItems": [{"type": "inputText", "text": text}], "success": worked}


def _kind(info: object) -> str:
    """Codex's error kind, in the words the tutor uses for Claude Code's."""
    if info == "unauthorized":
        return "authentication_failed"
    if info in {"usageLimitExceeded", "rateLimitExceeded"}:
        return "rate_limit"
    return ""


def _version() -> str:
    try:
        return metadata.version("deskmate")
    except metadata.PackageNotFoundError:
        return "0"
