"""Plan items in pieces: splitting them, ticking the pieces and keeping to a short sitting."""

from datetime import date, datetime, timedelta

import pytest

from deskmate import pieces
from deskmate.chats import Chat

TODAY = date(2026, 12, 19)


def item_chat(*names: str) -> Chat:
    chat = Chat.new("P1-K1 Attention", meta={"item": {"lane": "p", "key": "k", "code": "P1-K1"}})
    if names:
        pieces.split(chat, names)
    return chat


def test_an_item_that_is_not_split_has_no_progress():
    chat = item_chat()
    assert pieces.view(chat) is None
    assert pieces.view(None) is None
    assert pieces.describe(chat) == "Not split into pieces yet."
    with pytest.raises(pieces.PieceError, match="isn't split"):
        pieces.finish(chat, 1, TODAY)


def test_pieces_are_ticked_one_by_one():
    chat = item_chat("Scores", "Softmax", "Heads")
    assert pieces.view(chat) == {"done": 0, "total": 3, "next": "Scores"}
    pieces.finish(chat, 1, TODAY)
    assert pieces.view(chat) == {"done": 1, "total": 3, "next": "Softmax"}
    assert pieces.describe(chat) == (
        "Pieces: 1. [x] Scores; 2. [ ] Softmax; 3. [ ] Heads. Next is piece 2."
    )
    # They can be done out of order, and the next one is the first still to do.
    pieces.finish(chat, 3, TODAY)
    assert pieces.view(chat)["next"] == "Softmax"
    pieces.finish(chat, 2, TODAY)
    assert pieces.view(chat) == {"done": 3, "total": 3, "next": ""}
    assert pieces.describe(chat).endswith("All of them are finished.")
    with pytest.raises(pieces.PieceError, match="no piece 4"):
        pieces.finish(chat, 4, TODAY)


def test_a_piece_keeps_the_day_it_was_first_finished():
    chat = item_chat("Scores", "Softmax")
    pieces.finish(chat, 1, TODAY)
    pieces.finish(chat, 1, TODAY + timedelta(days=2))
    assert pieces.finished([chat, Chat.new("Another")]) == {
        ("p", "k", "2026-12-19"),
        ("p", "P1-K1", "2026-12-19"),
    }


def test_splitting_again_keeps_what_is_finished():
    chat = item_chat("Scores", "Softmax and heads")
    pieces.finish(chat, 1, TODAY)
    # Naming a finished piece again doesn't bring it back.
    pieces.split(chat, ["scores", "Softmax", "Heads", "Heads", " "])
    assert [piece["text"] for piece in pieces.of(chat)] == ["Scores", "Softmax", "Heads"]
    assert pieces.view(chat) == {"done": 1, "total": 3, "next": "Softmax"}


@pytest.mark.parametrize(
    ("names", "message"),
    [([" "], "still to do"), (["All of it"], "nothing to split"), (list("abcdefghi"), "at most")],
)
def test_a_split_that_makes_no_sense_is_refused(names, message):
    chat = item_chat()
    with pytest.raises(pieces.PieceError, match=message):
        pieces.split(chat, names)
    assert pieces.of(chat) == []


@pytest.mark.parametrize(
    ("ago", "said"),
    [(0, "0 of 15 minutes used"), (12, "12 of 15 minutes used"), (20, "20 of 15 minutes used")],
)
def test_the_clock_says_how_much_of_the_sitting_is_used(ago, said):
    chat = item_chat()
    assert pieces.clock(chat) == ""
    chat.meta["sitting"] = pieces.sitting(15, 2) | {"started": minutes_ago(ago)}
    assert pieces.clock(chat) == said


def test_a_sitting_long_past_has_no_clock():
    chat = item_chat()
    chat.meta["sitting"] = pieces.sitting(15, 2) | {"started": minutes_ago(31)}
    assert pieces.clock(chat) == ""


def minutes_ago(minutes: int) -> str:
    return (datetime.now().astimezone() - timedelta(minutes=minutes, seconds=5)).isoformat()
