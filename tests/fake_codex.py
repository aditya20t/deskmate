"""A stand-in for `codex`, for tests: its app server and `exec`, run from a script.

The script is a JSON file named by FAKE_CODEX_SCRIPT: a list of turns, each a list of steps.
Every message the app sends, and every answer it gives, is logged to FAKE_CODEX_LOG.
"""

import json
import os
import sys
from pathlib import Path

LOG = Path(os.environ["FAKE_CODEX_LOG"])


def log(entry: dict) -> None:
    with LOG.open("a") as handle:
        handle.write(json.dumps(entry) + "\n")


def send(message: dict) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def receive() -> dict:
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    message = json.loads(line)
    log({"from": "app", **message})
    return message


def notify(method: str, params: dict) -> None:
    send({"method": method, "params": params})


def ask(method: str, params: dict) -> dict:
    """Send a request to the app and wait for its answer, serving nothing else meanwhile."""
    ask.next += 1
    send({"id": f"s{ask.next}", "method": method, "params": params})
    while True:
        message = receive()
        if message.get("id") == f"s{ask.next}":
            return message


ask.next = 0


def run_turn(steps: list[dict], thread: str, number: int) -> None:
    turn = f"turn-{number}"
    status, error = "completed", None
    for step in steps:
        if "say" in step:
            item = f"msg-{number}-{len(step['say'])}"
            notify("item/started", {"item": {"type": "agentMessage", "id": item, "text": ""}})
            for word in step["say"].split(" "):
                notify("item/agentMessage/delta", {"itemId": item, "delta": word + " "})
            notify(
                "item/completed",
                {"item": {"type": "agentMessage", "id": item, "text": step["say"]}},
            )
        elif "tool" in step:
            params = {"threadId": thread, "turnId": turn, "callId": "c", "tool": step["tool"]}
            ask("item/tool/call", params | {"arguments": step.get("args", {})})
        elif "request" in step:
            ask(step["request"], step.get("params", {}))
        elif "search" in step:
            item = {"type": "webSearch", "id": "w", "query": step["search"]}
            notify("item/completed", {"item": item})
        elif "fail" in step:
            status, error = "failed", step["fail"]
        elif "wait_for_interrupt" in step:
            while receive().get("method") != "turn/interrupt":
                pass
            status = "interrupted"
    notify(
        "turn/completed",
        {"threadId": thread, "turn": {"id": turn, "status": status, "error": error}},
    )


def sent_before(method: str) -> int:
    """How many times the app sent this, counting every app server so far."""
    lines = LOG.read_text().splitlines()
    return sum(1 for line in lines if json.loads(line).get("method") == method) - 1


def app_server() -> None:
    script = json.loads(Path(os.environ["FAKE_CODEX_SCRIPT"]).read_text())
    log({"from": "command", "args": sys.argv[1:], "cwd": os.getcwd()})
    thread = ""
    while True:
        message = receive()
        method, number = message.get("method"), message.get("id")
        if method == "thread/start":
            thread = f"aaaa-{sent_before('thread/start')}"
            send({"id": number, "result": {"thread": {"id": thread}}})
        elif method == "thread/resume":
            known = message["params"]["threadId"] in script.get("threads", [])
            if known:
                thread = message["params"]["threadId"]
                send({"id": number, "result": {"thread": {"id": thread}}})
            else:
                send({"id": number, "error": {"code": -32600, "message": "no such thread"}})
        elif method == "turn/start":
            index = sent_before("turn/start")
            send({"id": number, "result": {"turn": {"id": f"turn-{index}"}}})
            run_turn(script["turns"][index] if index < len(script["turns"]) else [], thread, index)
        elif number is not None:
            send({"id": number, "result": {}})


def exec_once() -> None:
    """`codex exec`: write the scripted answer where -o says."""
    args = sys.argv[1:]
    log({"from": "command", "args": args, "stdin": sys.stdin.read()})
    script = json.loads(Path(os.environ["FAKE_CODEX_SCRIPT"]).read_text())
    if script.get("exit"):
        sys.exit(script["exit"])
    Path(args[args.index("-o") + 1]).write_text(json.dumps(script["answer"]))


if __name__ == "__main__":
    if sys.argv[1] == "app-server":
        app_server()
    elif sys.argv[1] == "exec":
        exec_once()
