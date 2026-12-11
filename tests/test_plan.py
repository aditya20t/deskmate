import pytest

from deskmate.plan import SectionNotFound, parse_plan, set_done

PLAN = """# Plan

## DSA queue

### Cycle 1: core

- [x] C1-D1 Hashing: [Two Sum](https://example.com/a) (E)
- [ ] C1-D2 Sliding window: [Best: Time](https://example.com/b) (E)

### Cycle 2: more

- [ ] C2-D1 [Arrays: part one](https://example.com/c) (M)

## Concept queue

### Cycle 1: topics

```
- [ ] not an item
```

- [ ] C1-K2 The transformer block: residuals, RoPE; BERT [02, 06]
- [ ] Karpathy: the GPT tokenizer video
- [ ] Same text
- [ ] Same text
"""


def test_reads_only_the_chosen_section():
    groups = parse_plan(PLAN, "dsa queue")
    assert [(g.name, g.done, len(g.items)) for g in groups] == [
        ("Cycle 1: core", 1, 2),
        ("Cycle 2: more", 0, 1),
    ]


def test_splits_coded_items_into_title_detail_and_modules():
    item = parse_plan(PLAN, "Concept queue")[0].items[0]
    assert (item.code, item.title) == ("C1-K2", "The transformer block")
    assert item.detail == "residuals, RoPE; BERT"
    assert item.refs == ("02", "06")


def test_keeps_links_and_uncoded_items_whole():
    dsa = parse_plan(PLAN, "DSA queue")
    assert dsa[0].items[1].detail == "[Best: Time](https://example.com/b) (E)"
    assert dsa[1].items[0].title == "[Arrays: part one](https://example.com/c) (M)"
    assert parse_plan(PLAN, "Concept queue")[0].items[1].title == (
        "Karpathy: the GPT tokenizer video"
    )


def test_a_titled_file_splits_every_item():
    lessons = "## Transformers\n- [ ] Positional encodings: sinusoidal, RoPE (about 45 min)\n"
    item = parse_plan(lessons, titled=True)[0].items[0]
    assert (item.code, item.title) == ("", "Positional encodings")
    assert item.detail == "sinusoidal, RoPE (about 45 min)"
    linked = parse_plan(PLAN, "DSA queue", titled=True)[1].items[0]
    assert linked.title == "[Arrays: part one](https://example.com/c) (M)"


def test_ticks_exactly_one_of_two_identical_items():
    items = parse_plan(PLAN, "Concept queue")[0].items
    assert items[2].key != items[3].key
    changed = set_done(PLAN, items[3], True)
    assert changed == PLAN.replace("- [ ] Same text\n- [ ] Same", "- [ ] Same text\n- [x] Same")
    assert set_done(changed, items[3], False) == PLAN


def test_whole_file_when_no_section_is_given():
    assert sum(len(group.items) for group in parse_plan(PLAN)) == 7


def test_missing_section():
    with pytest.raises(SectionNotFound):
        parse_plan(PLAN, "Nope")
