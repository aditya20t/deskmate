import pytest

from deskmate.config import ConfigError, load_config, save_profiles, settings_path
from deskmate.plan import parse_plan
from deskmate.views import lane_view
from deskmate.workspace import set_up


def test_the_sample_workspace_works(tmp_path):
    created = set_up(tmp_path)
    assert settings_path(tmp_path) in created
    config = load_config(tmp_path)
    assert config.folder == tmp_path
    assert config.review_topics == 5
    plans = [lane for lane in config.lanes if not lane.lessons]
    assert all(parse_plan(lane.file.read_text(), lane.section) for lane in plans)
    lessons = config.lane("lessons")
    # The tutor creates the lessons file when it first saves lessons.
    assert lessons.lessons and not lessons.file.exists()
    view = lane_view(lessons, frozenset())
    assert (view["lessons"], view["problem"], view["total"], view["next"]) == (True, "", 0, None)
    assert config.papers.folder == tmp_path / "papers"
    assert (tmp_path / ".deskmate").stat().st_mode & 0o777 == 0o700


def test_the_sample_never_replaces_existing_files(tmp_path):
    (tmp_path / "plan.md").write_text("mine")
    created = set_up(tmp_path)
    assert (tmp_path / "plan.md").read_text() == "mine"
    assert tmp_path / "plan.md" not in created
    assert set_up(tmp_path) == []


def test_a_folder_of_notes_gets_settings_but_no_samples(tmp_path):
    (tmp_path / "notes.md").write_text("# My notes\n")
    created = set_up(tmp_path)
    assert [path.name for path in created] == ["config.toml"]
    assert not (tmp_path / "plan.md").exists()
    config = load_config(tmp_path)
    assert [lane.id for lane in config.lanes] == ["lessons"]  # the samples stay as examples only
    assert settings_path(tmp_path).read_text().count("# [[lanes]]") == 2


def test_a_folder_with_settings_is_left_alone(tmp_path):
    settings = settings_path(tmp_path)
    settings.parent.mkdir()
    settings.write_text("[review]\ntopics_a_day = 3\n")
    assert set_up(tmp_path) == []
    assert not (tmp_path / "plan.md").exists()
    assert load_config(tmp_path).review_topics == 3


def test_settings_from_before_review_still_load(tmp_path):
    settings = settings_path(tmp_path)
    settings.parent.mkdir()
    settings.write_text('[deck]\nfile = "review/cards.md"\nsession_limit = 10\n')
    assert load_config(tmp_path).review_topics == 5


@pytest.mark.parametrize("topics", ["0", "21", "true", '"5"', "2.5"])
def test_topics_a_day_must_be_a_sensible_number(tmp_path, topics):
    settings = settings_path(tmp_path)
    settings.parent.mkdir()
    settings.write_text(f"[review]\ntopics_a_day = {topics}\n")
    with pytest.raises(ConfigError, match="topics_a_day must be a whole number from 1 to 20"):
        load_config(tmp_path)


def test_saved_profiles_go_under_the_examples_in_the_sample_settings(tmp_path):
    set_up(tmp_path)
    before = settings_path(tmp_path).read_text()
    save_profiles(tmp_path, {"leetcode": "alice", "atcoder": "bob"})
    examples = '# atcoder = "your-handle"\n'
    added = 'leetcode = "alice"\natcoder = "bob"\n'
    # Right under the examples, before the blank line and the comment that opens [activity].
    assert settings_path(tmp_path).read_text() == before.replace(examples, examples + added)
    assert load_config(tmp_path).profiles == {"leetcode": "alice", "atcoder": "bob"}

    save_profiles(tmp_path, {})
    assert settings_path(tmp_path).read_text() == before
