from datetime import date, datetime, timedelta

import pytest

from deskmate import wrapup
from deskmate.chats import Chat

NOW = datetime.fromisoformat("2026-12-11T21:00:00+05:30")


def chat(*said: str, kind: str = "chat", hours: float = 2, **meta) -> Chat:
    """A chat last touched ``hours`` ago, where the learner said each of ``said`` in turn. A
    message starting with "!" was written by the app from a button."""
    messages = []
    for text in said:
        learner = {"role": "learner", "text": text.lstrip("!"), "at": "2026-12-10T20:00:00+05:30"}
        if text.startswith("!"):
            learner["prompted"] = True
        messages += [learner, {"role": "tutor", "state": "done", "parts": [], "error": ""}]
    updated = (NOW - timedelta(hours=hours)).isoformat()
    return Chat(
        id=f"c{len(said)}{kind}",
        title="t",
        updated=updated,
        kind=kind,
        meta=meta,
        messages=messages,
    )


def test_a_session_needs_two_messages_of_the_learner_s_own():
    assert not wrapup.needs_wrap(chat("Explain RoPE"))
    assert not wrapup.needs_wrap(chat("!Let's study C1-D7 Sliding window.", "Use a set"))
    assert wrapup.needs_wrap(chat("!Let's study C1-D7 Sliding window.", "Use a set", "O(n)"))
    assert wrapup.needs_wrap(chat("What is a KV cache?", "Why only K and V?", kind="paper"))


@pytest.mark.parametrize(
    ("kind", "meta"),
    [("mock", {}), ("imported", {}), ("chat", {"checkIn": True}), ("chat", {"lookBack": "C1"})],
)
def test_planning_looking_back_and_mocks_end_their_own_way(kind, meta):
    assert not wrapup.needs_wrap(chat("a", "b", "c", kind=kind, **meta))


def test_a_wrap_up_covers_what_came_before_it():
    wrapped = chat("a", "b", wrapped=4)
    assert not wrapup.needs_wrap(wrapped)
    wrapped.messages += chat("c", "d").messages
    assert wrapup.needs_wrap(wrapped)
    assert wrapup.needs_wrap(chat("a", "b", wrapped="damaged"))


def test_today_lists_recent_sessions_left_idle_newest_first():
    chats = [
        chat("a", "b", hours=0.5),  # still going on
        chat("a", "b", "c", hours=3),
        chat("a", "b", "c", "d", hours=30),
        chat("a", "b", "c", "d", "e", hours=8 * 24),  # past saving
        chat("a", hours=3),  # nothing to save
    ]
    assert [found["id"] for found in wrapup.unwrapped(chats, NOW)] == ["c3chat", "c4chat"]
    many = [chat(*"abcdefg"[: n + 2], hours=n + 2) for n in range(5)]
    assert len(wrapup.unwrapped(many, NOW)) == 3


def test_a_session_from_an_earlier_day_is_dated():
    session = chat("a", "b")
    assert wrapup.request(session, date(2026, 12, 10)) == wrapup.WRAP_UP
    late = wrapup.request(session, date(2026, 12, 11))
    assert late.startswith(wrapup.WRAP_UP)
    assert late.endswith(
        "This session was on Thursday 2026-12-10, so date anything you save for that day."
    )


def test_the_study_folder_s_own_wrap_up_counts():
    assert wrapup.wraps("/wrap") and wrapup.wraps("  /wrap thanks")
    assert not wrapup.wraps("how do I wrap this up?")
