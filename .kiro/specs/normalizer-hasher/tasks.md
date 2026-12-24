# Implementation Plan: normalizer-hasher

## Overview

Two new modules in `src/watchdog/` (`normalizer.py`, `hasher.py`) with one pytest
module each in `tests/`, followed by a full-suite run. No existing file changes
and no new dependencies. Implementation language: Python 3.12.

## Tasks

- [x] 1. Create `src/watchdog/normalizer.py` implementing
  `normalize_html(html: str) -> str` with type hints and a short docstring, and
  create `tests/test_normalizer.py` covering: removal of `script` and `style`
  contents; removal of `nav` and `footer`; comment ignoring; whitespace and
  non-breaking-space collapsing; blank-line dropping; line-order preservation
  including inline `<b>`/`<a>` boundaries; identical output for documents
  differing only in markup whitespace or indentation (Property 1); identical
  output `"Hello world, this is a long paragraph."` for
  `<p>Hello world, this is a long paragraph.</p>` and for the same text with a
  newline plus indentation after `this` (Property 1, mid-sentence source
  wrapping); different
  output for a real text change (Property 2); empty input returning `""`;
  malformed HTML not raising; `TypeError` for non-string input; preservation of
  `"café"` and `"€"`; and decomposed `"cafe\u0301"` returning NFC `"café"`
  (U+00E9) (Property 3). Then run
  `python -m pytest tests/test_normalizer.py` and confirm every test passes.
  _Requirements: 1.1, 1.2, 1.3, 1.4, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 3.1,
  3.2, 3.3, 4.1, 4.2, 6.1, 6.2, 6.3, 7.1_
- [x] 2. Create `src/watchdog/hasher.py` implementing
  `compute_hash(text: str) -> str` with type hints and a short docstring, and
  create `tests/test_hasher.py` covering: the known digest of `""`; the known
  digest of `"abc"`; digest length 64; lowercase output; non-ASCII input; same
  input returning the same digest (Property 4); different inputs returning
  different digests (Property 5); and `TypeError` for non-string input. Then run
  `python -m pytest tests/test_hasher.py` and confirm every test passes.
  _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 6.1, 6.2, 6.3, 7.2_
- [x] 3. Checkpoint: run `python -m pytest` from the workspace root and confirm
  the entire suite passes, including the pre-existing `tests/test_health.py`,
  with no changes to any existing file and no new dependencies.
  _Requirements: 6.2, 7.1, 7.2_

## Notes

Property tests are not used because adding a generator library would violate the
dependency constraint; each design property (1 through 5) is covered by the fixed
paired example tests inside tasks 1 and 2 as noted there.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1", "2"] },
    { "id": 1, "tasks": ["3"] }
  ]
}
```
