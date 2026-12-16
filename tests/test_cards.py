from datetime import date

import pytest

from deskmate.cards import (
    after_line,
    append_cards,
    card_text,
    due_line,
    next_ids,
    parse_deck,
    remove_card,
    replace_card,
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


NEW = """### C0001 | math | least squares
Q: When is $A^TA$ invertible?
A: When $A$ has independent columns.
Due: 2026-12-10

### C0002 | math | SVD
Q: What does the SVD give?
A: Orthonormal bases and singular values.
Due: after A5 (held until the unit teaches it)

### C0003 | nlp | heads
Q: Why many heads?
A: Different subspaces.
Due: retired

### C0004 | nlp | attention
Q: Why scale by $\\sqrt{d_k}$?
A: To keep softmax out of saturation.
Due: 2026-12-01 (moved by hand)
"""


def test_reads_due_lines_waiting_cards_and_retired_ones():
    deck = parse_deck(NEW)
    assert deck.problems == []
    first, waiting, retired, noted = deck.cards
    assert (first.due, first.after, first.retired, first.box) == (
        date(2026, 12, 10),
        "",
        False,
        None,
    )
    assert (waiting.due, waiting.after) == (None, "A5")
    assert retired.retired and retired.due is None
    assert noted.due == date(2026, 12, 1)


def test_a_waiting_card_is_due_once_its_plan_item_is_done():
    deck = parse_deck(NEW)
    day = date(2026, 12, 12)
    assert [card.id for card in deck.due(day)] == ["C0004", "C0001"]
    assert [card.id for card in deck.waiting()] == ["C0002"]
    ready = {"A5"}.__contains__
    assert [card.id for card in deck.due(day, ready)] == ["C0004", "C0001", "C0002"]
    assert deck.waiting(ready) == []
    assert deck.next_due(date(2026, 12, 1)) == date(2026, 12, 10)


def test_old_box_lines_read_as_before():
    deck = parse_deck(DECK.replace("Box: 9 | Due: 2000-01-01\n", ""))
    first, held, retired = deck.cards
    assert (first.box, first.due) == (1, date(2026, 11, 22))
    assert (held.box, held.due, held.after) == (2, date(2027, 1, 4), "")
    assert retired.retired and retired.box is None


def test_a_cards_version_changes_with_any_of_its_lines():
    before = parse_deck(NEW).find("C0001")
    after = parse_deck(NEW.replace("independent columns", "full column rank")).find("C0001")
    assert before.version != after.version
    assert parse_deck(NEW).find("C0002").version == parse_deck(NEW + "\n").find("C0002").version


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("Q: only a question\nDue: 2026-01-01", "needs a Q: and an A: line"),
        ("Q: a\nA: b", "has no Due: line"),
        ("Q: a\nA: b\nDue: 2026-02-31", "needs a line like"),
        ("Q: a\nA: b\nDue: tomorrow", "needs a line like"),
        ("Q: a\nA: b\nDue: after", "needs a line like"),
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


def test_rewrites_only_the_schedule_line():
    text = DECK.replace("\n", "\r\n")
    card = parse_deck(text).find("C0002")
    changed = replace_schedule(text, card, due_line(date(2026, 12, 17)))
    assert changed == text.replace(card.schedule, "Due: 2026-12-17")
    assert after_line(" unit | A3 ") == "Due: after unit / A3"


def test_replacing_a_card_keeps_the_rest_of_the_file():
    text = NEW.replace("\n", "\r\n")
    card = parse_deck(text).find("C0002")
    one = card_text("C0002", "math", "SVD", "New question?", "New answer.", card.schedule)
    two = card_text("C0005", "math", "SVD", "Second?", "Yes.", "Due: after A5")
    changed = replace_card(text, card, [one, two])
    deck = parse_deck(changed)
    assert [c.id for c in deck.cards] == ["C0001", "C0002", "C0005", "C0003", "C0004"]
    assert deck.find("C0002").question == "New question?"
    assert deck.find("C0005").after == "A5"
    assert "\n" not in changed.replace("\r\n", "")
    lines = text.splitlines(keepends=True)
    head, tail = "".join(lines[: card.start]), "".join(lines[card.line + 1 :])
    assert changed.startswith(head) and changed.endswith(tail)
    last = parse_deck(NEW.rstrip("\n")).find("C0004")
    ending = replace_card(
        NEW.rstrip("\n"), last, [card_text("C0004", "a", "b", "q", "a", "Due: retired")]
    )
    assert ending.endswith("Due: retired")


def test_new_ids_continue_the_decks_numbering():
    assert next_ids(parse_deck(DECK), 2) == ["C0004", "C0005"]
    # IDs from the review log, of cards deleted since, are never taken again
    assert next_ids(parse_deck(DECK), 1, {"C0007", "K9", "note"}) == ["C0008"]
    assert next_ids(parse_deck("# Empty\n"), 1, {"C0002"}) == ["C0003"]
    assert next_ids(parse_deck("# Empty\n"), 2) == ["C0001", "C0002"]
    broken = (
        "### K07 | x | y\nQ: no answer\n\n### K02 | x | y\nQ: q\nA: a\nBox: 1 | Due: 2026-01-01\n"
    )
    assert next_ids(parse_deck(broken), 1) == ["K08"]


def test_a_new_card_keeps_the_decks_structure():
    question = "Which is right?\n### not a heading\nA: not the answer"
    answer = "This one.\n```python\nx = 1\nDue: 3"
    text = card_text("C0009", "nlp | ml", "  heads  ", question, answer, "Due: 2026-12-11")
    deck = parse_deck(
        append_cards(DECK, [text, card_text("C0010", "", "t", "q", "a", "Due: 2026-12-11")])
    )
    assert deck.problems == []
    added = deck.find("C0009")
    assert (added.track, added.topic, added.due) == ("nlp / ml", "heads", date(2026, 12, 11))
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
