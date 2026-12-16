from deskmate.config import load_config
from deskmate.units import Units

ROADMAP = """# Roadmap

## Units

### A1. Solving Ax = b (week 1)

- [x] Lecture 6
- [x] Lecture 7

### A3. Least squares (week 3)

- [x] Lectures 16, 17
- [ ] Build: least squares three ways

## Notes

- [ ] Not a unit, outside the section
"""

QUEUE = """# Plan

## Queue

### Cycle 1: core patterns

- [x] C1-D1 Hashing: [Two Sum](https://leetcode.com/problems/two-sum/) (E)
- [ ] C1-D2 Two pointers: [Valid Palindrome](https://leetcode.com/problems/valid-palindrome/)
"""

CONFIG = """
[deck]
file = "cards.md"

[[lanes]]
id = "math"
name = "Math"
file = "math.md"
section = "Units"

[[lanes]]
id = "dsa"
name = "DSA"
file = "queue.md"
section = "Queue"

[[lanes]]
id = "gone"
name = "Gone"
file = "missing.md"
"""


def units(tmp_path):
    (tmp_path / ".deskmate").mkdir(exist_ok=True)
    (tmp_path / ".deskmate" / "config.toml").write_text(CONFIG)
    (tmp_path / "math.md").write_text(ROADMAP)
    (tmp_path / "queue.md").write_text(QUEUE)
    return Units(load_config(tmp_path))


def test_a_unit_is_found_by_code_or_title_and_done_when_all_its_items_are(tmp_path):
    found = units(tmp_path)
    a1, a3 = found.find("A1"), found.find("a3")
    assert (a1.ref, a1.name, a1.done, a1.total, a1.finished) == (
        "A1",
        "A1 Solving Ax = b",
        2,
        2,
        True,
    )
    assert (a3.done, a3.total, a3.finished) == (1, 2, False)
    assert found.find("Least squares (week 3)") == a3
    assert found.find("A3 (least squares)") == a3  # a note in brackets is not part of the name
    assert found.ready("A1") and not found.ready("A3")


def test_an_item_is_found_by_its_code_and_a_group_by_its_name(tmp_path):
    found = units(tmp_path)
    item = found.find("C1-D2")
    assert (item.ref, item.name, item.total, item.finished) == (
        "C1-D2",
        "C1-D2 Two pointers",
        1,
        False,
    )
    assert found.ready("C1-D1")
    group = found.find("Cycle 1: core patterns")
    assert (group.ref, group.done, group.total) == ("Cycle 1: core patterns", 1, 2)


def test_what_the_plan_does_not_have_is_never_ready(tmp_path):
    found = units(tmp_path)
    assert found.find("A7") is None
    assert not found.ready("A7")
    assert found.find("Not a unit, outside the section") is None
