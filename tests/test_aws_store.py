"""Tests for watchdog.aws_store using moto."""

from types import SimpleNamespace
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

from watchdog.aws_store import AwsMonitorStore, SiteRegistry
from watchdog.monitor import HistoryEvent, Snapshot


def make_snapshot(text, fetched_at="2026-01-01T00:00:00+00:00", content_hash="h" * 64):
    return Snapshot(content_hash=content_hash, text=text, fetched_at=fetched_at)


def make_event(checked_at, **overrides):
    fields = dict(
        kind="change",
        checked_at=checked_at,
        content_hash="new-hash",
        previous_hash="old-hash",
        classification="minor",
        changed_line_count=3,
        keyword_hits=("price",),
        error=None,
    )
    fields.update(overrides)
    return HistoryEvent(**fields)


@pytest.fixture
def aws(monkeypatch):
    """Provide moto-mocked S3 and DynamoDB clients with a table and bucket."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        ddb = boto3.client("dynamodb", region_name="us-east-1")
        s3.create_bucket(Bucket="watchdog-test")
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
        yield SimpleNamespace(s3=s3, ddb=ddb)


def make_store(aws, **overrides):
    fields = dict(
        bucket="watchdog-test",
        table_name="watchdog",
        s3_client=aws.s3,
        dynamodb_client=aws.ddb,
        claim_ttl_seconds=30,
        clock=lambda: 1000.0,
    )
    fields.update(overrides)
    return AwsMonitorStore(**fields)


def test_snapshot_round_trips_non_ascii_text(aws):
    store = make_store(aws)
    text = "caf\u00e9 costs \u20ac10 today"
    snapshot = make_snapshot(text)
    store.save_snapshot("site-1", snapshot)
    loaded = store.get_latest_snapshot("site-1")
    assert loaded == snapshot


def test_unknown_site_returns_none(aws):
    store = make_store(aws)
    assert store.get_latest_snapshot("missing") is None


def test_second_save_replaces_latest(aws):
    store = make_store(aws)
    first = make_snapshot("first text", fetched_at="2026-01-01T00:00:00+00:00")
    second = make_snapshot(
        "second text",
        fetched_at="2026-01-01T00:05:00+00:00",
        content_hash="f" * 64,
    )
    store.save_snapshot("site-1", first)
    store.save_snapshot("site-1", second)
    assert store.get_latest_snapshot("site-1") == second


def test_s3_object_exists_under_stored_key(aws):
    store = make_store(aws)
    snapshot = make_snapshot("body text")
    store.save_snapshot("site-1", snapshot)
    item = aws.ddb.get_item(
        TableName="watchdog",
        Key={"pk": {"S": "SITE#site-1"}, "sk": {"S": "LATEST"}},
    )["Item"]
    key = item["s3_key"]["S"]
    assert key.startswith("snapshots/site-1/")
    assert key.endswith(".txt")
    head = aws.s3.head_object(Bucket="watchdog-test", Key=key)
    assert head["ContentType"] == "text/plain; charset=utf-8"


def test_history_round_trips_all_fields_and_orders_newest_first(aws):
    store = make_store(aws)
    older = make_event(
        "2026-01-01T00:00:00+00:00",
        keyword_hits=(),
        changed_line_count=None,
        previous_hash=None,
        classification=None,
        error=None,
    )
    newer = make_event("2026-01-01T00:05:00+00:00")
    store.append_history("site-1", older)
    store.append_history("site-1", newer)
    events = store.list_history("site-1")
    assert events == [newer, older]
    assert events[1].keyword_hits == ()
    assert events[1].changed_line_count is None
    assert events[0].keyword_hits == ("price",)
    assert events[0].changed_line_count == 3


def test_list_history_default_limit_is_50(aws):
    store = make_store(aws)
    expected = [
        make_event(f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00")
        for i in range(55)
    ]
    for event in expected:
        store.append_history("site-1", event)
    events = store.list_history("site-1")
    assert len(events) == 50
    assert events == list(reversed(expected))[:50]


def test_list_history_explicit_limit(aws):
    store = make_store(aws)
    expected = [
        make_event(f"2026-01-01T00:00:{i:02d}+00:00") for i in range(10)
    ]
    for event in expected:
        store.append_history("site-1", event)
    events = store.list_history("site-1", limit=3)
    assert events == list(reversed(expected))[:3]


def test_list_history_accepts_max_limit_200(aws):
    store = make_store(aws)
    expected = [
        make_event(f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00")
        for i in range(205)
    ]
    for i in range(0, len(expected), 25):
        requests = [
            {
                "PutRequest": {
                    "Item": {
                        "pk": {"S": "SITE#site-1"},
                        "sk": {"S": f"HIST#{e.checked_at}#{e.kind}"},
                        "content_hash": {"S": e.content_hash},
                        "previous_hash": {"S": e.previous_hash},
                        "classification": {"S": e.classification},
                        "changed_line_count": {"N": str(e.changed_line_count)},
                        "keyword_hits": {
                            "L": [{"S": hit} for hit in e.keyword_hits]
                        },
                    }
                }
            }
            for e in expected[i : i + 25]
        ]
        aws.ddb.batch_write_item(RequestItems={"watchdog": requests})
    events = store.list_history("site-1", limit=200)
    assert len(events) == 200
    assert events == list(reversed(expected))[:200]


@pytest.mark.parametrize(
    "bad_limit", [201, 0, -1, -50, True, False, 10.0, "10", None]
)
def test_list_history_rejects_invalid_limits(aws, bad_limit):
    store = make_store(aws)
    with pytest.raises(ValueError):
        store.list_history("site-1", limit=bad_limit)


def test_list_history_passes_limit_to_dynamodb_query(aws):
    store = make_store(aws)
    for i in range(10):
        store.append_history(
            "site-1", make_event(f"2026-01-01T00:00:{i:02d}+00:00")
        )
    with patch.object(aws.ddb, "query", wraps=aws.ddb.query) as spy:
        events = store.list_history("site-1", limit=4)
    assert len(events) == 4
    assert spy.call_count == 1
    assert spy.call_args.kwargs["Limit"] == 4

    with patch.object(aws.ddb, "query", wraps=aws.ddb.query) as spy:
        store.list_history("site-1")
    assert spy.call_count == 1
    assert spy.call_args.kwargs["Limit"] == 50


def test_list_history_updates_limit_across_pages(aws):
    store = make_store(aws)
    e1 = make_event("2026-01-01T00:00:01+00:00")
    e2 = make_event("2026-01-01T00:00:02+00:00")
    e3 = make_event("2026-01-01T00:00:03+00:00")
    seen_limits: list[int] = []
    pages = [
        {
            "Items": [
                {
                    "pk": {"S": "SITE#site-1"},
                    "sk": {"S": f"HIST#{e3.checked_at}#{e3.kind}"},
                },
                {
                    "pk": {"S": "SITE#site-1"},
                    "sk": {"S": f"HIST#{e2.checked_at}#{e2.kind}"},
                },
            ],
            "LastEvaluatedKey": {
                "pk": {"S": "SITE#site-1"},
                "sk": {"S": f"HIST#{e2.checked_at}#{e2.kind}"},
            },
        },
        {
            "Items": [
                {
                    "pk": {"S": "SITE#site-1"},
                    "sk": {"S": f"HIST#{e1.checked_at}#{e1.kind}"},
                },
            ]
        },
    ]

    def fake_query(**kwargs):
        seen_limits.append(kwargs["Limit"])
        return pages.pop(0)

    with patch.object(aws.ddb, "query", side_effect=fake_query):
        events = store.list_history("site-1", limit=5)
    assert seen_limits == [5, 3]
    assert [e.checked_at for e in events] == [
        e3.checked_at,
        e2.checked_at,
        e1.checked_at,
    ]


def test_claim_true_then_false_and_version_scoped(aws):
    store = make_store(aws)
    assert store.claim_notification("site-1", "old", "new", "v1") is True
    assert store.claim_notification("site-1", "old", "new", "v1") is False
    assert store.claim_notification("site-1", "old", "new", "v2") is True
    store.release_notification("site-1", "old", "new", "v2")
    assert store.claim_notification("site-1", "old", "new", "v2") is True


def test_claim_item_has_ttl_attribute(aws):
    store = make_store(aws)
    store.claim_notification("site-1", "old", "new", "v1")
    item = aws.ddb.get_item(
        TableName="watchdog",
        Key={
            "pk": {"S": "SITE#site-1"},
            "sk": {"S": "CLAIM#v1#old#new"},
        },
    )["Item"]
    assert item["ttl"] == {"N": "1030"}


def test_two_sites_do_not_interfere(aws):
    store = make_store(aws)
    store.save_snapshot("site-1", make_snapshot("text one"))
    assert store.get_latest_snapshot("site-2") is None
    assert store.claim_notification("site-1", "h", "h2", "v") is True
    assert store.claim_notification("site-2", "h", "h2", "v") is True
    assert store.get_latest_snapshot("site-1") == make_snapshot("text one")


def make_registry(aws, page_size=None):
    return SiteRegistry(
        table_name="watchdog",
        dynamodb_client=aws.ddb,
        page_size=page_size,
    )


def test_registry_add_get_remove_and_overwrite(aws):
    registry = make_registry(aws)
    registry.add_site("site-1", "https://example.com/a", "2026-01-01")
    site = registry.get_site("site-1")
    assert site is not None
    assert site.site_id == "site-1"
    assert site.url == "https://example.com/a"
    assert site.enabled is True
    assert site.created_at == "2026-01-01"
    registry.add_site("site-1", "https://example.com/b", "2026-01-02", enabled=False)
    site = registry.get_site("site-1")
    assert site.url == "https://example.com/b"
    assert site.enabled is False
    registry.remove_site("site-1")
    assert registry.get_site("site-1") is None


def test_registry_lists_all_sites_with_pagination(aws):
    registry = make_registry(aws, page_size=2)
    for index in range(30):
        registry.add_site(
            f"site-{index}", f"https://example.com/{index}", "2026-01-01"
        )
    sites = registry.list_sites()
    assert len(sites) == 30
    assert {site.site_id for site in sites} == {
        f"site-{index}" for index in range(30)
    }


def test_registry_enabled_only_filter(aws):
    registry = make_registry(aws)
    registry.add_site("a", "https://example.com/a", "2026-01-01")
    registry.add_site("b", "https://example.com/b", "2026-01-01", enabled=False)
    registry.add_site("c", "https://example.com/c", "2026-01-01")
    all_sites = registry.list_sites()
    assert len(all_sites) == 3
    enabled = registry.list_sites(enabled_only=True)
    assert {site.site_id for site in enabled} == {"a", "c"}
    assert all(site.enabled for site in enabled)
