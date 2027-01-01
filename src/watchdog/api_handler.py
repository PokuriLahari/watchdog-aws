"""Lambda entry point for the WatchDog REST API."""

import base64
import binascii
import json
import logging
import os
import re
import secrets
from datetime import datetime, timezone

import boto3

from watchdog.aws_store import (
    MAX_HISTORY_LIMIT,
    AwsMonitorStore,
    SiteRegistry,
)
from watchdog.url_validator import UnsafeURLError, validate_url

MAX_SITES = 20
MAX_BODY_BYTES = 4096
DEFAULT_HISTORY_LIMIT = 50
_SITE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LIMIT_RE = re.compile(r"^[0-9]{1,4}$")
_SECURITY_HEADERS = {
    "Content-Type": "application/json",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}

_LOGGER = logging.getLogger(__name__)
_LOGGER.setLevel(logging.INFO)
_CLIENTS: dict = {}


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def _client(service: str):
    """Return a cached boto3 client so warm invocations reuse it."""
    if service not in _CLIENTS:
        _CLIENTS[service] = boto3.client(service)
    return _CLIENTS[service]


def _build_dependencies():
    """Build DynamoDB-only registry and store from environment variables."""
    table = os.environ.get("TABLE_NAME")
    if not table:
        raise RuntimeError("missing required environment variable: TABLE_NAME")
    ddb = _client("dynamodb")
    registry = SiteRegistry(table_name=table, dynamodb_client=ddb)
    store = AwsMonitorStore(
        bucket="",
        table_name=table,
        s3_client=None,
        dynamodb_client=ddb,
    )
    return registry, store


def _response(status_code: int, payload: dict) -> dict:
    """Return an API Gateway Lambda proxy JSON response."""
    return {
        "statusCode": status_code,
        "headers": dict(_SECURITY_HEADERS),
        "body": json.dumps(payload),
    }


def _log_request(
    log: logging.Logger,
    *,
    method: str | None,
    resource: str | None,
    status_code: int,
    site_id: str | None = None,
    error_type: str | None = None,
) -> None:
    """Emit one safe JSON log line with no URLs, keys, bodies or page text."""
    payload: dict = {
        "event": "api_request",
        "method": method,
        "resource": resource,
        "status_code": status_code,
    }
    if site_id is not None:
        payload["site_id"] = site_id
    if error_type is not None:
        payload["error_type"] = error_type
    log.info(json.dumps(payload))


def _decode_body(event: dict) -> tuple[bytes | None, str | None]:
    """Decode request body bytes and enforce MAX_BODY_BYTES."""
    raw = event.get("body")
    if raw is None:
        return None, "request body is required"
    if not isinstance(raw, str):
        return None, "request body must be a JSON string"
    if event.get("isBase64Encoded"):
        # Reject huge encoded payloads before decoding.
        if len(raw) > ((MAX_BODY_BYTES + 2) // 3) * 4:
            return None, f"request body exceeds {MAX_BODY_BYTES} bytes"
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            return None, "invalid base64 request body"
    else:
        data = raw.encode("utf-8")
    if len(data) > MAX_BODY_BYTES:
        return None, f"request body exceeds {MAX_BODY_BYTES} bytes"
    return data, None


def _parse_site_id(event: dict) -> str | None:
    """Return a validated site_id path parameter, or None if invalid."""
    path_params = event.get("pathParameters") or {}
    if not isinstance(path_params, dict):
        return None
    site_id = path_params.get("id")
    if not isinstance(site_id, str) or not _SITE_ID_RE.fullmatch(site_id):
        return None
    return site_id


def _parse_history_limit(event: dict) -> tuple[int | None, str | None]:
    """Parse the optional ?limit= query parameter strictly."""
    params = event.get("queryStringParameters")
    if not params:
        return DEFAULT_HISTORY_LIMIT, None
    if not isinstance(params, dict):
        return None, "invalid query parameters"
    if "limit" not in params:
        return DEFAULT_HISTORY_LIMIT, None
    raw = params["limit"]
    if not isinstance(raw, str) or not _LIMIT_RE.fullmatch(raw):
        return (
            None,
            f"limit must be an integer between 1 and {MAX_HISTORY_LIMIT}",
        )
    limit = int(raw)
    if not 1 <= limit <= MAX_HISTORY_LIMIT:
        return (
            None,
            f"limit must be an integer between 1 and {MAX_HISTORY_LIMIT}",
        )
    return limit, None


def _handle_create_site(
    event: dict,
    *,
    registry: SiteRegistry,
    validator,
    now,
) -> tuple[dict, str | None]:
    body_bytes, error = _decode_body(event)
    if error is not None:
        return _response(400, {"error": error}), None
    try:
        payload = json.loads(body_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError):
        return _response(400, {"error": "invalid JSON"}), None
    if not isinstance(payload, dict):
        return _response(400, {"error": "request body must be a JSON object"}), None
    if set(payload.keys()) != {"url"}:
        return _response(400, {"error": "request body must contain only 'url'"}), None
    url = payload["url"]
    if not isinstance(url, str) or not url.strip():
        return _response(400, {"error": "url must be a non-empty string"}), None
    if url != url.strip():
        return _response(400, {"error": "url must not have leading or trailing whitespace"}), None
    existing = registry.list_sites()
    if len(existing) >= MAX_SITES:
        return _response(409, {"error": f"maximum of {MAX_SITES} sites reached"}), None
    if any(site.url == url for site in existing):
        return _response(409, {"error": "url already registered"}), None
    try:
        validated_url = validator(url)
    except (UnsafeURLError, TypeError):
        return _response(400, {"error": "url is not allowed"}), None
    site_id = secrets.token_hex(8)
    created_at = now().isoformat()
    registry.add_site(site_id, validated_url, created_at)
    return (
        _response(
            201,
            {
                "site_id": site_id,
                "url": validated_url,
                "enabled": True,
                "created_at": created_at,
            },
        ),
        site_id,
    )


def _handle_list_sites(*, registry: SiteRegistry) -> dict:
    sites = [
        {
            "site_id": site.site_id,
            "url": site.url,
            "enabled": site.enabled,
            "created_at": site.created_at,
        }
        for site in registry.list_sites()
    ]
    return _response(200, {"sites": sites})


def _handle_get_history(
    event: dict,
    *,
    registry: SiteRegistry,
    store: AwsMonitorStore,
) -> tuple[dict, str | None]:
    site_id = _parse_site_id(event)
    if site_id is None:
        return _response(400, {"error": "invalid site id"}), None
    limit, error = _parse_history_limit(event)
    if error is not None:
        return _response(400, {"error": error}), site_id
    if registry.get_site(site_id) is None:
        return _response(404, {"error": "site not found"}), site_id
    try:
        events = store.list_history(site_id, limit=limit)
    except ValueError as exc:
        return _response(400, {"error": str(exc)}), site_id
    return (
        _response(
            200,
            {
                "site_id": site_id,
                "events": [
                    {
                        "kind": item.kind,
                        "checked_at": item.checked_at,
                        "content_hash": item.content_hash,
                        "previous_hash": item.previous_hash,
                        "classification": item.classification,
                        "changed_line_count": item.changed_line_count,
                        "keyword_hits": list(item.keyword_hits),
                        "error": item.error,
                    }
                    for item in events
                ],
            },
        ),
        site_id,
    )


def _handle_delete_site(
    event: dict,
    *,
    registry: SiteRegistry,
) -> tuple[dict, str | None]:
    site_id = _parse_site_id(event)
    if site_id is None:
        return _response(400, {"error": "invalid site id"}), None
    if registry.get_site(site_id) is None:
        return _response(404, {"error": "site not found"}), site_id
    registry.remove_site(site_id)
    return _response(200, {"deleted": True, "site_id": site_id}), site_id


def handle_request(
    event: dict,
    *,
    registry: SiteRegistry,
    store: AwsMonitorStore,
    validator=validate_url,
    now=_utc_now,
    log=_LOGGER,
) -> dict:
    """Route one API Gateway REST proxy event and return a JSON response."""
    method = event.get("httpMethod")
    resource = event.get("resource")
    site_id: str | None = None
    error_type: str | None = None
    try:
        if method == "POST" and resource == "/sites":
            response, site_id = _handle_create_site(
                event, registry=registry, validator=validator, now=now
            )
        elif method == "GET" and resource == "/sites":
            response = _handle_list_sites(registry=registry)
        elif method == "GET" and resource == "/sites/{id}/history":
            response, site_id = _handle_get_history(
                event, registry=registry, store=store
            )
        elif method == "DELETE" and resource == "/sites/{id}":
            response, site_id = _handle_delete_site(event, registry=registry)
        else:
            response = _response(404, {"error": "not found"})
    except Exception as exc:
        error_type = type(exc).__name__
        response = _response(500, {"error": "internal server error"})
    _log_request(
        log,
        method=method,
        resource=resource,
        status_code=response["statusCode"],
        site_id=site_id,
        error_type=error_type,
    )
    return response


def lambda_handler(event, context) -> dict:
    """Lambda entry point for the WatchDog REST API."""
    registry, store = _build_dependencies()
    return handle_request(event, registry=registry, store=store)
