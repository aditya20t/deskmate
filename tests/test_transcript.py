import pytest

from deskmate.transcript import split

SHOWN = "Okay. Why divide $q \\cdot k$ by $\\sqrt{d_k}$?"
SAID = "Okay. Why divide q dot k by root d k?"
REPLY = f"<say>{SAID}</say>\n\n{SHOWN}"


def test_a_reply_splits_into_what_is_shown_and_what_is_said():
    assert split(REPLY, finished=True) == (SHOWN, SAID, True)
    assert split("No transcript here.") == ("No transcript here.", None, True)


@pytest.mark.parametrize("cut", range(len(REPLY) + 1))
def test_a_reply_cut_anywhere_never_shows_a_tag_and_only_grows(cut):
    shown, said, closed = split(REPLY[:cut])
    assert not any(tag in shown for tag in ("<s", "</", "say>"))
    assert SHOWN.startswith(shown)
    assert said is None or SAID.startswith(said)
    assert closed == ("</say>" in REPLY[:cut] or "<say>" not in REPLY[:cut])


def test_several_transcripts_are_read_in_order_and_unclosed_ones_count_once_finished():
    raw = "<say>First.</say> One. <say>Second,\nthen more.</say> Two. <say>Third"
    assert split(raw) == ("One.  Two. ", "First. Second, then more. Third", False)
    assert split(raw, finished=True) == ("One.  Two. ", "First. Second, then more. Third", True)


def test_a_finished_reply_keeps_a_last_character_that_looks_like_a_tag():
    assert split("Is a < b?")[0] == "Is a < b?"
    assert split("Compare a <")[0] == "Compare a "  # perhaps the start of a tag, while streaming
    assert split("Compare a <", finished=True)[0] == "Compare a <"
