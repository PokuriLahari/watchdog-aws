"""Tests for watchdog.classifier.classify_change."""

import pytest

from watchdog.classifier import (
    MAJOR_LINES,
    MAJOR_RATIO,
    MINOR_LINES,
    ChangeResult,
    Classification,
    classify_change,
)


def make_lines(count):
    return [f"plain line {index}" for index in range(count)]


def to_text(lines):
    return "\n".join(lines)


def edited(base_lines, replacements=None, appended=None):
    lines = list(base_lines)
    for index, value in (replacements or {}).items():
        lines[index] = value
    return to_text(lines + (appended or []))


def test_threshold_constants():
    assert MAJOR_RATIO == 0.10
    assert MAJOR_LINES == 20
    assert MINOR_LINES == 3


def test_identical_text_is_unchanged():
    old = to_text(["alpha", "beta", "gamma"])
    result = classify_change(old, old)
    assert isinstance(result, ChangeResult)
    assert result.classification == Classification.UNCHANGED
    assert result.added_lines == ()
    assert result.removed_lines == ()
    assert result.changed_line_count == 0
    assert result.change_ratio == 0.0
    assert result.keyword_hits == ()


def test_single_edit_in_100_lines_is_trivial():
    base = make_lines(100)
    old = to_text(base)
    new = edited(base, replacements={50: "plain line 50 edited"})
    result = classify_change(old, new)
    assert result.classification == Classification.TRIVIAL
    assert result.removed_lines == ("plain line 50",)
    assert result.added_lines == ("plain line 50 edited",)
    assert result.changed_line_count == 2
    assert result.change_ratio == pytest.approx(0.02)
    assert result.keyword_hits == ()


def test_three_changed_lines_trivial_four_minor():
    base = make_lines(100)
    old = to_text(base)
    three = edited(
        base,
        replacements={0: "plain line 0 edited"},
        appended=["plain line 100"],
    )
    four = edited(
        base,
        replacements={0: "plain line 0 edited", 1: "plain line 1 edited"},
    )
    assert classify_change(old, three).changed_line_count == 3
    assert classify_change(old, three).classification is Classification.TRIVIAL
    assert classify_change(old, four).changed_line_count == 4
    assert classify_change(old, four).classification is Classification.MINOR


def test_keyword_in_changed_line_makes_minor():
    base = make_lines(100)
    old = to_text(base)
    new = edited(base, replacements={10: "Updated terms apply here"})
    result = classify_change(old, new)
    assert result.classification == Classification.MINOR
    assert result.keyword_hits == ("updated",)


def test_substring_words_do_not_trigger():
    base = make_lines(100)
    old = to_text(base)
    new = edited(base, replacements={7: "news renewed freelance"})
    result = classify_change(old, new)
    assert result.classification is Classification.TRIVIAL
    assert result.keyword_hits == ()


def test_keyword_and_currency_hits_detected():
    base = make_lines(100)
    old = to_text(base)
    line = "Free upgrade: $10 (\u20b9499) Prices"
    new = edited(base, replacements={3: line})
    result = classify_change(old, new)
    assert result.classification is Classification.MINOR
    assert set(result.keyword_hits) == {"free", "prices", "$", "\u20b9"}
    assert result.keyword_hits == tuple(sorted(set(result.keyword_hits)))


def test_twenty_changed_lines_minor_twenty_one_major():
    base = make_lines(1000)
    old = to_text(base)
    replacements = {index: f"plain line {index} edited" for index in range(10)}
    twenty = edited(base, replacements=replacements)
    twenty_one = edited(
        base,
        replacements=replacements,
        appended=["plain line 1000"],
    )
    result_twenty = classify_change(old, twenty)
    result_twenty_one = classify_change(old, twenty_one)
    assert result_twenty.changed_line_count == 20
    assert result_twenty.classification is Classification.MINOR
    assert result_twenty_one.changed_line_count == 21
    assert result_twenty_one.classification is Classification.MAJOR


def test_ratio_exactly_ten_percent_not_major_but_above_is():
    base = make_lines(20)
    old = to_text(base)
    exactly = edited(base, replacements={4: "plain line 4 edited"})
    above = edited(
        base,
        replacements={4: "plain line 4 edited"},
        appended=["plain line 20"],
    )
    result_exact = classify_change(old, exactly)
    result_above = classify_change(old, above)
    assert result_exact.change_ratio == pytest.approx(0.10)
    assert result_exact.classification is Classification.TRIVIAL
    assert result_exact.classification is not Classification.MAJOR
    assert result_above.change_ratio == pytest.approx(0.15)
    assert result_above.classification is Classification.MAJOR


def test_one_line_edit_in_10_lines_is_major():
    base = make_lines(10)
    old = to_text(base)
    new = edited(base, replacements={2: "plain line 2 edited"})
    result = classify_change(old, new)
    assert result.change_ratio == pytest.approx(0.2)
    assert result.classification is Classification.MAJOR


def test_added_and_removed_lines_contents():
    old = to_text(["a", "b", "c", "d"])
    new = to_text(["a", "x", "c", "d", "e"])
    result = classify_change(old, new)
    assert result.removed_lines == ("b",)
    assert result.added_lines == ("x", "e")
    assert result.changed_line_count == 3


def test_trailing_newline_only_difference_is_safe():
    old = "a\nb"
    new = "a\nb\n"
    result = classify_change(old, new)
    assert result.classification is Classification.TRIVIAL
    assert result.changed_line_count == 0
    assert result.change_ratio == 0.0
    assert result.added_lines == ()
    assert result.removed_lines == ()


@pytest.mark.parametrize(
    "old,new",
    [
        (None, "a"),
        ("a", None),
        (1, "a"),
        ("a", 2.5),
        (b"x", "a"),
    ],
)
def test_non_string_arguments_raise_type_error(old, new):
    with pytest.raises(TypeError):
        classify_change(old, new)
