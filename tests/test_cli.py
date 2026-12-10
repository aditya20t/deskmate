"""The study-app command, without starting a real server."""

import signal
import sys

import pytest
import uvicorn

from study_app import cli, workspace
from study_app.live import Streams


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    monkeypatch.setattr(workspace, "HOME", home)
    monkeypatch.setattr(workspace, "_REMEMBERED", home / "folder")
    monkeypatch.setattr(cli, "_port_in_use", lambda port: port == 9999)
    served = []
    monkeypatch.setattr(
        cli._Server, "run", lambda server: served.append({"host": server.config.host})
    )

    def run(*args: str) -> tuple[str, list[dict]]:
        monkeypatch.setattr(sys, "argv", ["study-app", "--no-open", *args])
        cli.main()
        return capsys.readouterr().out, served

    return run


def test_first_run_sets_up_and_remembers_the_folder(run, tmp_path):
    study = tmp_path / "study"
    out, served = run(str(study))
    assert f"Created {study / '.study-app' / 'config.toml'}" in out
    assert (study / "plan.md").exists()
    assert served[0]["host"] == "127.0.0.1"
    assert workspace.remembered() == study.resolve()
    out, served = run()
    assert "Created" not in out
    assert len(served) == 2


def test_needs_a_folder_the_first_time(run):
    with pytest.raises(SystemExit, match="choose your study folder"):
        run()


def test_explains_a_busy_port_and_bad_settings(run, tmp_path):
    study = tmp_path / "study"
    with pytest.raises(SystemExit, match="port 9999 is busy"):
        run(str(study), "--port", "9999")
    (study / ".study-app" / "config.toml").write_text("[deck]\n")
    with pytest.raises(SystemExit, match=r"\[deck\] needs file"):
        run(str(study))
    (tmp_path / "file.md").write_text("x")
    with pytest.raises(SystemExit, match="is a file, not a folder"):
        run(str(tmp_path / "file.md"))


def test_stopping_ends_the_live_streams_first():
    streams = Streams()
    server = cli._Server(uvicorn.Config(lambda scope, receive, send: None), streams)
    server.handle_exit(signal.SIGINT, None)
    assert streams.stopped
    assert server.should_exit
