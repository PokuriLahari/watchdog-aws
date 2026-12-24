# Design Document

## Overview

The change adds two small pure-function modules to `src/watchdog/` and one
pytest module for each in `tests/`. `normalizer.py` turns an HTML string into a
canonical plain-text form; `hasher.py` turns a text string into a SHA-256
hexadecimal digest. The two functions compose in later change-detection stages:
`compute_hash(normalize_html(html))` yields a content fingerprint that is
insensitive to markup whitespace, removed elements, and Unicode form, and
sensitive to real text changes.

## Key Decisions

1. **BeautifulSoup with `html.parser`.** The parser requirement fixes
   reproducibility: the built-in parser behaves identically on every machine
   with no extra dependency, and it recovers from malformed HTML instead of
   raising (`replaces Requirements 1.1, 3.2`).
2. **Element removal by decompose.** Each Removed element listed in the
   glossary (`script`, `style`, `nav`, `footer`, `iframe`, `noscript`, `meta`,
   `head`) is found with `soup.find_all(name)` and destroyed with
   `.decompose()`, which drops the subtree from the parse tree before text
   extraction (`replaces Requirements 1.2`).
3. **One line per text node via `soup.strings`.** Iterating `soup.strings`
   yields exactly one item per surviving text node in document order, so inline
   elements such as `<b>` and `<a>` start new lines. Each text node is
   normalized as a unit, so a source newline inside a node collapses to a
   single space instead of becoming an output line break; `get_text` output is
   deliberately not split on `"\n"`, because that split also breaks a text node
   at source line breaks and would change the canonical output for wrapped
   text. This intentionally matches the original project's behaviour
   (`replaces Requirements 1.4, 2.5`).
4. **Comments excluded by construction.** BeautifulSoup does not represent
   comments as `NavigableString` subclasses that `get_text` emits, so comments
   never reach the output; no explicit comment-handling code is needed
   (`replaces Requirements 1.3`).
5. **NFC before whitespace collapsing.** Each line is normalized with
   `unicodedata.normalize("NFC", line)` first, then its whitespace runs are
   collapsed with a regular expression whose character class includes `\s` plus
   non-breaking space U+00A0, then stripped (`replaces Requirements 2.1, 2.2`).
6. **stdlib hashing only.** `hashlib.sha256(text.encode("utf-8"))` and
   `.hexdigest()` give exactly the required lowercase digest with no dependency
   (`replaces Requirements 5.1`).
7. **Explicit input validation.** Both functions start with an
   `isinstance(x, str)` check that raises `TypeError`, so validation does not
   depend on incidental library behaviour (`replaces Requirements 3.3, 5.6`).
8. **No property-based tests.** The dependency constraint forbids adding
   libraries, and `beautifulsoup4` plus the stdlib offer no generation
   facilities. Behaviour is therefore covered by a table of example-based and
   edge-case pytest tests enumerated in Requirement 7, including equivalence
   tests (documents differing only in markup whitespace hash identically) that
   capture the metamorphic relation without a generator.

## Architecture

Two stateless leaf modules inside the existing package; nothing else in the
project changes.

```mermaid
flowchart LR
  subgraph future["Future stage (out of scope)"]
    F[Fetch raw HTML]
    C[Compare digests]
  end
  H["HTML string"]
  N["normalizer.normalize_html"]
  T["Canonical text"]
  Sh["hasher.compute_hash"]
  D["64-char hex digest"]
  F --> H --> N --> T --> Sh --> D --> C
```

## Components and Interfaces

### `src/watchdog/normalizer.py`

```python
"""Normalize an HTML document to canonical plain text."""

import re
import unicodedata

from bs4 import BeautifulSoup

_REMOVED_ELEMENTS = (
    "script", "style", "nav", "footer",
    "iframe", "noscript", "meta", "head",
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
```

### `src/watchdog/hasher.py`

```python
"""Hash text content deterministically."""

import hashlib


def compute_hash(text: str) -> str:
    """Return the lowercase SHA-256 hex digest of *text* encoded as UTF-8."""
    if not isinstance(text, str):
        raise TypeError("text must be str")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
```

Notes on the reference implementations:

- `find_all` accepts a tuple of tag names, giving one query for all Removed
  elements; `decompose()` frees each subtree so repeated tags are handled.
- `head` removal also removes nested `meta`, `script`, and `style`, so the
  element tuple covers both standalone and nested occurrences.
- `soup.strings` yields one item per surviving text node in document order; each
  item is normalized, collapsed, and stripped as a unit, so a newline inside a
  text node becomes a single space rather than a line break. Items that are
  empty after collapsing are dropped, which implements blank-line removal and
  the no-trailing-newline rule because `str.join` adds no terminator
  (`replaces Requirements 1.4, 2.3, 2.4`).
- Whitespace inside a text node collapses to one space; whitespace between
  markup tags produces text nodes that normalize to the empty string and vanish,
  which makes indentation-only differences invisible (`replaces Requirements
  2.5, 2.6`).
- Empty input parses to a document with no text nodes, so the join of an empty
  list returns `""` (`replaces Requirement 3.1`).

## Data Models

There is no persistent state. The only intermediate data shapes are:

- The parsed `BeautifulSoup` tree, scoped to the function call.
- A local `list[str]` of normalized lines, scoped to the function call.
- The return values: `str` canonical text and `str` 64-character lowercase hex
  digest (`replaces Requirements 5.1, 6.1`).

## Error Handling

- Non-string arguments raise `TypeError` with a short message before any parsing
  or hashing (`replaces Requirements 3.3, 5.6`).
- Malformed or unclosed HTML never raises: `html.parser` recovers, extraction
  proceeds on whatever tree results, and the same line pipeline applies
  (`replaces Requirement 3.2`).
- There are no other failure modes: no I/O, no network, no global state
  (`replaces Requirement 6.1`).

## Testing Strategy

Example-based pytest modules, per Requirement 7:

- `tests/test_normalizer.py` asserts: `script` and `style` contents absent;
  `nav` and `footer` text absent; comments ignored; runs of spaces, tabs,
  newlines, and non-breaking spaces collapsed to one space with ends stripped;
  blank lines dropped; line order preserved across multiple text nodes including
  inline `<b>`/`<a>` boundaries; two documents differing only in markup
  whitespace or indentation yield identical output; a paragraph broken by a
  source newline plus indentation mid-sentence yields the identical single-line
  output `"Hello world, this is a long paragraph."` as its unbroken form; a real
  text change yields
  different output; `normalize_html("") == ""`; malformed and unclosed HTML
  returns without raising; non-string input raises `TypeError`; `"café"` and
  `"€"` pass through unchanged; decomposed `"cafe\u0301"` returns NFC `"café"`
  (U+00E9).
- `tests/test_hasher.py` asserts: the known digest of the empty string; the
  known digest of `"abc"`; digest length 64; lowercase output; hashing of
  non-ASCII input; same input yields the same digest on repeated calls;
  different inputs yield different digests; non-string input raises
  `TypeError`.

No property-based tests are added because adding a generation library would
violate the dependency constraint of Requirement 6.2; the whitespace-equivalence
and digest-determinism behaviours are covered instead by paired example tests,
which capture the same relations deterministically.

## Correctness Properties

No property-based tests are specified. Property-based generation would require a
generator library such as Hypothesis, and Requirement 6.2 forbids adding
dependencies beyond the installed `beautifulsoup4`; `pytest` alone provides no
generation facilities. The behaviours that would otherwise be expressed as
generated properties are instead stated below and covered deterministically by
paired example tests:

These map one-to-one onto example-based tests in Testing Strategy, one
assertion group per property.

### Property 1: Markup-whitespace insensitivity (metamorphic relation)

For every pair of documents that differ only in indentation or inter-tag
whitespace, `normalize_html` returns identical output.
**Validates: Requirements 2.5**

### Property 2: Text sensitivity

For every pair of documents that differ by at least one character of real text,
`normalize_html` returns different output.
**Validates: Requirements 2.6**

### Property 3: NFC confluence

For every text containing decomposed code points such as `"cafe\u0301"`,
`normalize_html` returns the NFC-composed form `"café"` identically to input
already supplied precomposed.
**Validates: Requirements 2.1, 4.2**

### Property 4: Hash determinism

For every string input, repeated calls to `compute_hash` with that input return
the same digest.
**Validates: Requirements 5.1, 5.4**

### Property 5: Distinct-input separation

For every pair of distinct string inputs, `compute_hash` returns distinct
digests.
**Validates: Requirements 5.5**

Because no generation library may be added, each property is exercised by fixed
representative inputs and input pairs rather than randomized generation.
