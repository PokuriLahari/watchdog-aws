"""Tests for watchdog.fetcher.fetch_html."""

import socket

import pytest
import requests

from watchdog.fetcher import FetchError, FetchResult, fetch_html
from watchdog.url_validator import UnsafeURLError

USER_AGENT = "WatchDogAWS/0.1 (+https://github.com/PokuriLahari/watchdog-aws)"
PUBLIC = "93.184.216.34"
HTML_HEADERS = {"Content-Type": "text/html"}


class FakeResolver:
    """Resolver stub mapping hostnames to address strings."""

    def __init__(self, mapping=None):
        self.mapping = mapping or {}

    def __call__(self, host, port):
        addresses = self.mapping.get(host, [PUBLIC])
        infos = []
        for address in addresses:
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            infos.append((family, socket.SOCK_STREAM, 6, "", (address, port)))
        return infos


class FakeResponse:
    """Scripted HTTP response with close tracking."""

    def __init__(self, status_code, headers=None, chunks=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = chunks if chunks is not None else [b"<html></html>"]
        self.encoding = "ISO-8859-1"
        self.closed = False

    def iter_content(self, chunk_size):
        for chunk in self._chunks:
            yield chunk

    def close(self):
        self.closed = True


class FakeSession:
    """Session stub that records requested URLs and returns scripts."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def get(self, url, **kwargs):
        self.requests.append((url, kwargs))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def redirect(location):
    return FakeResponse(302, {"Location": location})


def test_success_returns_result():
    response = FakeResponse(
        200,
        {"Content-Type": "text/html; charset=utf-8"},
        [b"<html>ok</html>"],
    )
    session = FakeSession([response])
    result = fetch_html(
        "https://example.com/page", session=session, resolver=FakeResolver()
    )
    assert isinstance(result, FetchResult)
    assert result.final_url == "https://example.com/page"
    assert result.status_code == 200
    assert result.html == "<html>ok</html>"
    assert result == FetchResult(
        final_url="https://example.com/page", status_code=200, html="<html>ok</html>"
    )
    with pytest.raises(AttributeError):
        result.status_code = 500
    assert response.closed


def test_request_identity_and_options_sent():
    response = FakeResponse(200, HTML_HEADERS)
    session = FakeSession([response])
    fetch_html(
        "https://example.com/page",
        session=session,
        timeout=(1.0, 2.0),
        resolver=FakeResolver(),
    )
    url, kwargs = session.requests[0]
    assert url == "https://example.com/page"
    assert kwargs["allow_redirects"] is False
    assert kwargs["stream"] is True
    assert kwargs["timeout"] == (1.0, 2.0)
    assert kwargs["headers"]["User-Agent"] == USER_AGENT


def test_safe_redirect_followed():
    first = redirect("https://example.com/next")
    final = FakeResponse(200, HTML_HEADERS, [b"<p>Hi</p>"])
    session = FakeSession([first, final])
    result = fetch_html(
        "https://example.com/page", session=session, resolver=FakeResolver()
    )
    assert result.final_url == "https://example.com/next"
    assert result.html == "<p>Hi</p>"
    assert [url for url, _ in session.requests] == [
        "https://example.com/page",
        "https://example.com/next",
    ]
    assert first.closed and final.closed


def test_redirect_to_private_ip_rejected_before_request():
    unsafe = "http://10.0.0.5/admin"
    response = redirect(unsafe)
    session = FakeSession([response])
    resolver = FakeResolver(mapping={"10.0.0.5": ["10.0.0.5"]})
    with pytest.raises(UnsafeURLError):
        fetch_html(
            "https://example.com/page", session=session, resolver=resolver
        )
    assert [url for url, _ in session.requests] == ["https://example.com/page"]
    assert unsafe not in [url for url, _ in session.requests]
    assert response.closed


def test_redirect_to_metadata_address_rejected_before_request():
    unsafe = "http://169.254.169.254/latest/meta-data/"
    response = redirect(unsafe)
    session = FakeSession([response])
    resolver = FakeResolver(mapping={"169.254.169.254": ["169.254.169.254"]})
    with pytest.raises(UnsafeURLError):
        fetch_html(
            "https://example.com/page", session=session, resolver=resolver
        )
    assert unsafe not in [url for url, _ in session.requests]
    assert response.closed


def test_redirect_to_file_scheme_rejected_before_request():
    unsafe = "file:///etc/passwd"
    response = redirect(unsafe)
    session = FakeSession([response])
    with pytest.raises(UnsafeURLError):
        fetch_html(
            "https://example.com/page", session=session, resolver=FakeResolver()
        )
    assert unsafe not in [url for url, _ in session.requests]
    assert response.closed


def test_too_many_redirects_raise_fetch_error():
    responses = [
        redirect("https://example.com/hop1"),
        redirect("https://example.com/hop2"),
        redirect("https://example.com/hop3"),
        FakeResponse(200, HTML_HEADERS),
    ]
    session = FakeSession(responses)
    with pytest.raises(FetchError):
        fetch_html(
            "https://example.com/page",
            session=session,
            max_redirects=2,
            resolver=FakeResolver(),
        )
    assert all(response.closed for response in responses[:3])
    assert len(session.requests) == 3


def test_redirect_without_location_raises_fetch_error():
    response = FakeResponse(302, {})
    session = FakeSession([response])
    with pytest.raises(FetchError):
        fetch_html(
            "https://example.com/page", session=session, resolver=FakeResolver()
        )
    assert response.closed


def test_oversize_body_raises_fetch_error():
    response = FakeResponse(200, HTML_HEADERS, [b"a" * 6, b"b" * 6])
    session = FakeSession([response])
    with pytest.raises(FetchError):
        fetch_html(
            "https://example.com/page",
            session=session,
            max_bytes=10,
            resolver=FakeResolver(),
        )
    assert response.closed


def test_wrong_content_type_raises_fetch_error():
    response = FakeResponse(200, {"Content-Type": "application/json"}, [b"{}"])
    session = FakeSession([response])
    with pytest.raises(FetchError):
        fetch_html(
            "https://example.com/page", session=session, resolver=FakeResolver()
        )
    assert response.closed


def test_http_404_raises_fetch_error():
    response = FakeResponse(404, HTML_HEADERS)
    session = FakeSession([response])
    with pytest.raises(FetchError):
        fetch_html(
            "https://example.com/page", session=session, resolver=FakeResolver()
        )
    assert response.closed


def test_timeout_wrapped_as_fetch_error():
    session = FakeSession([requests.exceptions.Timeout("timed out")])
    with pytest.raises(FetchError):
        fetch_html(
            "https://example.com/page", session=session, resolver=FakeResolver()
        )


def test_connection_error_wrapped_as_fetch_error():
    session = FakeSession([requests.exceptions.ConnectionError("refused")])
    with pytest.raises(FetchError):
        fetch_html(
            "https://example.com/page", session=session, resolver=FakeResolver()
        )


def test_utf8_body_without_charset_decodes_correctly():
    body = "café €10".encode("utf-8")
    response = FakeResponse(200, HTML_HEADERS, [body])
    session = FakeSession([response])
    result = fetch_html(
        "https://example.com/page", session=session, resolver=FakeResolver()
    )
    assert result.html == "café €10"


def test_explicit_iso_8859_1_charset_honoured():
    body = "café".encode("iso-8859-1")
    response = FakeResponse(
        200, {"Content-Type": "text/html; charset=iso-8859-1"}, [body]
    )
    session = FakeSession([response])
    result = fetch_html(
        "https://example.com/page", session=session, resolver=FakeResolver()
    )
    assert result.html == "café"


def test_unknown_charset_falls_back_to_utf8():
    body = "café €10".encode("utf-8")
    response = FakeResponse(
        200, {"Content-Type": "text/html; charset=x-unknown"}, [body]
    )
    session = FakeSession([response])
    result = fetch_html(
        "https://example.com/page", session=session, resolver=FakeResolver()
    )
    assert result.html == "café €10"

