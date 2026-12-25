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
                html = b"".join(chunks).decode(charset or "utf-8", errors="replace")
                return FetchResult(final_url=current, status_code=status, html=html)
            finally:
                response.close()
    except requests.RequestException as exc:
        raise FetchError(f"request failed: {exc}") from exc
    finally:
        if own_session:
            session.close()
