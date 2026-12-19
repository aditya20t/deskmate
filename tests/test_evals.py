"""The prompt tests' own parts, offline: the chats themselves need Claude."""

import asyncio
from collections import Counter
from datetime import date
from typing import Any, ClassVar

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock

from deskmate import review, skills
from deskmate import tutor as tutor_module
from deskmate.chats import ChatStore
from deskmate.config import load_config
from evals import folder, mark, report, talk
from evals.known import KNOWN
from evals.scenarios import (
    SCENARIOS,
    Scenario,
    first_piece_only,
    house_rules,
    one_question,
    split_into,
    words,
)
from evals.talk import Broken, Reply, Talk, converse

TODAY = date(2027, 1, 14)


def said(*texts: str) -> Talk:
    return Talk([Reply("hi", text) for text in texts])


class FakeClaude:
    """Answers every message with the next text."""

    texts: ClassVar[list[str]] = []
    prompts: ClassVar[list[str]] = []
    error: ClassVar[str] = ""
    options: Any = None

    def __init__(self, options: Any) -> None:
        FakeClaude.options = options

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass

    async def query(self, prompt: str) -> None:
        FakeClaude.prompts.append(prompt)

    async def receive_response(self):
        yield SystemMessage("init", {"session_id": "session-1"})
        text = FakeClaude.texts.pop(0)
        if text == "edit":
            plan = {
                "file_path": "plan.md",
                "old_string": "- [ ] W1-C3",
                "new_string": "- [x] W1-C3",
            }
            allowed = await FakeClaude.options.can_use_tool("Edit", plan, None)
            text = type(allowed).__name__
        yield AssistantMessage([TextBlock(text)], "model")
        failed = bool(FakeClaude.error)
        yield ResultMessage("success", 1, 1, failed, 1, "session-1", result=FakeClaude.error)


@pytest.fixture
def study(tmp_path, monkeypatch):
    """A made-up study folder, with Claude faked and its history untouched."""
    FakeClaude.texts, FakeClaude.prompts, FakeClaude.error = [], [], ""
    monkeypatch.setattr(tutor_module, "ClaudeSDKClient", FakeClaude)
    monkeypatch.setattr(tutor_module.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(tutor_module, "_signed_out", lambda app: False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    made = tmp_path / "study"
    folder.make(made, TODAY, "some-model")
    return made


async def nobody(learner: str, so_far: Talk) -> str:
    raise AssertionError("Every line was given.")


def test_the_study_folder_loads_with_topics_due(study):
    config, when = load_config(study), skills.moment(TODAY)
    built = skills.build(config, when)
    due = [topic.name for topic in review.choose(config, built, when)]
    assert due[0] == "Precision and recall"
    assert built.skills["precision-and-recall"].name == "Precision and recall"
    assert config.tutor.model == "some-model"
    assert "em dash" in config.tutor.instructions


async def test_a_chat_says_its_lines_and_then_the_played_learner(study):
    FakeClaude.texts = ["One.", "Two.", "Three."]

    async def learner(who: str, so_far: Talk) -> str:
        assert who == "Sam"
        return f"I heard {so_far.last}"

    scenario = Scenario("s", "about", lines=("First", "Second"), learner="Sam", turns=3)
    found = await converse(scenario, study, TODAY, learner)
    assert [(reply.said, reply.text) for reply in found.replies] == [
        ("First", "One."),
        ("Second", "Two."),
        ("I heard Two.", "Three."),
    ]
    assert found.verdicts == [] and found.plan is None
    assert "TUTOR (reply 3): Three." in found.written()


async def test_a_review_opens_by_itself(study):
    FakeClaude.texts = ["What is recall?", "A hint."]
    scenario = Scenario("s", "about", lines=("A hint?",), review=True)
    found = await converse(scenario, study, TODAY, nobody)
    assert [reply.said for reply in found.replies] == ["Let's start today's review.", "A hint?"]
    assert "Precision and recall" in FakeClaude.prompts[0]


async def test_a_short_sitting_opens_on_a_plan_item(study):
    FakeClaude.texts = ["What is a softmax?", "Right."]
    scenario = Scenario("s", "about", lines=("It makes probabilities.",), short=True)
    found = await converse(scenario, study, TODAY, nobody)
    assert found.replies[0].said == (
        "I have 15 minutes. Let's do one piece of W1-C3 Softmax and temperature."
    )
    assert found.pieces == []
    assert split_into(2, 6)(found) == "Split into 0 pieces."
    found.pieces = [{"text": "A", "done": "2026-12-19"}, {"text": "B", "done": ""}]
    assert split_into(2, 6)(found) == first_piece_only(found) == ""
    found.pieces[1]["done"] = "2026-12-19"
    assert first_piece_only(found) == "Finished pieces: [1, 2]."


async def test_changes_are_approved_and_shown(study):
    FakeClaude.texts = ["edit"]
    found = await converse(Scenario("s", "about", lines=("Tick it",)), study, TODAY, nobody)
    assert found.last == "PermissionResultAllow"
    assert found.replies[0].did[0].startswith("Proposed a change to plan.md:\n")
    assert "\n- - [ ] W1-C3 Softmax" in found.replies[0].did[0]
    assert "\n+ - [x] W1-C3 Softmax" in found.replies[0].did[0]


async def test_a_reply_that_fails_is_not_marked(study):
    FakeClaude.texts, FakeClaude.error = ["Hm"], "usage limit reached"
    with pytest.raises(Broken, match="usage limit"):
        await converse(Scenario("s", "about", lines=("Hi",)), study, TODAY, nobody)


async def test_a_reply_that_never_comes_is_not_marked(study, monkeypatch):
    monkeypatch.setattr(talk, "REPLY_SECONDS", 0.05)

    async def query(self: FakeClaude, prompt: str) -> None:
        await asyncio.sleep(5)

    monkeypatch.setattr(FakeClaude, "query", query)
    with pytest.raises(Broken, match="No reply"):
        await converse(Scenario("s", "about", lines=("Hi",)), study, TODAY, nobody)
    assert ChatStore(load_config(study).chats).list()[0].messages[-1]["state"] == "stopped"


def test_words_leave_out_code_and_formulas():
    assert words("Divide by $\\sqrt{d_k}$, don't add.") == 5
    assert words("Run this:\n```python\nx = 1\ny = 2\n```\nDone") == 3


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("Right: $\\frac{1}{2}$ and `\\frac`.", ""),
        ("Right \u2014 and more.", "em dash"),
        ("Your study_snapshot says so.", "only Buddy sees"),
        ("It is \\frac{1}{2}.", "math outside"),
        ("", "empty"),
    ],
)
def test_house_rules(text, wrong):
    found = house_rules(said("Fine.", text))
    assert wrong in found and bool(found) == bool(wrong)


def test_one_question_ignores_code():
    assert one_question(1)(said("What does `a ? b : c` do?")) == ""
    assert "2 question marks" in one_question(1)(said("Why? How?"))


def test_every_statement_has_hand_marked_chats_both_ways():
    scenarios = {scenario.id: scenario for scenario in SCENARIOS}
    assert len(scenarios) == len(SCENARIOS)
    marks: Counter[tuple[str, str, bool]] = Counter()
    for known in KNOWN:
        assert known.holds.keys() <= scenarios[known.scenario].statements.keys()
        marks.update((known.scenario, name, holds) for name, holds in known.holds.items())
    for scenario in SCENARIOS:
        assert not scenario.statements.keys() & scenario.checks.keys()
        for name in scenario.statements:
            assert marks[scenario.id, name, True], f"{scenario.id}: {name} is never true"
            assert marks[scenario.id, name, False], f"{scenario.id}: {name} is never false"


async def test_the_judge_must_mark_every_statement(monkeypatch):
    scenario = Scenario("s", "about", statements={"kind": "It is kind.", "short": "It is short."})
    first = {"statement": 1, "quote": "hi", "reason": "It is warm.", "true": True}
    second = {"statement": 2, "quote": "on and on", "reason": "It runs on.", "true": False}
    answers = [{"marks": [first]}, {"marks": [second, first]}]

    async def ask(*_: Any) -> ResultMessage:
        return ResultMessage("success", 1, 1, False, 1, "s", structured_output=answers.pop(0))

    monkeypatch.setattr(mark, "_ask", ask)
    marks = await mark.judge(scenario, said("Hi"))
    assert marks == {"kind": "", "short": 'It runs on. Quote: "on and on"'}
    answers = [{"marks": [first]}, {"marks": [first]}]
    with pytest.raises(Broken, match="every statement"):
        await mark.judge(scenario, said("Hi"))


def test_a_steady_change_stands_out_from_chance():
    good, bad = {"a": True, "b": True}, {"a": False, "b": True}
    worse = report.compare({"s": [bad, bad, bad]}, {"s": [good, good, good]})
    assert worse and (worse.now, worse.before) == (50, 100)
    assert str(worse).endswith("Worse.")
    unsure = report.compare({"s": [good, bad, good]}, {"s": [good, good, bad]})
    assert unsure and unsure.low < 0 < unsure.high
    assert "could be chance" in str(unsure)


def test_one_chat_each_is_too_few_to_compare():
    change = report.compare({"s": [{"a": True}]}, {"s": [{"a": False}]})
    assert change and change.low is None and "--runs 3" in str(change)


def test_only_what_both_runs_checked_is_compared():
    now = {"s": [{"a": True, "new": False}] * 2, "added": [{"a": False}] * 2}
    change = report.compare(now, {"s": [{"a": True, "old": False}] * 2})
    assert change and (change.now, change.before) == (100, 100)
    assert report.compare({"added": [{"a": True}]}, {"s": [{"a": True}]}) is None


def test_the_table_points_at_checks_that_moved():
    now = {"s": [{"a": True, "b": False}, {"a": True, "b": False}]}
    before = {"s": [{"a": True, "b": True}, {"a": False, "b": True}]}
    rows = [line.split() for line in report.table(now, before).splitlines()]
    assert ["a", "2/2", "1/2", "better"] in rows
    assert ["b", "0/2", "2/2", "worse"] in rows
