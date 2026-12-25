"""Tests for watchdog.url_validator.validate_url."""

import socket

import pytest

from watchdog.url_validator import UnsafeURLError, validate_url

PUBLIC = "93.184.216.34"


class FakeResolver:
    """Resolver stub mapping hostnames to address strings."""

    def __init__(self, addresses=None, mapping=None, error=None):
        self.addresses = addresses
        self.mapping = mapping or {}
        self.error = error

    def __call__(self, host, port):
        if self.error is not None:
            raise self.error
        if self.addresses is not None:
            addresses = self.addresses
        else:
            addresses = self.mapping.get(host, [PUBLIC])
        infos = []
        for address in addresses:
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            infos.append((family, socket.SOCK_STREAM, 6, "", (address, port)))
        return infos


def check_rejected(url, resolver):
    with pytest.raises(UnsafeURLError):
        validate_url(url, resolver=resolver)


def test_unsafe_url_error_is_value_error():
    assert issubclass(UnsafeURLError, ValueError)


def test_public_url_returned_unchanged():
    url = "https://example.com/page?a=1"
    assert validate_url(url, resolver=FakeResolver()) == url


def test_allowed_explicit_ports_accepted():
    assert validate_url("http://example.com:80/", resolver=FakeResolver())
    assert validate_url("https://example.com:443/", resolver=FakeResolver())


def test_non_string_raises_type_error():
    for bad in (None, b"http://example.com", 42):
        with pytest.raises(TypeError):
            validate_url(bad, resolver=FakeResolver())


def test_url_over_2048_chars_rejected():
    url = "http://example.com/" + "a" * 2050
    check_rejected(url, FakeResolver())


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/file",
        "gopher://example.com/",
    ],
)
def test_non_http_schemes_rejected(url):
    check_rejected(url, FakeResolver())


def test_missing_hostname_rejected():
    check_rejected("http:///path/only", FakeResolver())


def test_credentials_rejected():
    check_rejected("http://user:secret@example.com/", FakeResolver())


def test_disallowed_port_rejected():
    check_rejected("http://example.com:8080/", FakeResolver())


def test_invalid_port_rejected():
    check_rejected("http://example.com:notaport/", FakeResolver())


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://LOCALHOST./",
        "http://api.localhost/",
        "http://printer.local/x",
        "http://db.internal/y",
    ],
)
def test_local_hostnames_rejected(url):
    check_rejected(url, FakeResolver())


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.10",
        "169.254.169.254",
        "fd00:ec2::254",
        "::1",
        "::ffff:127.0.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "100.64.1.1",
    ],
)
def test_non_global_addresses_rejected(address):
    check_rejected("http://host.example/", FakeResolver(addresses=[address]))


def test_odd_ipv4_literal_form_rejected():
    check_rejected("http://2130706433/", FakeResolver(addresses=["127.0.0.1"]))


def test_bracketed_ipv6_literal_rejected():
    check_rejected("http://[::1]/", FakeResolver(addresses=["::1"]))


def test_mixed_public_and_private_resolution_rejected():
    resolver = FakeResolver(addresses=[PUBLIC, "10.0.0.5"])
    check_rejected("http://host.example/", resolver)


def test_garbage_address_string_rejected():
    resolver = FakeResolver(addresses=["not-an-address"])
    check_rejected("http://host.example/", resolver)


def test_empty_resolution_rejected():
    check_rejected("http://host.example/", FakeResolver(addresses=[]))


def test_resolution_failure_rejected():
    resolver = FakeResolver(error=socket.gaierror("no such host"))
    check_rejected("http://host.example/", resolver)

import ipaddress


class LiteralAwareResolver(FakeResolver):
    """Resolver that answers IP-literal hostnames with the literal itself."""

    def __call__(self, host, port):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return super().__call__(host, port)
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (host, port))]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1\\.example.com/",
        "http://169.254.169.254\\.example.com/latest/meta-data/",
        "http://example.com\\.127.0.0.1/",
        "http://nul%00tag.example.com/",
        "http://bad host.example.com/",
    ],
)
def test_parser_differential_hostnames_rejected(url):
    check_rejected(url, FakeResolver())


def test_nat64_literal_rejected():
    check_rejected("http://[64:ff9b::7f00:1]/", LiteralAwareResolver())


def test_well_formed_hosts_still_accepted():
    simple = "https://sub.example.com/a/b?q=1"
    idna = "http://b\u00fccher.example.com/"
    assert validate_url(simple, resolver=FakeResolver()) == simple
    assert validate_url(idna, resolver=FakeResolver()) == idna
