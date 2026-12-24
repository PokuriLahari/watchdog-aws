"""Normalize an HTML document to canonical plain text."""

import re
import unicodedata

from bs4 import BeautifulSoup

_REMOVED_ELEMENTS = (
    "script",
    "style",
    "nav",
    "footer",
    "iframe",
    "noscript",
    "meta",
    "head",
)
_WHITESPACE_RE = re.compile(r"[\s\u00a0]+")


def normalize_html(html: str) -> str:
    """Return the canonical visible text of *html*, one line per text node."""
    if not isinstance(html, str):
        raise TypeError("html must be str")
    soup = BeautifulSoup(html, "html.parser")
    for element in soup.find_all(_REMOVED_ELEMENTS):
        element.decompose()
    lines = []
    for text_node in soup.strings:
        line = unicodedata.normalize("NFC", text_node)
        line = _WHITESPACE_RE.sub(" ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)
