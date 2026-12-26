"""Tests for watchdog.handler using moto."""

import json

import boto3
import pytest
from moto import mock_aws

from watchdog.aws_store import AwsMonitorStore, SiteRegistry
from watchdog.fetcher import FetchError, FetchResult
from watchdog.handler import lambda_handler, process_sites
from watchdog.monitor import Snapshot
from watchdog.sns_notifier import SnsNotifier

MARKER = "MARKERXYZ789"


def make_lines(count, marker=False):
    lines = [f"plain line {index}" for index in range(count)]
    if marker:
        lines[0] = MARKER + " secret content"
    return lines


def page(lines):
    body = "".join(f"<p>{line}</p>" for line in lines)
    return f"<html><body>{body}</body></html>"


class FakeClock:
    """Clock fake returning a distinct UTC datetime per call."""

    def __init__(self):
        self.tick = 0

    def __call__(self):
        self.tick += 5
        import datetime

        return datetime.datetime(
            2026, 1, 1, 0, self.tick, tzinfo=datetime.timezone.utc
        )


class FakeFetch:
    """Fetch fake serving scripted pages per URL."""

    def __init__(self, pages):
        self.pages = {url: list(items) for url, items in pages.items()}
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        return FetchResult(
            final_url=url, status_code=200, html=self.pages[url].pop(0)
        )


class FailingFetch:
    """Fetch fake raising a fixed exception for chosen URLs."""

    def __init__(self, bad_urls, pages):
        self.bad_urls = set(bad_urls)
        self.good = FakeFetch(pages)

    def __call__(self, url):
        if url in self.bad_urls:
            raise FetchError("upstream refused")
        return self.good(url)


class CrashingStore:
    """Store wrapper that fails get_latest_snapshot for chosen sites."""

    def __init__(self, inner, bad_sites):
        self.inner = inner
        self.bad_sites = set(bad_sites)

    def get_latest_snapshot(self, site_id):
        if site_id in self.bad_sites:
            raise RuntimeError("dynamo unavailable")
        return self.inner.get_latest_snapshot(site_id)

    def save_snapshot(self, site_id, snapshot):
        return self.inner.save_snapshot(site_id, snapshot)

    def append_history(self, site_id, event):
        return self.inner.append_history(site_id, event)

    def claim_notification(self, *args, **kwargs):
        return self.inner.claim_notification(*args, **kwargs)

    def release_notification(self, *args, **kwargs):
        return self.inner.release_notification(*args, **kwargs)


class FakeContext:
    """Lambda context fake with plenty of remaining time."""

    def get_remaining_time_in_millis(self):
        return 600_000


def url_for(site_id):
    return f"https://example.com/{site_id}"


@pytest.fixture
def aws(monkeypatch):
    """Provide moto-mocked AWS resources and adapter objects."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        ddb = boto3.client("dynamodb", region_name="us-east-1")
        sns = boto3.client("sns", region_name="us-east-1")
        sqs = boto3.client("sqs", region_name="us-east-1")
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
        topic_arn = sns.create_topic(Name="watchdog")["TopicArn"]
        queue_url = sqs.create_queue(QueueName="alerts")["QueueUrl"]
        queue_arn = sqs.get_queue_attributes(
            QueueUrl=queue_url, AttributeNames=["QueueArn"]
        )["Attributes"]["QueueArn"]
        sns.subscribe(TopicArn=topic_arn, Protocol="sqs", Endpoint=queue_arn)
        registry = SiteRegistry(
            table_name="watchdog", dynamodb_client=ddb
        )
        store = AwsMonitorStore(
            bucket="watchdog-test",
            table_name="watchdog",
            s3_client=s3,
            dynamodb_client=ddb,
        )
        notifier = SnsNotifier(topic_arn=topic_arn, sns_client=sns)
        yield {
            "registry": registry,
            "store": store,
            "notifier": notifier,
            "sqs": sqs,
            "queue_url": queue_url,
            "topic_arn": topic_arn,
        }


def register_sites(aws, enabled=("site-1", "site-2"), disabled=()):
    for site_id in enabled + disabled:
        enabled_flag = site_id not in disabled
        aws["registry"].add_site(
            site_id, url_for(site_id), "2026-01-01", enabled=enabled_flag
        )


def baseline_pages(marker_sites=()):
    pages = {}
    for site_id in ("site-1", "site-2"):
        marker = site_id in marker_sites
        pages[url_for(site_id)] = [page(make_lines(100, marker=marker))]
    return pages


def run(aws, fetch, store=None):
    return process_sites(
        registry=aws["registry"],
        store=store or aws["store"],
        notifier=aws["notifier"],
        fetch=fetch,
        now=FakeClock(),
    )


def drain_messages(aws):
    """Return every SNS envelope currently on the queue."""
    envelopes = []
    while True:
        response = aws["sqs"].receive_message(
            QueueUrl=aws["queue_url"], MaxNumberOfMessages=10
        )
        messages = response.get("Messages", [])
        if not messages:
            return envelopes
        for message in messages:
            envelopes.append(json.loads(message["Body"]))
            aws["sqs"].delete_message(
                QueueUrl=aws["queue_url"],
                ReceiptHandle=message["ReceiptHandle"],
            )


def test_only_enabled_sites_are_checked(aws):
    register_sites(aws, disabled=("site-3",))
    summary = run(aws, FakeFetch(baseline_pages()))
    assert summary["checked"] == 2
    assert summary["skipped"] == 0
    assert [result["site_id"] for result in summary["results"]] == [
        "site-1",
        "site-2",
    ]
    assert all(
        result["status"] == "baseline" for result in summary["results"]
    )
    assert drain_messages(aws) == []


def test_second_run_with_keyword_change_notifies_once(aws):
    register_sites(aws)
    changed_lines = make_lines(100)
    changed_lines[4] = "New price for the plan"
    pages = baseline_pages()
    pages[url_for("site-1")] = [
        page(make_lines(100)),
        page(changed_lines),
    ]
    pages[url_for("site-2")] = [page(make_lines(100)), page(make_lines(100))]
    fetch = FakeFetch(pages)
    first = run(aws, fetch)
    assert all(
        result["status"] == "baseline" for result in first["results"]
    )
    second = run(aws, fetch)
    statuses = {
        result["site_id"]: result["status"]
        for result in second["results"]
    }
    assert statuses == {"site-1": "changed", "site-2": "unchanged"}
    changed = next(
        result
        for result in second["results"]
        if result["site_id"] == "site-1"
    )
    assert changed["classification"] == "minor"
    assert changed["notified"] is True
    envelopes = drain_messages(aws)
    assert len(envelopes) == 1
    snapshot = aws["store"].get_latest_snapshot("site-1")
    assert snapshot.text == "\n".join(changed_lines)


def test_fetch_error_records_error_but_other_site_completes(aws):
    register_sites(aws)
    pages = baseline_pages()
    fetch = FailingFetch([url_for("site-1")], pages)
    summary = run(aws, fetch)
    by_site = {result["site_id"]: result for result in summary["results"]}
    assert by_site["site-1"]["status"] == "error"
    assert "FetchError" in by_site["site-1"]["error"]
    assert by_site["site-2"]["status"] == "baseline"
    assert summary["checked"] == 2
    assert aws["store"].get_latest_snapshot("site-1") is None


def test_store_crash_is_recorded_and_does_not_stop_others(aws):
    register_sites(aws)
    summary = run(
        aws,
        FakeFetch(baseline_pages()),
        store=CrashingStore(aws["store"], {"site-1"}),
    )
    by_site = {result["site_id"]: result for result in summary["results"]}
    assert by_site["site-1"]["status"] == "crashed"
    assert "RuntimeError" in by_site["site-1"]["error"]
    assert by_site["site-2"]["status"] == "baseline"
    assert summary["checked"] == 1


def test_time_guard_skips_remaining_sites(aws):
    register_sites(aws)
    summary = process_sites(
        registry=aws["registry"],
        store=aws["store"],
        notifier=aws["notifier"],
        fetch=FakeFetch(baseline_pages()),
        now=FakeClock(),
        time_left_ms=lambda: 1_000,
        min_time_left_ms=30_000,
    )
    assert summary["checked"] == 0
    assert summary["skipped"] == 2
    assert [result["status"] for result in summary["results"]] == [
        "skipped",
        "skipped",
    ]
    assert aws["store"].get_latest_snapshot("site-1") is None


def test_logs_contain_site_id_and_status_but_never_page_text(
    aws, caplog
):
    import logging

    register_sites(aws)
    pages = baseline_pages(marker_sites=("site-1",))
    with caplog.at_level(logging.INFO):
        run(aws, FakeFetch(pages))
    texts = [record.getMessage() for record in caplog.records]
    assert any("site_checked" in text and '"site_id": "site-1"' in text
               for text in texts)
    assert any("run_summary" in text for text in texts)
    assert any('"duration_ms"' in text for text in texts)
    for text in texts:
        assert MARKER not in text
        assert url_for("site-1") not in text
    for record in caplog.records:
        assert MARKER not in str(record.__dict__)


def test_lambda_handler_raises_for_missing_environment_variable(
    aws, monkeypatch
):
    monkeypatch.setenv("BUCKET_NAME", "watchdog-test")
    monkeypatch.setenv("TABLE_NAME", "watchdog")
    monkeypatch.delenv("TOPIC_ARN", raising=False)
    with pytest.raises(RuntimeError, match="TOPIC_ARN"):
        lambda_handler({}, FakeContext())


def test_lambda_handler_end_to_end(aws, monkeypatch):
    monkeypatch.setenv("BUCKET_NAME", "watchdog-test")
    monkeypatch.setenv("TABLE_NAME", "watchdog")
    monkeypatch.setenv("TOPIC_ARN", aws["topic_arn"])
    register_sites(aws)
    monkeypatch.setattr("watchdog.handler._FETCH", FakeFetch(baseline_pages()))
    monkeypatch.setattr("watchdog.handler._CLIENTS", {})
    summary = lambda_handler({}, FakeContext())
    assert summary["checked"] == 2
    assert summary["skipped"] == 0
    assert all(
        result["status"] == "baseline" for result in summary["results"]
    )
    assert drain_messages(aws) == []
    snapshot = aws["store"].get_latest_snapshot("site-2")
    assert isinstance(snapshot, Snapshot)
