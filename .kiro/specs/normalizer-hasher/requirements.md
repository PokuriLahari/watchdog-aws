# Requirements Document

## Introduction

WatchDog AWS needs deterministic text extraction from HTML documents and a
deterministic content hash of the extracted text so that later change-detection
stages can compare snapshots of a page. This spec covers exactly two small,
pure-Python modules in the existing src-layout project: `src/watchdog/normalizer.py`
(extract and normalize visible text from an HTML string) and
`src/watchdog/hasher.py` (SHA-256 hashing of a text string), plus their pytest
test modules in `tests/`. The scope is limited to these two modules and their
tests: no changes to `requirements.txt`, `pytest.ini`, or any existing file, and
no logging, CLI, networking, file access, or AWS code. `beautifulsoup4` is
already installed and is the only external dependency used.

## Glossary

- **WatchDog AWS**: The existing Python 3.12 project in this workspace, using a
  src layout (`src/watchdog/`) and pytest (`tests/`, with `pythonpath = src`
  configured in `pytest.ini`).
- **Normalizer**: The module `src/watchdog/normalizer.py` exposing
  `normalize_html(html: str) -> str`.
- **Hasher**: The module `src/watchdog/hasher.py` exposing
  `compute_hash(text: str) -> str`.
- **Removed element**: An HTML element that the Normalizer deletes together
  with all of its contents: `script`, `style`, `nav`, `footer`, `iframe`,
  `noscript`, `meta`, `head`.
- **Text node**: A contiguous piece of character data inside an HTML document.
- **Line**: One text node's extracted text after Unicode NFC normalization,
  collapsing of whitespace runs (including non-breaking spaces) to a single
  space, and stripping of leading and trailing whitespace.
- **NFC**: Unicode Normalization Form C, applied via the standard library.
- **SHA-256 digest**: The 64-character lowercase hexadecimal representation of
  the SHA-256 hash of the UTF-8 encoding of a string.

## Requirements

### Requirement 1: HTML text extraction

**User Story:** As a change-detection developer, I want visible text extracted
from HTML with known element removal rules, so that later comparisons ignore
non-content markup.

The Normalizer SHALL parse HTML with BeautifulSoup using the built-in
`html.parser`.

#### Acceptance Criteria

1.1 WHEN `normalize_html` receives a string containing HTML, THEN the Normalizer
SHALL parse it with BeautifulSoup configured to use `html.parser`.

1.2 WHEN the parsed document contains any Removed element, THEN the Normalizer
SHALL remove that element entirely, including its contents, before text
extraction.

1.3 WHEN the parsed document contains an HTML comment, THEN the Normalizer
SHALL produce output identical to the output for the same document with the
comment absent.

1.4 WHEN the parsed document contains text nodes, THEN the Normalizer SHALL
extract text using one line per text node, so that inline elements such as `<b>`
or `<a>` begin a new output line.

### Requirement 2: Line normalization and joining

**User Story:** As a change-detection developer, I want each extracted line
normalized and joined deterministically, so that snapshots differing only in
formatting compare equal and real text changes compare unequal.

The Normalizer SHALL normalize and join extracted lines deterministically.

#### Acceptance Criteria

2.1 WHILE processing each extracted line, the Normalizer SHALL apply Unicode NFC
normalization to the line.

2.2 WHILE processing each extracted line, the Normalizer SHALL collapse any run
of whitespace characters, including non-breaking spaces (U+00A0), to a single
space and strip leading and trailing whitespace.

2.3 WHEN a line is empty after normalization, THEN the Normalizer SHALL drop it.

2.4 WHEN joining the remaining lines, the Normalizer SHALL join them with a
single `\n` and SHALL NOT append a trailing newline.

2.5 WHEN two documents differ only in markup whitespace or indentation, THEN
the Normalizer SHALL return identical output for both.

2.6 WHEN two documents differ by a real text change, THEN the Normalizer SHALL
return different output for them.

2.7 WHEN the parsed document contains more than one text node, THEN the
Normalizer SHALL preserve the document order of the lines in its output.

### Requirement 3: Degenerate and invalid inputs to the Normalizer

**User Story:** As a change-detection developer, I want empty, text-free,
malformed, and mistyped inputs handled predictably, so that the pipeline never
crashes on real-world HTML.

The Normalizer SHALL handle empty, text-free, malformed, and mistyped inputs.

#### Acceptance Criteria

3.1 WHEN `normalize_html` receives an empty string or HTML with no visible
text, THEN the Normalizer SHALL return an empty string.

3.2 WHEN `normalize_html` receives malformed or unclosed HTML, THEN the
Normalizer SHALL return its extracted text without raising an exception.

3.3 WHEN `normalize_html` receives a non-string argument, THEN the Normalizer
SHALL raise `TypeError`.

### Requirement 4: Non-ASCII text preservation

**User Story:** As a change-detection developer, I want non-ASCII text kept
intact in NFC form, so that internationalized pages are compared correctly.

The Normalizer SHALL preserve non-ASCII text content.

#### Acceptance Criteria

4.1 WHEN the input HTML contains non-ASCII text such as `café` or `€`, THEN
the Normalizer SHALL include that text unchanged in its output.

4.2 WHEN the input HTML contains text whose NFC form differs from its raw code
points, THEN the Normalizer SHALL return the NFC form.

### Requirement 5: Content hashing

**User Story:** As a change-detection developer, I want a stable content digest
of extracted text, so that I can detect content changes cheaply.

The Hasher SHALL compute a deterministic SHA-256 hexadecimal digest of text.

#### Acceptance Criteria

5.1 THE Hasher SHALL compute the SHA-256 hash of the UTF-8 encoding of the
input string and return the digest as a 64-character lowercase hexadecimal
string.

5.2 WHEN `compute_hash` receives an empty string, THEN the Hasher SHALL return
`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.

5.3 WHEN `compute_hash` receives the string `abc`, THEN the Hasher SHALL return
`ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`.

5.4 WHEN `compute_hash` is called twice with the same input string, THEN the
Hasher SHALL return the same value both times.

5.5 WHEN `compute_hash` receives two different input strings, THEN the Hasher
SHALL return different values for them.

5.6 WHEN `compute_hash` receives a non-string argument, THEN the Hasher SHALL
raise `TypeError`.

### Requirement 6: Purity and project constraints

**User Story:** As the project maintainer, I want the change confined to four
new pure-function files, so that the existing project stays untouched and the
modules stay easy to test.

Both modules SHALL be pure functions within the existing project layout.

#### Acceptance Criteria

6.1 THE Normalizer and the Hasher SHALL perform no network access, no file
access, and no use of global mutable state.

6.2 THE implementation SHALL consist only of the new modules
`src/watchdog/normalizer.py`, `src/watchdog/hasher.py`, `tests/test_normalizer.py`,
and `tests/test_hasher.py`, and SHALL NOT modify `requirements.txt`, `pytest.ini`,
or any existing file, and SHALL NOT add dependencies beyond the installed
`beautifulsoup4`.

6.3 THE public functions SHALL use type hints and short docstrings.

### Requirement 7: Tests

**User Story:** As the project maintainer, I want pytest coverage for both
modules, so that the documented behaviour is verified on every test run.

The test suite SHALL cover both modules with pytest.

#### Acceptance Criteria

7.1 WHEN the pytest suite runs, THEN tests in `tests/test_normalizer.py` SHALL
cover: removal of `script` and `style` contents; removal of `nav` and `footer`;
comment ignoring; whitespace and non-breaking-space collapsing; blank-line
dropping; line-order preservation; identical output for documents differing only
in markup whitespace or indentation; different output for a real text change;
empty input; malformed HTML not raising; `TypeError` for non-string input;
preservation of non-ASCII text such as `café` and `€`; and NFC conversion of
decomposed input, asserting that text supplied as `"cafe\u0301"` produces the
single-code-point NFC form `"café"` (U+00E9) as required by criterion 4.2.

7.2 WHEN the pytest suite runs, THEN tests in `tests/test_hasher.py` SHALL cover:
the known digests for `""` and `"abc"`; digest length of 64; lowercase output;
non-ASCII input; determinism for repeated identical input; different digests for
different inputs; and `TypeError` for non-string input.
