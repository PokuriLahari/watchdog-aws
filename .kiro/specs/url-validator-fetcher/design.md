# Design Document

## Overview

This spec adds the SSRF protection layer of WatchDog AWS: a URL validator that
decides whether a URL may be requested, and a fetcher that retrieves HTML pages
while re-validating every redirect hop. `url_validator.py` performs all
syntactic checks locally and all address checks against resolver output, with
the resolver injected so tests never touch DNS. `fetcher.py` performs manual
redirect handling with `allow_redirects=False`, re-validating each `Location`
target before it is requested, and streams the body with a byte cap. Both
modules are new files; nothing existing changes.

## Key Decisions

1. **Validation returns the URL or raises.** `validate_url` returns the input
   URL on success and raises `UnsafeURLError(ValueError)` on any unsafe
   condition, so callers cannot accidentally use an unchecked URL (`replaces
   Requirements 1.2, 1.3, 1.4`).
2. **Injected resolver.** The default resolver is `socket.getaddrinfo`, but it
   is a parameter, so tests supply a fake mapping hostnames to address tuples
   and never perform real DNS (`replaces Requirements 4.1, 9.3`).
3. **Every resolved address is checked.** The validator iterates the complete
   resolver result and rejects the URL if any returned address fails the
   global-routability check, so a hostname with mixed public and private
   records is rejected (`replaces Requirements 4.4`).
4. **stdlib classification plus defense in depth.** Safety of an address is
   decided with `ipaddress.ip_address(addr).is_global`; this covers loopback,
   private ranges, link-local (including 169.254.169.254), CGNAT, multicast,
   reserved, and unspecified addresses. IPv4-mapped IPv6 addresses
   (`::ffff:a.b.c.d`) are unwrapped with `.ipv4_mapped` and the embedded IPv4
   is held to the same check. `169.254.169.254` and `fd00:ec2::254` are also
   rejected by explicit comparison, so the protection does not depend solely on the `ipaddress` classification database; multicast is also rejected via `address.is_multicast` because `ipaddress` reports multicast ranges as globally routable (`replaces Requirements 4.4, 4.5, 4.6`).
5. **Odd IP literal forms need no special cases.** Integer IPv4 forms such as
   `2130706433` and bracketed IPv6 literals are only ever judged through the
   resolver's returned addresses, so no literal-parsing rules are duplicated,
   and resolver strings that `ipaddress.ip_address` cannot parse raise
   `UnsafeURLError` rather than `ValueError` (`replaces Requirements 4.7, 4.8`).
6. **Manual redirects with re-validation.** Every request is sent with
   `allow_redirects=False` and `stream=True`; the fetcher handles 301, 302, 303,
   307 and 308 itself, resolves each `Location` with `urljoin` against the
   current URL, and calls `validate_url` on the target before requesting it. An
   unsafe redirect target is therefore rejected before any connection is made
   to it (`replaces Requirements 6.1, 6.2, 6.3, 6.5`).
7. **Streaming with a hard byte cap.** The body is read in chunks and the fetch
   fails as soon as the cumulative read exceeds `max_bytes`, so a hostile page
   cannot exhaust memory (`replaces Requirements 7.3`).
8. **requests exceptions wrapped, validator exceptions untouched.**
   `requests.RequestException` (timeouts, connection errors) is wrapped in
   `FetchError`; `UnsafeURLError` propagates unchanged so callers can
   distinguish policy rejection from transport failure (`replaces Requirements
   8.3, 8.4`).
9. **Session and response hygiene.** Every response is closed in a `finally`
   block, including redirect and failure paths; the fetcher creates its own
   session only when none is injected, and closes only a session it created. A
   single attempt is made, with no retries and no sleeping, since Lambda bills
   for wall-clock time (`replaces Requirements 8.5, 8.2`).
10. **No property-based tests.** The scope forbids adding dependencies, and no
    generation library is installed; SSRF behaviour is covered by an exhaustive
    example matrix over address classes and redirect chains (`replaces
    Requirements 9.1, 9.2, 9.3`).
11. **Charset from Content-Type, never `response.encoding`.** requests assigns
    ISO-8859-1 to text responses whose Content-Type lacks a charset, so relying
    on `response.encoding` turns UTF-8 pages into mojibake. The fetcher parses
    the `charset` parameter from the Content-Type header itself, accepts it only
    when `codecs.lookup` recognizes the codec, and otherwise decodes as UTF-8,
    always with `errors="replace"` (`replaces Requirements 7.4, 7.5, 7.6`).

12. **Hostname shape and NAT64.** `urlsplit` keeps backslashes inside the hostname while requests and urllib3 treat a backslash as ending the authority, so a wildcard DNS record such as `127.0.0.1\.example.com` can validate as a public name while the HTTP stack connects to 127.0.0.1. Hostnames must therefore be either IP literals or IDNA encodings whose labels contain only `[a-z0-9-]`, are 1 to 63 characters long, and carry no edge hyphens; anything else, including backslashes, percent signs, spaces, and control characters, is rejected before resolution. IPv6 addresses in `64:ff9b::/96` are also rejected because `ipaddress` reports their embedded IPv4 as globally routable (`replaces Requirements 10.1, 10.2, 10.3`).

## Architecture

```mermaid
flowchart TD
  U["URL string"] --> V["url_validator.validate_url"]
  R["resolver (default socket.getaddrinfo)"] --> V
  V -->|UnsafeURLError| X["rejected, never requested"]
  V -->|safe URL| F["fetcher.fetch_html"]
  F -->|each hop, before request| V
  S["injected session (default requests.Session)"] --> F
  F -->|301/302/303/307/308| J["urljoin current + Location, re-validate"]
  J --> F
  F -->|status >= 400 or bad content type or too large| E["FetchError"]
  F -->|success| FR["FetchResult(final_url, status_code, html)"]
```

## Components and Interfaces

### `src/watchdog/url_validator.py` (low-level)

```python
"""Validate URLs to prevent server-side request forgery."""

import ipaddress
import re
import socket
from urllib.parse import urlsplit

_MAX_URL_LENGTH = 2048
_ALLOWED_SCHEMES = ("http", "https")
_ALLOWED_PORTS = (80, 443)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_BLOCKED_ADDRESSES = (
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("fd00:ec2::254"),
)


_NAT64_NETWORK = ipaddress.ip_network("64:ff9b::/96")
_LABEL_RE = re.compile(r"[a-z0-9-]{1,63}")


class UnsafeURLError(ValueError):
    """Raised when a URL is rejected as unsafe to request."""


def _hostname_is_safe(host: str) -> bool:
    """Return True when *host* is an IP literal or a well-formed DNS name."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    try:
        encoded = host.encode("idna")
    except UnicodeError:
        return False
    for label in encoded.split(b"."):
        if not _LABEL_RE.fullmatch(label.decode("ascii")):
            return False
        if label.startswith(b"-") or label.endswith(b"-"):
            return False
    return True


def validate_url(url: str, resolver=socket.getaddrinfo) -> str:
    """Return *url* if it is safe to request, else raise UnsafeURLError."""
    if not isinstance(url, str):
        raise TypeError("url must be str")
    if len(url) > _MAX_URL_LENGTH:
        raise UnsafeURLError("URL too long")
    parts = urlsplit(url)
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        raise UnsafeURLError("scheme must be http or https")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURLError("credentials are not allowed")
    host = parts.hostname
    if not host:
        raise UnsafeURLError("missing hostname")
    host = host.rstrip(".")
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise UnsafeURLError("local hostname")
    if not _hostname_is_safe(host):
        raise UnsafeURLError("unacceptable hostname")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError("invalid port") from exc
    if port is not None and port not in _ALLOWED_PORTS:
        raise UnsafeURLError("port not allowed")
    try:
        infos = resolver(host, None)
    except OSError as exc:
        raise UnsafeURLError("resolution failed") from exc
    if not infos:
        raise UnsafeURLError("resolution returned no addresses")
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError as exc:
            raise UnsafeURLError("unparseable address") from exc
        if address in _BLOCKED_ADDRESSES:
            raise UnsafeURLError("blocked address")
        if address.version == 6:
            if address in _NAT64_NETWORK:
                raise UnsafeURLError("NAT64 address")
            mapped = address.ipv4_mapped
            if mapped is not None:
                address = mapped
        if address.is_multicast or not address.is_global:
            raise UnsafeURLError("address is not globally routable")
    return url
```

Notes: `urlsplit` lowercases `parts.hostname`, so hostname checks are
case-insensitive; the trailing dot is stripped before the name checks, so
`example.com.` and internal names with a trailing dot are judged correctly.
`parts.port` raises `ValueError` for out-of-range or non-numeric ports, which
becomes `UnsafeURLError`. The resolver is called with the bare hostname (no
scheme or brackets), matching the `getaddrinfo(host, port)` signature; tests
inject a fake with the same shape. `socket.gaierror` subclasses `OSError`, so
the single `OSError` catch covers resolution failures (`replaces Requirements
1.2, 1.4, 2.1, 2.2, 2.3, 2.4, 2.5, 3.1, 3.2, 3.3, 4.1, 4.2, 4.3, 4.4, 4.5,
4.6, 4.7, 4.8, 10.1, 10.2, 10.3`).

### `src/watchdog/fetcher.py` (low-level)

```python
"""Fetch HTML pages safely with manual redirect handling."""

import codecs
import socket
from dataclasses import dataclass
from urllib.parse import urljoin

import requests

from watchdog.url_validator import validate_url

_USER_AGENT = "WatchDogAWS/0.1 (+https://github.com/PokuriLahari/watchdog-aws)"
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_CHUNK_SIZE = 8192


class FetchError(Exception):
    """Raised when a fetch fails for any transport or policy reason."""


@dataclass(frozen=True)
class FetchResult:
    """Outcome of a successful fetch."""
    final_url: str
    status_code: int
    html: str


def _content_charset(content_type: str) -> str | None:
    """Return a known charset named in *content_type*, else None."""
    for parameter in content_type.split(";")[1:]:
        name, _, value = parameter.strip().partition("=")
        if name.lower() == "charset":
            value = value.strip("\"'")
            try:
                codecs.lookup(value)
            except (LookupError, ValueError):
                return None
            return value
    return None


def fetch_html(
    url: str,
    *,
    session=None,
    timeout=(3.05, 10.0),
    max_redirects=5,
    max_bytes=2_000_000,
    resolver=socket.getaddrinfo,
) -> FetchResult:
    """Fetch *url* and return its final URL, status and decoded HTML."""
    current = validate_url(url, resolver=resolver)
    own_session = session is None
    if own_session:
        session = requests.Session()
    try:
        hops = 0
        while True:
            response = session.get(
                current,
                allow_redirects=False,
                stream=True,
                timeout=timeout,
                headers={"User-Agent": _USER_AGENT},
            )
            try:
                status = response.status_code
                if status in _REDIRECT_STATUSES:
                    hops += 1
                    if hops > max_redirects:
                        raise FetchError("too many redirects")
                    location = response.headers.get("Location")
                    if not location:
                        raise FetchError("redirect without Location")
                    current = validate_url(
                        urljoin(current, location), resolver=resolver
                    )
                    continue
                if status >= 400:
                    raise FetchError(f"HTTP {status}")
                media_type = response.headers.get(
                    "Content-Type", ""
                ).split(";")[0].strip().lower()
                if media_type not in ("text/html", "application/xhtml+xml"):
                    raise FetchError(f"unsupported content type {media_type!r}")
                chunks = []
                read = 0
                for chunk in response.iter_content(_CHUNK_SIZE):
                    read += len(chunk)
                    if read > max_bytes:
                        raise FetchError("response exceeds max_bytes")
                    chunks.append(chunk)
                charset = _content_charset(
                    response.headers.get("Content-Type", "")
                )
                html = b"".join(chunks).decode(
                    charset or "utf-8", errors="replace"
                )
                return FetchResult(
                    final_url=current, status_code=status, html=html
                )
            finally:
                response.close()
    except requests.RequestException as exc:
        raise FetchError(f"request failed: {exc}") from exc
    finally:
        if own_session:
            session.close()
```

Notes on the fetcher:

- `validate_url` runs on the initial URL and on every redirect target before
  any request to that target is issued; because the session is a fake in tests,
  the test can assert the unsafe target never appears in the recorded request
  list (`replaces Requirements 6.1, 6.2, 9.2`).
- `UnsafeURLError` is not caught, so it leaves `fetch_html` unchanged
  (`replaces Requirements 8.4`).
- The media type is compared after splitting off parameters such as
  `; charset=...` and lowercasing (`replaces Requirements 7.2`).
- The byte cap is enforced during streaming: the cumulative chunk total is
  compared after each chunk, so the fetch aborts as soon as the limit is
  exceeded rather than after the full download (`replaces Requirements 7.3`).
- Decoding never consults `response.encoding`: the charset is taken from the
  Content-Type header, honoured only when `codecs.lookup` recognizes it, and
  absent or unknown charsets decode as UTF-8, always with `errors="replace"`
  (`replaces Requirements 7.4, 7.5, 7.6`).
- `final_url` is the last URL the fetcher requested, which is exactly the
  redirect chain's end; redirects without a `Location` header are transport
  failures and raise `FetchError` (`replaces Requirements 5.4, 6.5`).
- The session protocol expected by the fetcher is `session.get(url, ...) ->
  response` with `response.status_code`, `response.headers` (mapping with
  `.get`), `response.iter_content(chunk_size) -> iterable[bytes]`, and
  `response.close()`. The fake session and responses
  in tests implement exactly this surface (`replaces Requirements 5.1, 9.2,
  9.3`).

## Data Models

- `FetchResult`: frozen dataclass with `final_url: str`, `status_code: int`,
  `html: str`. Immutable because a fetch outcome is a value to compare and
  hash, not mutable state (`replaces Requirements 5.2, 5.4`).
- `UnsafeURLError(ValueError)` and `FetchError(Exception)`: the policy and
  transport failure types; `UnsafeURLError` subclasses `ValueError` so it also
  reads as an invalid-argument error, while `FetchError` stays separate from
  both (`replaces Requirements 1.1, 5.3`).
- No other persistent state exists; resolver and session are injected
  dependencies held only for the duration of a call (`replaces Requirements
  4.1, 5.1`).

## Error Handling

- Non-string URL input raises `TypeError` before any parsing (`replaces
  Requirements 1.2`).
- Every unsafe URL condition, including resolver failure and empty resolver
  results, raises `UnsafeURLError` with a short reason (`replaces Requirements
  2.1, 2.2, 2.3, 2.4, 2.5, 3.2, 3.3, 4.2, 4.3, 4.4, 4.5, 4.6, 4.8`).
- `FetchError` covers redirect chains longer than `max_redirects`, redirects
  without `Location`, HTTP status 400 or above, unsupported content types,
  bodies over `max_bytes`, and wrapped `requests` timeouts or connection errors
  (`replaces Requirements 6.4, 6.5, 7.1, 7.2, 7.3, 8.3`).
- Every response is closed on every path via `finally`, and a session created
  by the fetcher is closed in the outer `finally` (`replaces Requirements 8.5`).
- Tests never perform real DNS or network: the resolver and session are always
  fakes (`replaces Requirements 9.3`).

## Testing Strategy

Example-based pytest modules, per Requirement 9:

- `tests/test_url_validator.py` uses a fake resolver built from a dict mapping
  hostnames to lists of `(family, socktype, proto, canonname, (address, port))`
  tuples, defaulting to a public address. It asserts `UnsafeURLError` for each
  rejection rule: URL longer than 2048 characters; `ftp://` and `file://`
  schemes; missing hostname; embedded credentials; port 8080; hostname
  `localhost`, `localhost.` and names ending in `.localhost`, `.local`,
  `.internal`; resolver results containing `127.0.0.1`, `10.0.0.5`,
  `169.254.169.254` (also by explicit blocklist), `fd00:ec2::254`, `::1`, and
  `::ffff:127.0.0.1` (mapped IPv4 check); hostname `2130706433` whose fake
  resolver returns `127.0.0.1`; a resolver returning a garbage address string;
  a host resolving to one public and one private address; and resolver failure
  (`socket.gaierror`). It asserts that a public
  HTTPS URL with an injected public-address resolver returns the URL unchanged,
  parser-differential hostnames containing a backslash before a dot, hostnames containing ``%00`` or a space, and the NAT64 literal ``http://[64:ff9b::7f00:1]/`` are rejected while ``https://sub.example.com/a/b?q=1`` and the IDNA hostname ``http://bücher.example.com/`` are accepted, and that non-string input raises ``TypeError`` (``replaces Requirements 9.1, 10.1, 10.2, 10.3``).
- `tests/test_fetcher.py` uses a fake session that records requested URLs and
  returns scripted fake responses (redirect chains, oversized chunk lists,
  wrong content types, 404, raising `requests.exceptions.Timeout` and
  `ConnectionError`). It asserts: a plain 200 `text/html` response yields a
  `FetchResult` with the correct final URL, status, and decoded body; a redirect
  to a safe URL is followed and the final URL reflects the chain; redirects to a
  private address, to `169.254.169.254`, and to a `file://` target each raise
  `UnsafeURLError` before any request is made, with the unsafe target absent
  from the recorded requests; a chain longer than `max_redirects` raises
  `FetchError`; a body over `max_bytes` raises `FetchError`; a non-HTML content
  type raises `FetchError`; status 404 raises `FetchError`; timeouts and
  connection errors surface as `FetchError`; the request carries the exact
  WatchDog User-Agent header; and every response used along any path is closed.
  It also asserts decoding: a UTF-8 body with Content-Type `text/html` and no
  charset decodes `cafÃ© â‚¬10` correctly; a body with an explicit
  `charset=iso-8859-1` decodes with that codec; and an unknown charset name
  falls back to UTF-8 without raising (`replaces Requirements 9.2`).

## Correctness Properties

No property-based tests are specified: the scope forbids adding dependencies,
`pytest` alone has no generation facility, and SSRF checks are enumerable. The
relations below are exercised deterministically by the example tests above.

### Property 1: Complete address-set checking

For every resolution result set, `validate_url` accepts the URL only when
every returned address is globally routable; a single private, loopback,
link-local, CGNAT, multicast, reserved, unspecified, blocked-list, or
IPv4-mapped non-public address causes rejection.
**Validates: Requirements 4.4, 4.5, 4.6**

### Property 2: Pre-request redirect rejection

For every redirect chain, no URL is requested whose validation would raise
`UnsafeURLError`; unsafe targets are rejected before the session sees them.
**Validates: Requirements 6.1, 6.2**

### Property 3: Transport-failure wrapping

For every failing fetch, the caller observes exactly one of `UnsafeURLError`
(policy), `FetchError` (transport or response contract), or a successful
`FetchResult`; no `requests` exception escapes.
**Validates: Requirements 8.3, 8.4**

### Property 4: Resource closure

For every execution path of `fetch_html`, including exception paths, every
response opened during the fetch is closed.
**Validates: Requirements 8.5**

### Property 5: Byte-cap enforcement during streaming

For every response body, the fetch aborts with `FetchError` as soon as the
cumulative bytes read exceed `max_bytes`, regardless of how much more the
server would send.
**Validates: Requirements 7.3**




