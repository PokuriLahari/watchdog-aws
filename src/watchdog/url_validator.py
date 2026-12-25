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
