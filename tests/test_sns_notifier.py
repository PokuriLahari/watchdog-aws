"""Tests for watchdog.sns_notifier and the AWS end-to-end flow."""

import json
from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from watchdog.aws_store import AwsMonitorStore
from watchdog.classifier import ChangeResult, Classification
from watchdog.fetcher import FetchResult
from watchdog.monitor import check_site
from watchdog.sns_notifier import SnsNotifier


def make_result(**overrides):
    fields = dict(
        classification=Classification.MINOR,
        added_lines=("New price announced",),
        removed_lines=("Old line here",),
        changed_line_count=2,
        change_ratio=0.02,
        keyword_hits=("price",),
    )
    fields.update(overrides)
    return ChangeResult(**fields)


def result_of(result):
    return result


@pytest.fixture
def aws(monkeypatch):
    """Provide moto-mocked SNS, SQS, S3 and DynamoDB clients."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        sns = boto3.client("sns", region_name="us-east-1")
        sqs = boto3.client("sqs", region_name="us-east-1")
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
        topic = sns.create_topic(Name="watchdog")
        queue = sqs.create_queue(QueueName="alerts")
        topic_arn = topic["TopicArn"]
        queue_url = queue["QueueUrl"]
        queue_arn = sqs.get_queue_attributes(
            QueueUrl=queue_url, AttributeNames=["QueueArn"]
        )["Attributes"]["QueueArn"]
        sns.subscribe(
            TopicArn=topic_arn,
            Protocol="sqs",
            Endpoint=queue_arn,
        )
        yield {
            "sns": sns,
            "sqs": sqs,
            "s3": s3,
            "ddb": ddb,
            "topic_arn": topic_arn,
            "queue_url": queue_url,
        }


def drain_messages(aws):
    """Return every SNS envelope currently sitting on the SQS queue."""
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
                QueueUrl=aws["queue_url"], ReceiptHandle=message["ReceiptHandle"]
            )


def notify(aws, result, **notify_overrides):
    notifier = SnsNotifier(
        topic_arn=aws["topic_arn"], sns_client=aws["sns"]
    )
    fields = dict(
        site_id="site-1",
        url="https://example.com/page",
        result=result,
        old_hash="a" * 64,
        new_hash="b" * 64,
        checked_at="2026-01-01T00:00:00+00:00",
    )
    fields.update(notify_overrides)
    notifier.notify(**fields)
    return drain_messages(aws)


def test_published_subject_and_message(aws):
    envelopes = notify(aws, make_result())
    assert len(envelopes) == 1
    envelope = envelopes[0]
    assert envelope["Subject"] == "WatchDog: minor change detected"
    message = envelope["Message"]
    assert "URL: https://example.com/page" in message
    assert "Classification: minor" in message
    assert "Checked at: 2026-01-01T00:00:00+00:00" in message
    assert "Changed line count: 2" in message
    assert "Keyword hits: price" in message
    assert "- Old line here" in message
    assert "+ New price announced" in message


def test_long_lines_truncated_to_200_characters(aws):
    long_line = "x" * 300
    result = make_result(added_lines=(long_line,))
    envelopes = notify(aws, result)
    message = envelopes[0]["Message"]
    assert ("+ " + long_line[:198]) in message
    assert "x" * 250 not in message


def test_preview_limit_reports_skipped_lines(aws):
    result = make_result(
        removed_lines=("one", "two", "three"),
        added_lines=("four",),
        changed_line_count=4,
    )
    notifier = SnsNotifier(
        topic_arn=aws["topic_arn"], sns_client=aws["sns"], max_preview_lines=3
    )
    notifier.notify(
        site_id="site-1",
        url="https://example.com/page",
        result=result,
        old_hash="a" * 64,
        new_hash="b" * 64,
        checked_at="2026-01-01T00:00:00+00:00",
    )
    message = drain_messages(aws)[0]["Message"]
    assert "- one" in message
    assert "- two" in message
    assert "- three" in message
    assert "+ four" not in message
    assert "... and 1 more changed lines" in message


def test_keyword_hits_none_when_empty(aws):
    result = make_result(keyword_hits=())
    message = notify(aws, result)[0]["Message"]
    assert "Keyword hits: none" in message


def test_sns_error_propagates(aws):
    notifier = SnsNotifier(
        topic_arn="arn:aws:sns:us-east-1:000000000000:missing",
        sns_client=aws["sns"],
    )
    with pytest.raises(Exception):
        notifier.notify(
            site_id="site-1",
            url="https://example.com/page",
            result=make_result(),
            old_hash="a" * 64,
            new_hash="b" * 64,
            checked_at="2026-01-01T00:00:00+00:00",
        )


def make_lines(count):
    return [f"plain line {index}" for index in range(count)]


def page(lines):
    body = "".join(f"<p>{line}</p>" for line in lines)
    return f"<html><body>{body}</body></html>"


class FakeClock:
    """Clock fake returning a distinct UTC datetime per call."""

    def __init__(self):
        self.tick = 0

    def __call__(self):
        self.tick += 5
        return datetime(2026, 1, 1, 0, self.tick, tzinfo=timezone.utc)


class FakeFetch:
    """Fetch fake serving scripted pages in order."""

    def __init__(self, pages):
        self.pages = list(pages)

    def __call__(self, url):
        return FetchResult(
            final_url=url, status_code=200, html=self.pages.pop(0)
        )


def test_end_to_end_baseline_then_change_notifies_once(aws):
    store = AwsMonitorStore(
        bucket="watchdog-test",
        table_name="watchdog",
        s3_client=aws["s3"],
        dynamodb_client=aws["ddb"],
    )
    notifier = SnsNotifier(
        topic_arn=aws["topic_arn"], sns_client=aws["sns"]
    )
    base = make_lines(100)
    changed = list(base)
    changed[8] = "New price for the plan"
    fetch = FakeFetch([page(base), page(changed)])
    clock = FakeClock()
    url = "https://example.com/page"
    first = check_site(
        "site-1", url, store=store, notifier=notifier, fetch=fetch, now=clock
    )
    second = check_site(
        "site-1", url, store=store, notifier=notifier, fetch=fetch, now=clock
    )
    assert first.status == "baseline"
    assert second.status == "changed"
    assert second.notified is True
    envelopes = drain_messages(aws)
    assert len(envelopes) == 1
    assert envelopes[0]["Subject"] == "WatchDog: minor change detected"
    snapshot = store.get_latest_snapshot("site-1")
    assert snapshot.text == "\n".join(changed)
    assert snapshot.content_hash == second.content_hash
