# Requirements Document

## Introduction

WatchDog AWS fetches customer-configured pages and therefore must never be
usable to reach internal infrastructure. This spec adds the SSRF protection
layer: `src/watchdog/url_validator.py` decides whether a URL may be requested,
and `src/watchdog/fetcher.py` retrieves HTML pages while re-validating every
redirect hop before it is requested. Scope is limited to those two modules plus
`tests/test_url_validator.py` and `tests/test_fetcher.py`; no existing file,
including `requirements.txt`, is modified. `requests` and `beautifulsoup4` are
already installed and pinned; no other dependencies are used. Tests never use
the real network or real DNS: the resolver and the HTTP session are always
injected fakes.

## Glossary

- **WatchDog AWS**: The existing Python 3.12 src-layout project in this
  workspace (`src/watchdog/`, `tests/`, `pythonpath = src` in `pytest.ini`).
- **URL Validator**: The module `src/watchdog/url_validator.py` exposing
  `UnsafeURLError` and `validate_url`.
- **Fetcher**: The module `src/watchdog/fetcher.py` exposing `FetchError`,
  `FetchResult`, and `fetch_html`.
- **Resolver**: A callable with the `socket.getaddrinfo` signature
  `(host, port)` returning address-info tuples whose last element carries the
  address; tests inject fakes so no real DNS occurs.
- **Session**: An HTTP request dispatcher with the `requests.Session` `get`
  interface; tests inject fakes so no real network occurs.
- **Globally routable address**: An address for which
  `ipaddress.ip_address(address).is_global` is true; the false case covers
  loopback, private, link-local (including 169.254.169.254), CGNAT, multicast,
  reserved, and unspecified ranges.
- **Redirect target**: The URL produced by resolving a response's `Location`
  header against the current URL with `urljoin`.
- **Blocked address**: Either `169.254.169.254` or `fd00:ec2::254`, rejected
  by explicit comparison as defense in depth.

- **Hostname shape rule**: A hostname is acceptable only when it is an IP literal or its IDNA encoding consists solely of dot-separated labels of lowercase letters, digits, and hyphens, each 1 to 63 characters with no leading or trailing hyphen.
- **NAT64 range**: The IPv6 prefix 64:ff9b::/96, whose addresses embed an IPv4 address that ipaddress reports as globally routable.

## Requirements

### Requirement 1: URL validation interface

**User Story:** As the fetcher author, I want a single validation entry point
with distinct error types, so unsafe URLs can never be requested by mistake.

The URL Validator SHALL expose `validate_url(url: str, resolver=socket.getaddrinfo) -> str`
and `UnsafeURLError`.

#### Acceptance Criteria

1.1 THE URL Validator SHALL define `UnsafeURLError` as a subclass of
`ValueError`.

1.2 WHEN `validate_url` receives a non-string URL, THEN the URL Validator
SHALL raise `TypeError`.

1.3 WHEN `validate_url` receives a URL that passes every safety check, THEN
the URL Validator SHALL return that URL unchanged.

1.4 WHEN `validate_url` receives an unsafe URL, THEN the URL Validator SHALL
raise `UnsafeURLError`.

### Requirement 2: Syntactic URL restrictions

**User Story:** As the security owner, I want structurally unsafe URLs rejected
before any resolution or request, so policy failures are cheap and predictable.

The URL Validator SHALL reject syntactically unsafe URLs with
`UnsafeURLError`.

#### Acceptance Criteria

2.1 WHEN the URL is longer than 2048 characters, THEN the URL Validator SHALL
raise `UnsafeURLError`.

2.2 WHEN the URL scheme is neither `http` nor `https`, THEN the URL Validator
SHALL raise `UnsafeURLError`.

2.3 WHEN the URL has no hostname, THEN the URL Validator SHALL raise
`UnsafeURLError`.

2.4 WHEN the URL contains credentials (`user:password@`), THEN the URL
Validator SHALL raise `UnsafeURLError`.

2.5 WHEN the URL carries an explicit port other than 80 or 443, THEN the URL
Validator SHALL raise `UnsafeURLError`.

### Requirement 3: Local hostname restrictions

**User Story:** As the security owner, I want local and internal names rejected
regardless of how they resolve, so that DNS cannot smuggle internal hosts past
the address checks.

The URL Validator SHALL reject local or internal hostnames with
`UnsafeURLError`.

#### Acceptance Criteria

3.1 WHILE checking hostnames, the URL Validator SHALL strip a trailing dot
from the hostname before evaluating name-based rules.

3.2 WHEN the hostname is `localhost`, THEN the URL Validator SHALL raise
`UnsafeURLError`.

3.3 WHEN the hostname ends with `.localhost`, `.local`, or `.internal`, THEN
the URL Validator SHALL raise `UnsafeURLError`.

### Requirement 4: Address safety from resolver output

**User Story:** As the security owner, I want every address a hostname can
resolve to held to a global-routability bar, so the fetcher cannot be aimed at
cloud metadata or private networks.

The URL Validator SHALL check resolver output for address safety.

#### Acceptance Criteria

4.1 THE URL Validator SHALL resolve the URL hostname using the injected
resolver, defaulting to `socket.getaddrinfo`.

4.2 WHEN resolution fails, THEN the URL Validator SHALL raise
`UnsafeURLError`.

4.3 WHEN the resolver returns no addresses, THEN the URL Validator SHALL
raise `UnsafeURLError`.

4.4 WHEN any address returned by the resolver is not globally routable, THEN
the URL Validator SHALL raise `UnsafeURLError`.

4.5 WHEN an address is an IPv4-mapped IPv6 address whose embedded IPv4 is not
globally routable, THEN the URL Validator SHALL raise `UnsafeURLError`.

4.6 WHEN an address equals `169.254.169.254` or `fd00:ec2::254`, THEN the URL
Validator SHALL raise `UnsafeURLError` as defense in depth.

4.7 WHERE the URL uses an unusual IP literal form such as `2130706433` or
`[::1]`, THE URL Validator SHALL judge it solely from the resolver's returned
addresses.

4.8 WHEN an address string returned by the resolver cannot be parsed by
`ipaddress.ip_address`, THEN the URL Validator SHALL raise `UnsafeURLError`
rather than letting `ValueError` escape.

### Requirement 5: Fetch interface and result

**User Story:** As the detection-engine author, I want a typed fetch outcome
with a small surface, so later phases can build on it without rework.

The Fetcher SHALL expose `fetch_html`, `FetchError`, and `FetchResult`.

#### Acceptance Criteria

5.1 THE Fetcher SHALL define `fetch_html(url: str, *, session=None,
timeout=(3.05, 10.0), max_redirects=5, max_bytes=2_000_000,
resolver=socket.getaddrinfo) -> FetchResult`.

5.2 THE Fetcher SHALL define `FetchResult` as a frozen dataclass with
`final_url: str`, `status_code: int`, and `html: str`.

5.3 THE Fetcher SHALL define `FetchError` as an `Exception` subclass.

5.4 WHEN a fetch completes successfully, THEN the Fetcher SHALL return a
`FetchResult` carrying the final URL, the response status code, and the decoded
HTML body.

### Requirement 6: Redirect handling with re-validation

**User Story:** As the security owner, I want every redirect hop validated
before it is requested, so an attacker cannot bypass validation with a redirect.

The Fetcher SHALL follow redirects manually with per-hop validation.

#### Acceptance Criteria

6.1 THE Fetcher SHALL call the URL Validator on the requested URL before the
first request.

6.2 WHEN following a redirect, THEN the Fetcher SHALL resolve the `Location`
header against the current URL with `urljoin` and validate the target before
requesting it.

6.3 THE Fetcher SHALL send every request with `allow_redirects=False` and
`stream=True` and SHALL handle statuses 301, 302, 303, 307 and 308 itself.

6.4 WHEN the number of redirect hops exceeds `max_redirects`, THEN the Fetcher
SHALL raise `FetchError`.

6.5 WHEN a redirect response carries no usable `Location` header, THEN the
Fetcher SHALL raise `FetchError`.

### Requirement 7: Response acceptance and body handling

**User Story:** As the detection-engine author, I want strict response and body
rules, so only bounded HTML is ever returned.

The Fetcher SHALL enforce response and body limits.

#### Acceptance Criteria

7.1 WHEN the HTTP status is 400 or above, THEN the Fetcher SHALL raise
`FetchError`.

7.2 WHEN the content type is neither `text/html` nor `application/xhtml+xml`,
THEN the Fetcher SHALL raise `FetchError`.

7.3 THE Fetcher SHALL read the body in chunks and, WHEN more than `max_bytes`
have been read, SHALL raise `FetchError` as soon as the limit is exceeded.

7.4 THE Fetcher SHALL determine the body encoding solely from the `charset`
parameter of the response's `Content-Type` header and SHALL NOT use
`response.encoding`, because requests assigns ISO-8859-1 to text responses
that lack a charset and would turn UTF-8 bodies into mojibake.

7.5 WHEN the charset parameter names a codec Python recognizes, THEN the
Fetcher SHALL decode the body with that codec using `errors="replace"`.

7.6 WHEN the charset parameter is absent or names an unknown codec, THEN the
Fetcher SHALL decode the body as UTF-8 with `errors="replace"`.

### Requirement 8: Request identity, error mapping, and hygiene

**User Story:** As the operator, I want honest request headers, predictable
errors, and closed connections, so the service behaves identically in Lambda
and tests.

The Fetcher SHALL send a fixed identity and manage resources and errors
strictly.

#### Acceptance Criteria

8.1 THE Fetcher SHALL send the User-Agent
`WatchDogAWS/0.1 (+https://github.com/PokuriLahari/watchdog-aws)` and SHALL
NOT impersonate a browser.

8.2 THE Fetcher SHALL make a single attempt per fetch with no retries and no
sleeping.

8.3 WHEN a `requests` timeout or connection error occurs, THEN the Fetcher
SHALL raise `FetchError` wrapping it.

8.4 WHEN the URL Validator rejects a URL, THEN the Fetcher SHALL propagate
`UnsafeURLError` unchanged.

8.5 THE Fetcher SHALL close every response on every execution path, and SHALL
close a session it created when none was injected.

### Requirement 9: Offline test coverage

**User Story:** As the maintainer, I want the full behaviour verified without
network or DNS, so tests are hermetic and safe to run anywhere.

The test suite SHALL cover both modules using injected fakes only.

#### Acceptance Criteria

9.1 WHEN the pytest suite runs, THEN tests in `tests/test_url_validator.py` SHALL assert `UnsafeURLError` for: URLs longer than 2048 characters; `file://` and `ftp://` schemes; missing hostname; credentials in the URL; port 8080; hostname `localhost`; names ending in `.localhost`, `.local`, or `.internal`; resolver results containing `127.0.0.1`, `10.0.0.5`, `169.254.169.254`, `fd00:ec2::254`, `::1`, and `::ffff:127.0.0.1`; the hostname `2130706433` whose fake resolver returns `127.0.0.1`; a resolver that returns a garbage address string, rejected as `UnsafeURLError`; a host resolving to one public and one private address; and resolution failure. The tests SHALL also assert that a public-address URL is accepted and returned unchanged, that `https://sub.example.com/a/b?q=1` and the IDNA hostname `http://bücher.example.com/` are accepted, that parser-differential hostnames containing a backslash before a dot, a hostname containing `%00`, a hostname containing a space, and the NAT64 literal `http://[64:ff9b::7f00:1]/` are rejected, and that non-string input raises `TypeError`.

9.2 WHEN the pytest suite runs, THEN tests in `tests/test_fetcher.py` SHALL
assert: a successful fetch; a redirect to a safe URL is followed; redirects to
a private IP, to `169.254.169.254`, and to `file://` raise `UnsafeURLError`
before the target is requested, with the fake session never having received the
unsafe URL; too many redirects raise `FetchError`; an oversized body raises
`FetchError`; a wrong content type raises `FetchError`; status 404 raises
`FetchError`; a timeout is wrapped as `FetchError`; the WatchDog User-Agent
header is sent; and responses are closed. The tests SHALL also assert decoding
behaviour: a UTF-8 body delivered with Content-Type `text/html` and no charset
decodes `cafÃ© â‚¬10` correctly; a body with an explicit `charset=iso-8859-1` is
decoded with that codec; and an unknown charset name falls back to UTF-8
without raising.

9.3 THE tests SHALL never use the real network or real DNS, injecting a fake
resolver and a fake session throughout.

### Requirement 10: Hostname shape and NAT64 rejection

**User Story:** As the security owner, I want hostnames constrained to forms both the validator and the HTTP stack interpret identically, and NAT64 addresses rejected, so parser differentials cannot bypass the address checks.

The URL Validator SHALL constrain hostname shape and reject NAT64 addresses.

#### Acceptance Criteria

10.1 WHERE the hostname is not an IP literal, THE URL Validator SHALL accept it only when its IDNA encoding consists solely of dot-separated labels of lowercase letters, digits, and hyphens, each 1 to 63 characters long with no leading or trailing hyphen.

10.2 WHEN the hostname contains any other character, including a backslash, percent sign, space, or control character, THEN the URL Validator SHALL raise `UnsafeURLError`.

10.3 WHEN an address lies in `64:ff9b::/96`, THEN the URL Validator SHALL raise `UnsafeURLError`, because the embedded IPv4 address is otherwise reported as globally routable.




