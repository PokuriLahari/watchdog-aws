"""Classify the significance of a change between two text snapshots."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import StrEnum

MAJOR_RATIO = 0.10
MAJOR_LINES = 20
MINOR_LINES = 3

_KEYWORDS = (
    "price",
    "prices",
    "pricing",
    "launch",
    "launched",
    "launches",
    "new",
    "removed",
    "deprecated",
    "update",
    "updated",
    "updates",
    "sale",
    "discount",
    "discounts",
    "free",
    "limited",
)
_CURRENCY_SYMBOLS = ("$", "\u20ac", "\u00a3", "\u20b9")
_KEYWORD_RE = re.compile(
    r"\b(?:" + "|".join(_KEYWORDS) + r")\b", re.IGNORECASE
)


class Classification(StrEnum):
    """Significance of a change between two snapshots."""

    UNCHANGED = "unchanged"
    TRIVIAL = "trivial"
    MINOR = "minor"
    MAJOR = "major"


@dataclass(frozen=True)
class ChangeResult:
    """Outcome of comparing two text snapshots."""

    classification: Classification
    added_lines: tuple[str, ...]
    removed_lines: tuple[str, ...]
    changed_line_count: int
    change_ratio: float
    keyword_hits: tuple[str, ...]


def _keyword_hits(lines: tuple[str, ...]) -> tuple[str, ...]:
    """Return sorted unique keyword and currency matches found in *lines*."""
    hits: set[str] = set()
    for line in lines:
        hits.update(
            match.group(0).lower() for match in _KEYWORD_RE.finditer(line)
        )
        hits.update(symbol for symbol in _CURRENCY_SYMBOLS if symbol in line)
    return tuple(sorted(hits))


def classify_change(old_text: str, new_text: str) -> ChangeResult:
    """Classify how *new_text* differs from *old_text*."""
    if not isinstance(old_text, str) or not isinstance(new_text, str):
        raise TypeError("old_text and new_text must be str")
    if old_text == new_text:
        return ChangeResult(
            Classification.UNCHANGED, (), (), 0, 0.0, ()
        )
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    matcher = SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    added: list[str] = []
    removed: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed.extend(old_lines[i1:i2])
        added.extend(new_lines[j1:j2])
    changed_line_count = len(added) + len(removed)
    change_ratio = changed_line_count / max(len(old_lines), 1)
    keyword_hits = _keyword_hits(tuple(added) + tuple(removed))
    if change_ratio > MAJOR_RATIO or changed_line_count > MAJOR_LINES:
        classification = Classification.MAJOR
    elif keyword_hits or changed_line_count > MINOR_LINES:
        classification = Classification.MINOR
    else:
        classification = Classification.TRIVIAL
    return ChangeResult(
        classification,
        tuple(added),
        tuple(removed),
        changed_line_count,
        change_ratio,
        keyword_hits,
    )
