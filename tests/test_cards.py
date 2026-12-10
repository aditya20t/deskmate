from datetime import date

import pytest

from study_app.cards import (
    append_cards,
    card_text,
    next_ids,
    next_schedule,
    parse_deck,
    remove_card,
    replace_schedule,
)

DECK = """# Deck

```markdown
### CNNNN | <track> | <topic>
Q: <question>
A: <answer>
Box: 1 | Due: YYYY-MM-DD
```

### C0001 | math | least squares
Q: First line
second line
A: Use `code`:
```python
### not a heading
Box: 9 | Due: 2000-01-01
```
Box: 1 | Due: 2026-11-22

### C0002 | nlp | held card
Q: Later?
A: Yes.
Box: 2 | Due: 2027-01-04 (held until unit A7 teaches it)

### C0003 | nlp | retired card
Q: Known?
A: Yes.
Box: retired
"""


def test_reads_cards_and_skips_the_format_example():
    deck = parse_deck(DECK.replace("Box: 9 | Due: 2000-01-01\n", ""))
    assert [card.id for card in deck.cards] == ["C0001", "C0002", "C0003"]
    assert deck.problems == []
    assert deck.cards[0].question == "First line\nsecond line"
    assert "### not a heading" in deck.cards[0].answer


def test_a_box_line_inside_a_code_block_belongs_to_the_answer():
    card = parse_deck(DECK).cards[0]
    assert "Box: 9" in card.answer
    assert card.box == 1


def test_due_cards_are_oldest_first_and_leave_out_held_and_retired():
    text = DECK + "\n### C0004 | cp | older\nQ: a\nA: b\nBox: 3 | Due: 2026-11-01\n"
    deck = parse_deck(text)
    assert [card.id for card in deck.due(date(2026, 12, 10))] == ["C0004", "C0001"]
    assert deck.next_due(date(2026, 12, 10)) == date(2027, 1, 4)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("Q: only a question\nBox: 1 | Due: 2026-01-01", "needs a Q: and an A: line"),
        ("Q: a\nA: b", "has no Box: line"),
        ("Q: a\nA: b\nBox: 1 | Due: 2026-02-31", "needs a line like"),
        ("Q: a\nA: b\nBox: one", "needs a line like"),
    ],
)
def test_reports_cards_it_cannot_read(body, message):
    deck = parse_deck(f"### C0009 | x | y\n{body}\n")
    assert deck.cards == []
    assert message in deck.problems[0]
    assert "C0009 (line 1)" in deck.problems[0]


def test_reports_a_reused_id():
    card = "### C1 | x | y\nQ: a\nA: b\nBox: 1 | Due: 2026-01-01\n"
    deck = parse_deck(card + card)
    assert len(deck.cards) == 1
    assert "reuses an ID" in deck.problems[0]


@pytest.mark.parametrize(
    ("box", "correct", "expected"),
    [
        (1, True, "Box: 2 | Due: 2026-12-13"),
        (4, True, "Box: 5 | Due: 2027-01-14"),
        (5, True, "Box: retired"),
        (4, False, "Box: 1 | Due: 2026-12-11"),
    ],
)
def test_schedule_follows_the_boxes(box, correct, expected):
    assert next_schedule(box, correct, date(2026, 12, 10)) == expected


def test_rewrites_only_the_schedule_line():
    text = DECK.replace("\n", "\r\n")
    card = parse_deck(text).find("C0002")
    changed = replace_schedule(text, card, "Box: 3 | Due: 2026-12-17")
    assert changed == text.replace(card.schedule, "Box: 3 | Due: 2026-12-17")


def test_new_ids_continue_the_decks_numbering():
    assert next_ids(parse_deck(DECK), 2) == ["C0004", "C0005"]
    assert next_ids(parse_deck("# Empty\n"), 2) == ["C0001", "C0002"]
    broken = (
        "### K07 | x | y\nQ: no answer\n\n### K02 | x | y\nQ: q\nA: a\nBox: 1 | Due: 2026-01-01\n"
    )
    assert next_ids(parse_deck(broken), 1) == ["K08"]


def test_a_new_card_keeps_the_decks_structure():
    question = "Which is right?\n### not a heading\nA: not the answer"
    answer = "This one.\n```python\nx = 1\nBox: 3"
    text = card_text("C0009", "nlp | ml", "  heads  ", question, answer, "Box: 1 | Due: 2026-12-11")
    deck = parse_deck(
        append_cards(
            DECK, [text, card_text("C0010", "", "t", "q", "a", "Box: 1 | Due: 2026-12-11")]
        )
    )
    assert deck.problems == []
    added = deck.find("C0009")
    assert (added.track, added.topic, added.box) == ("nlp / ml", "heads", 1)
    assert "### not a heading" in added.question
    assert added.answer.startswith("This one.")
    assert deck.find("C0010").track == "general"


def test_appending_keeps_line_endings():
    crlf = DECK.replace("\n", "\r\n")
    text = append_cards(crlf, ["### C0009 | a | b\nQ: q\nA: a\nBox: 1 | Due: 2026-12-11\n"])
    assert text.startswith(crlf.rstrip("\r\n") + "\r\n\r\n### C0009")
    assert "\n" not in text.replace("\r\n", "")
    assert append_cards("", ["### C1 | a | b\n"]) == "### C1 | a | b\n"


def test_removing_a_card_leaves_the_rest_alone():
    card = "### C0009 | a | b\nQ: q\nA: a\nBox: 1 | Due: 2026-12-11\n"
    text = append_cards(DECK, [card])
    assert remove_card(text, parse_deck(text).find("C0009")) == DECK.rstrip("\n") + "\n"
    middle = parse_deck(DECK).find("C0001")
    left = remove_card(DECK, middle)
    assert parse_deck(left).find("C0001") is None
    assert parse_deck(left).find("C0002") is not None
