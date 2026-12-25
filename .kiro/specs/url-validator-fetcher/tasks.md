# Implementation Plan: url-validator-fetcher

## Overview

Two new modules in `src/watchdog/` (`url_validator.py`, `fetcher.py`) with one
pytest module each in `tests/`, followed by a full-suite run. No existing file
changes and no new dependencies; tests inject a fake resolver and a fake
session, never the network. Implementation language: Python 3.12.

## Tasks

- [x] 1. Create `src/watchdog/url_validator.py` implementing
  `UnsafeURLError(ValueError)` and
  `validate_url(url: str, resolver=socket.getaddrinfo) -> str` with type hints
  and short docstrings, per the design's reference implementation (syntactic
  checks, trailing-dot-stripped local hostname checks, resolver-callable
  injected, per-address `ipaddress` parsing wrapped so unparseable resolver
  strings raise `UnsafeURLError`, IPv4-mapped unwrapping, blocklist, and
  `is_global` checks). Create `tests/test_url_validator.py` with a fake
  resolver covering every criterion 9.1 assertion, including the garbage
  address string case and the mixed public/private resolution case (Property
  1). Then run `python -m pytest tests/test_url_validator.py` and confirm every
  test passes.
  _Requirements: 1.1, 1.2, 1.3, 1.4, 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 3.3,
  4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 9.1, 9.3_
- [x] 2. Create `src/watchdog/fetcher.py` implementing `FetchError(Exception)`,
  the frozen dataclass `FetchResult`, `_content_charset`, and `fetch_html` with
  the design's signature and defaults: validation before the first request and
  before every redirect hop resolved with `urljoin`; manual 301/302/303/307/308
  handling with `allow_redirects=False` and `stream=True`; WatchDog User-Agent;
  status, content-type, and streamed `max_bytes` enforcement; charset taken
  from the Content-Type header only, with UTF-8 `errors="replace"` fallback;
  `requests` exceptions wrapped as `FetchError` while `UnsafeURLError`
  propagates unchanged; every response closed. Create
  `tests/test_fetcher.py` with a fake recording session and scripted responses
  covering every criterion 9.2 assertion, including the three decoding cases
  and the never-requested unsafe redirect targets (Properties 2 through 5).
  Then run `python -m pytest tests/test_fetcher.py` and confirm every test
  passes.
  _Requirements: 5.1, 5.2, 5.3, 5.4, 6.1, 6.2, 6.3, 6.4, 6.5, 7.1, 7.2, 7.3,
  7.4, 7.5, 7.6, 8.1, 8.2, 8.3, 8.4, 8.5, 9.2, 9.3_
- [x] 3. Checkpoint: run `python -m pytest` from the workspace root and confirm
  the entire suite passes, including the pre-existing tests
  (`tests/test_health.py`, `tests/test_normalizer.py`, `tests/test_hasher.py`),
  with no changes to any existing file and no new dependencies.
  _Requirements: 9.1, 9.2, 9.3_

## Notes

Property-based tests are not used because the scope forbids adding
dependencies; design properties 1 through 5 are covered by the fixed example
tests inside tasks 1 and 2 as noted there. Requests and responses in tests are
fakes, so no test performs DNS or network access.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1", "2"] },
    { "id": 1, "tasks": ["3"] }
  ]
}
```

