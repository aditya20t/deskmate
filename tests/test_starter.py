from datetime import date

from study_app.cards import parse_deck
from study_app.config import load_config, settings_path
from study_app.plan import parse_plan
from study_app.workspace import set_up


def test_the_sample_workspace_works(tmp_path):
    created = set_up(tmp_path)
    assert settings_path(tmp_path) in created
    config = load_config(tmp_path)
    assert config.folder == tmp_path
    deck = parse_deck(config.deck.path.read_text())
    assert deck.problems == []
    assert [card.due for card in deck.due(date.today())] == [date.today()] * 3
    assert all(parse_plan(lane.file.read_text(), lane.section) for lane in config.lanes)
    assert config.papers.folder == tmp_path / "papers"
    assert (tmp_path / ".study-app").stat().st_mode & 0o777 == 0o700


def test_the_sample_never_replaces_existing_files(tmp_path):
    (tmp_path / "cards.md").write_text("mine")
    created = set_up(tmp_path)
    assert (tmp_path / "cards.md").read_text() == "mine"
    assert tmp_path / "cards.md" not in created
    assert set_up(tmp_path) == []


def test_a_folder_of_notes_gets_settings_but_no_samples(tmp_path):
    (tmp_path / "notes.md").write_text("# My notes\n")
    created = set_up(tmp_path)
    assert sorted(path.name for path in created) == ["cards.md", "config.toml"]
    assert not (tmp_path / "plan.md").exists()
    config = load_config(tmp_path)
    assert config.lanes == ()
    assert parse_deck(config.deck.path.read_text()).cards == []
    assert "# [[lanes]]" in settings_path(tmp_path).read_text()


def test_a_folder_with_settings_is_left_alone(tmp_path):
    settings = settings_path(tmp_path)
    settings.parent.mkdir()
    settings.write_text('[deck]\nfile = "review/cards.md"\n')
    assert set_up(tmp_path) == []
    assert not (tmp_path / "cards.md").exists()
    assert not (tmp_path / "plan.md").exists()
