import pytest

from deskmate.shorten import shorten


def test_short_text_stays_on_one_line():
    assert shorten("  Two\n pointers ", 40) == "Two pointers"


def test_long_text_is_cut_between_words():
    assert shorten("Why does attention scale, and why?", 26) == "Why does attention scale..."
    assert shorten("a" * 50, 10) == "a" * 10 + "..."


@pytest.mark.parametrize(
    "formula",
    [
        r"$\mathrm{Var}(q \cdot k) = d_k$",
        r"\(q \cdot k = d_k + 1\)",
        "$$a + b + c = d$$",
        "`a = b`",
    ],
)
def test_a_formula_is_never_cut(formula):
    assert shorten(f"Why does {formula} matter so much here", 11) == "Why does..."
    assert shorten(f"{formula} and why it matters", 3) == f"{formula}..."
    assert shorten(formula, 3) == formula


def test_a_formula_counts_as_long_as_it_looks():
    text = r"Derive $\frac{\partial p_i}{\partial s_j}$ for softmax, step by step"
    assert shorten(text, 60) == text
    assert shorten(text, 27) == r"Derive $\frac{\partial p_i}{\partial s_j}$ for softmax..."


def test_money_is_not_a_formula():
    assert shorten("It costs $5 for one and $10 for two of them", 20) == "It costs $5 for one..."
    assert shorten("From $20-$30 a month, more or less", 14) == "From $20-$30 a..."
