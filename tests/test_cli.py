"""The deskmate command, without starting a real server."""

import signal
import sys

import pytest
import uvicorn

from deskmate import cli, workspace
from deskmate.live import Streams


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    home = tmp_path / ".deskmate"  # like the real one, beside where the old name would be
    monkeypatch.setattr(workspace, "HOME", home)
    monkeypatch.setattr(workspace, "_REMEMBERED", home / "folder")
    monkeypatch.setattr(cli, "_port_in_use", lambda port: port == 9999)
    static = tmp_path / "static"  # the tests don't need the web page built
    static.mkdir()
    (static / "index.html").write_text("<!doctype html>")
    monkeypatch.setattr(cli, "STATIC", static)
    served = []
    monkeypatch.setattr(
        cli._Server, "run", lambda server: served.append({"host": server.config.host})
    )

    def run(*args: str) -> tuple[str, list[dict]]:
        monkeypatch.setattr(sys, "argv", ["deskmate", "--no-open", *args])
        cli.main()
        return capsys.readouterr().out, served

    return run


def test_first_run_sets_up_and_remembers_the_folder(run, tmp_path):
    study = tmp_path / "study"
    out, served = run(str(study))
    assert f"Created {study / '.deskmate' / 'config.toml'}" in out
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
    (study / ".deskmate" / "config.toml").write_text("[review]\ntopics_a_day = 0\n")
    with pytest.raises(SystemExit, match="topics_a_day must be"):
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


def test_folders_under_the_old_name_move_on_first_start(run, tmp_path):
    study = tmp_path / "study"
    run(str(study))
    home = workspace.HOME
    home.rename(home.with_name(".study-app"))  # as an older version left them
    (study / ".deskmate").rename(study / ".study-app")
    (study / ".study-app" / "chats").mkdir()
    out, served = run()
    assert f"Moved {tmp_path / '.study-app'} to .deskmate, the app's new name" in out
    assert f"Moved {study.resolve() / '.study-app'} to .deskmate, the app's new name" in out
    assert (study / ".deskmate" / "chats").is_dir() and not (study / ".study-app").exists()
    assert len(served) == 2
    out, _ = run()
    assert "Moved" not in out


def test_a_folder_already_under_the_new_name_is_never_replaced(run, tmp_path):
    study = tmp_path / "study"
    run(str(study))
    (study / ".study-app").mkdir()
    (study / ".study-app" / "old.txt").write_text("kept")
    out, _ = run(str(study))
    assert "Moved" not in out
    assert (study / ".study-app" / "old.txt").read_text() == "kept"
    assert (study / ".deskmate" / "config.toml").is_file()
