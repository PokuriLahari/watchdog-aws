"""Tests for watchdog.api_handler using moto."""

import base64
import json
import logging
import re
import socket
from datetime import datetime, timezone
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from watchdog.api_handler import (
    MAX_BODY_BYTES,
    MAX_SITES,
    handle_request,
)
from watchdog.aws_store import AwsMonitorStore, SiteRegistry
from watchdog.monitor import HistoryEvent
from watchdog.url_validator import UnsafeURLError, validate_url

_FIXED_NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
_HEX_16_RE = re.compile(r"^[0-9a-f]{16}$")


def _fake_resolver(host: str, _port=None):
    """Map hostnames deterministically so tests never perform live DNS."""
    mapping = {
        "example.com": "93.184.216.34",
        "127.0.0.1": "127.0.0.1",
        "169.254.169.254": "169.254.169.254",
        "10.0.0.5": "10.0.0.5",
        "192.168.1.10": "192.168.1.10",
        "172.16.0.1": "172.16.0.1",
    }
    ip = mapping.get(host, "93.184.216.34")
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]


def _validator(url: str) -> str:
    return validate_url(url, resolver=_fake_resolver)


def _event(
    method: str,
    resource: str,
    *,
    body: str | None = None,
    path_params: dict | None = None,
    query_params: dict | None = None,
    is_base64: bool = False,
) -> dict:
    return {
        "httpMethod": method,
        "resource": resource,
        "body": body,
        "pathParameters": path_params,
        "queryStringParameters": query_params,
        "isBase64Encoded": is_base64,
        "headers": {"x-api-key": "test-header-marker"},
    }


def _parse(response: dict) -> dict:
    assert response["headers"]["Content-Type"] == "application/json"
    assert response["headers"]["X-Content-Type-Options"] == "nosniff"
    assert response["headers"]["Cache-Control"] == "no-store"
    return json.loads(response["body"])


@pytest.fixture
def api_env(monkeypatch):
    """Provide moto-backed DynamoDB registry and store."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name="us-east-1")
        ddb.create_table(
            TableName="watchdog",
            KeySchema=[
                {"AttributeName": "pk", "KeyType": "HASH"},
                {"AttributeName": "sk", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        registry = SiteRegistry(table_name="watchdog", dynamodb_client=ddb)
        store = AwsMonitorStore(
            bucket="",
            table_name="watchdog",
            s3_client=None,
            dynamodb_client=ddb,
        )
        yield SimpleNamespace(ddb=ddb, registry=registry, store=store)


def _call(api_env, event, *, validator=_validator, log=None):
    return handle_request(
        event,
        registry=api_env.registry,
        store=api_env.store,
        validator=validator,
        now=lambda: _FIXED_NOW,
        log=log or logging.getLogger("test.watchdog.api"),
    )


def test_create_list_and_delete_site_round_trip(api_env):
    created_resp = _call(
        api_env,
        _event("POST", "/sites", body=json.dumps({"url": "https://example.com/a"})),
    )
    assert created_resp["statusCode"] == 201
    created = _parse(created_resp)
    assert _HEX_16_RE.fullmatch(created["site_id"])
    assert created["url"] == "https://example.com/a"
    assert created["enabled"] is True
    assert created["created_at"] == _FIXED_NOW.isoformat()

    list_resp = _call(api_env, _event("GET", "/sites"))
    assert list_resp["statusCode"] == 200
    assert _parse(list_resp) == {"sites": [created]}

    del_resp = _call(
        api_env,
        _event("DELETE", "/sites/{id}", path_params={"id": created["site_id"]}),
    )
    assert del_resp["statusCode"] == 200
    assert _parse(del_resp) == {"deleted": True, "site_id": created["site_id"]}
    assert _parse(_call(api_env, _event("GET", "/sites"))) == {"sites": []}

    missing_resp = _call(
        api_env,
        _event("DELETE", "/sites/{id}", path_params={"id": created["site_id"]}),
    )
    assert missing_resp["statusCode"] == 404


def test_create_generates_random_server_ids_and_rejects_client_id(api_env):
    client_id_resp = _call(
        api_env,
        _event(
            "POST",
            "/sites",
            body=json.dumps({"url": "https://example.com/a", "site_id": "custom"}),
        ),
    )
    assert client_id_resp["statusCode"] == 400
    assert "only 'url'" in _parse(client_id_resp)["error"]

    id_field_resp = _call(
        api_env,
        _event(
            "POST",
            "/sites",
            body=json.dumps({"url": "https://example.com/a", "id": "custom"}),
        ),
    )
    assert id_field_resp["statusCode"] == 400

    first = _parse(
        _call(
            api_env,
            _event("POST", "/sites", body=json.dumps({"url": "https://example.com/1"})),
        )
    )
    second = _parse(
        _call(
            api_env,
            _event("POST", "/sites", body=json.dumps({"url": "https://example.com/2"})),
        )
    )
    assert _HEX_16_RE.fullmatch(first["site_id"])
    assert _HEX_16_RE.fullmatch(second["site_id"])
    assert first["site_id"] != second["site_id"]


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://localhost/admin",
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.10/",
        "http://172.16.0.1/",
        "file:///etc/passwd",
        "ftp://example.com/file",
    ],
)
def test_create_rejects_unsafe_urls_with_400(api_env, unsafe_url):
    resp = _call(
        api_env,
        _event("POST", "/sites", body=json.dumps({"url": unsafe_url})),
    )
    assert resp["statusCode"] == 400
    assert _parse(resp) == {"error": "url is not allowed"}
    assert api_env.registry.list_sites() == []


def test_create_unsafe_url_error_hides_validator_exception_text(api_env):
    def leaky_validator(_url):
        raise UnsafeURLError("blocked internal.secret.host 10.20.30.40")

    resp = _call(
        api_env,
        _event("POST", "/sites", body=json.dumps({"url": "https://example.com/x"})),
        validator=leaky_validator,
    )
    assert resp["statusCode"] == 400
    assert _parse(resp) == {"error": "url is not allowed"}
    assert "internal.secret.host" not in resp["body"]
    assert "10.20.30.40" not in resp["body"]


def test_create_enforces_max_20_sites_before_validate_url(api_env):
    for i in range(MAX_SITES):
        resp = _call(
            api_env,
            _event(
                "POST",
                "/sites",
                body=json.dumps({"url": f"https://example.com/{i}"}),
            ),
        )
        assert resp["statusCode"] == 201

    validator_called = False

    def fail_if_called(url):
        nonlocal validator_called
        validator_called = True
        return url

    overflow = _call(
        api_env,
        _event("POST", "/sites", body=json.dumps({"url": "https://example.com/over"})),
        validator=fail_if_called,
    )
    assert overflow["statusCode"] == 409
    assert validator_called is False
    assert len(api_env.registry.list_sites()) == MAX_SITES


def test_create_rejects_duplicate_url_with_409(api_env):
    first = _call(
        api_env,
        _event("POST", "/sites", body=json.dumps({"url": "https://example.com/dup"})),
    )
    assert first["statusCode"] == 201
    second = _call(
        api_env,
        _event("POST", "/sites", body=json.dumps({"url": "https://example.com/dup"})),
    )
    assert second["statusCode"] == 409
    assert _parse(second) == {"error": "url already registered"}
    assert len(api_env.registry.list_sites()) == 1


def test_create_rejects_deeply_nested_json_under_4kb_with_400(api_env):
    deep_body = "[" * 4000
    assert len(deep_body.encode("utf-8")) <= MAX_BODY_BYTES
    resp = _call(api_env, _event("POST", "/sites", body=deep_body))
    assert resp["statusCode"] == 400
    assert _parse(resp) == {"error": "invalid JSON"}


@pytest.mark.parametrize(
    "bad_body",
    [
        None,
        "",
        "{not valid json",
        "[]",
        '"https://example.com"',
        "123",
        "true",
        "{}",
        json.dumps({"url": 123}),
        json.dumps({"url": None}),
        json.dumps({"url": True}),
        json.dumps({"url": ["https://example.com"]}),
        json.dumps({"url": ""}),
        json.dumps({"url": "   "}),
        json.dumps({"url": " https://example.com"}),
        json.dumps({"url": "https://example.com", "extra": "nope"}),
    ],
)
def test_create_rejects_invalid_json_and_wrong_types(api_env, bad_body):
    resp = _call(api_env, _event("POST", "/sites", body=bad_body))
    assert resp["statusCode"] == 400


def test_create_rejects_body_over_4kb(api_env):
    oversized = json.dumps({"url": "https://example.com/" + ("a" * MAX_BODY_BYTES)})
    assert len(oversized.encode("utf-8")) > MAX_BODY_BYTES
    resp = _call(api_env, _event("POST", "/sites", body=oversized))
    assert resp["statusCode"] == 400
    assert "4096" in _parse(resp)["error"]

    encoded = base64.b64encode(oversized.encode("utf-8")).decode("ascii")
    resp_b64 = _call(
        api_env, _event("POST", "/sites", body=encoded, is_base64=True)
    )
    assert resp_b64["statusCode"] == 400


def test_history_returns_events_and_validates_limit(api_env):
    created = _parse(
        _call(
            api_env,
            _event("POST", "/sites", body=json.dumps({"url": "https://example.com"})),
        )
    )
    site_id = created["site_id"]
    for i in range(5):
        api_env.store.append_history(
            site_id,
            HistoryEvent(
                kind="change",
                checked_at=f"2026-01-01T00:00:0{i}+00:00",
                content_hash=f"new-{i}",
                previous_hash=f"old-{i}",
                classification="minor",
                changed_line_count=2,
                keyword_hits=("price",),
                error=None,
            ),
        )

    resp = _call(
        api_env,
        _event(
            "GET",
            "/sites/{id}/history",
            path_params={"id": site_id},
            query_params={"limit": "2"},
        ),
    )
    assert resp["statusCode"] == 200
    body = _parse(resp)
    assert body["site_id"] == site_id
    assert [e["checked_at"] for e in body["events"]] == [
        "2026-01-01T00:00:04+00:00",
        "2026-01-01T00:00:03+00:00",
    ]

    default_resp = _call(
        api_env,
        _event("GET", "/sites/{id}/history", path_params={"id": site_id}),
    )
    assert default_resp["statusCode"] == 200
    assert len(_parse(default_resp)["events"]) == 5


@pytest.mark.parametrize(
    "bad_limit", ["0", "-1", "201", "abc", "10.5", "true", "", " 5 ", "9" * 5000]
)
def test_history_rejects_invalid_limit_with_400(api_env, bad_limit):
    created = _parse(
        _call(
            api_env,
            _event("POST", "/sites", body=json.dumps({"url": "https://example.com"})),
        )
    )
    resp = _call(
        api_env,
        _event(
            "GET",
            "/sites/{id}/history",
            path_params={"id": created["site_id"]},
            query_params={"limit": bad_limit},
        ),
    )
    assert resp["statusCode"] == 400
    assert "limit" in _parse(resp)["error"]


def test_history_and_delete_return_404_for_missing_and_400_for_bad_id(api_env):
    assert (
        _call(
            api_env,
            _event("GET", "/sites/{id}/history", path_params={"id": "missing1"}),
        )["statusCode"]
        == 404
    )
    assert (
        _call(
            api_env,
            _event("GET", "/sites/{id}/history", path_params={"id": "bad/id!"}),
        )["statusCode"]
        == 400
    )
    assert (
        _call(
            api_env,
            _event("DELETE", "/sites/{id}", path_params={"id": "bad/id!"}),
        )["statusCode"]
        == 400
    )


def test_unhandled_error_hides_internal_details_and_logs_no_urls_or_keys(
    api_env, caplog
):
    secret_url = "https://example.com/secret-path-token"

    def boom(_url):
        raise RuntimeError(f"internal database crash at {secret_url}")

    with caplog.at_level(logging.INFO, logger="test.watchdog.api"):
        resp = _call(
            api_env,
            _event("POST", "/sites", body=json.dumps({"url": secret_url})),
            validator=boom,
        )
    assert resp["statusCode"] == 500
    assert _parse(resp) == {"error": "internal server error"}
    assert "Traceback" not in resp["body"]
    assert secret_url not in resp["body"]
    assert "RuntimeError" not in resp["body"]

    logs = "\n".join(caplog.messages)
    assert secret_url not in logs
    assert "test-header-marker" not in logs
    assert "internal database crash" not in logs
    entry = json.loads(caplog.messages[-1])
    assert entry["status_code"] == 500
    assert entry["error_type"] == "RuntimeError"


def test_unknown_route_returns_404(api_env):
    resp = _call(api_env, _event("GET", "/unknown"))
    assert resp["statusCode"] == 404
    assert _parse(resp) == {"error": "not found"}


def test_delete_keeps_history_items(api_env):
    created = _parse(
        _call(
            api_env,
            _event("POST", "/sites", body=json.dumps({"url": "https://example.com"})),
        )
    )
    site_id = created["site_id"]
    api_env.store.append_history(
        site_id,
        HistoryEvent(
            kind="baseline",
            checked_at="2026-01-01T00:00:00+00:00",
            content_hash="abc",
            previous_hash=None,
            classification=None,
            changed_line_count=None,
            keyword_hits=(),
            error=None,
        ),
    )
    resp = _call(
        api_env,
        _event("DELETE", "/sites/{id}", path_params={"id": site_id}),
    )
    assert resp["statusCode"] == 200
    assert api_env.registry.get_site(site_id) is None
    assert len(api_env.store.list_history(site_id)) == 1
