"""Lambda entry point and per-site batch driver."""

import json
import logging
import os
import time
from datetime import datetime, timezone

import boto3

from watchdog.aws_store import AwsMonitorStore, SiteRegistry
from watchdog.fetcher import fetch_html
from watchdog.monitor import MonitorStore, Notifier, check_site
from watchdog.sns_notifier import SnsNotifier

_FETCH = fetch_html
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
    """Build the registry, store and notifier from environment variables."""
    for name in ("BUCKET_NAME", "TABLE_NAME", "TOPIC_ARN"):
        if not os.environ.get(name):
            raise RuntimeError(f"missing required environment variable: {name}")
    bucket = os.environ["BUCKET_NAME"]
    table = os.environ["TABLE_NAME"]
    topic = os.environ["TOPIC_ARN"]
    store = AwsMonitorStore(
        bucket=bucket,
        table_name=table,
        s3_client=_client("s3"),
        dynamodb_client=_client("dynamodb"),
    )
    registry = SiteRegistry(
        table_name=table, dynamodb_client=_client("dynamodb")
    )
    notifier = SnsNotifier(topic_arn=topic, sns_client=_client("sns"))
    return registry, store, notifier


def _log_json(log: logging.Logger, payload: dict) -> None:
    """Emit one structured JSON log line."""
    log.info(json.dumps(payload))


def process_sites(
    *,
    registry: SiteRegistry,
    store: MonitorStore,
    notifier: Notifier,
    fetch=fetch_html,
    now=_utc_now,
    time_left_ms=lambda: float("inf"),
    min_time_left_ms: int = 30_000,
    log=_LOGGER,
) -> dict:
    """Check every enabled site sequentially and return a summary."""
    sites = registry.list_sites(enabled_only=True)
    checked = 0
    skipped = 0
    results = []
    for index, site in enumerate(sites):
        if time_left_ms() < min_time_left_ms:
            remaining = sites[index:]
            skipped = len(remaining)
            log.warning(
                "stopping early; skipping %d sites for lack of time", skipped
            )
            for remaining_site in remaining:
                results.append(
                    {
                        "site_id": remaining_site.site_id,
                        "status": "skipped",
                        "classification": None,
                        "notified": False,
                        "error": None,
                    }
                )
            break
        started = time.monotonic()
        error = None
        status = "crashed"
        classification = None
        notified = False
        try:
            outcome = check_site(
                site.site_id,
                site.url,
                store=store,
                notifier=notifier,
                fetch=fetch,
                now=now,
            )
            checked += 1
            status = outcome.status
            classification = (
                outcome.classification.value
                if outcome.classification is not None
                else None
            )
            notified = outcome.notified
            error = outcome.error
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            log.error("site check crashed: %s", error)
        duration_ms = round((time.monotonic() - started) * 1000, 3)
        results.append(
            {
                "site_id": site.site_id,
                "status": status,
                "classification": classification,
                "notified": notified,
                "error": error,
            }
        )
        _log_json(
            log,
            {
                "event": "site_checked",
                "site_id": site.site_id,
                "status": status,
                "classification": classification,
                "notified": notified,
                "duration_ms": duration_ms,
                "error": error,
            },
        )
    summary = {"checked": checked, "skipped": skipped, "results": results}
    _log_json(
        log,
        {
            "event": "run_summary",
            "checked": checked,
            "skipped": skipped,
        },
    )
    return summary


def lambda_handler(event, context) -> dict:
    """Lambda entry point: check all enabled sites once."""
    registry, store, notifier = _build_dependencies()
    return process_sites(
        registry=registry,
        store=store,
        notifier=notifier,
        fetch=_FETCH,
        time_left_ms=context.get_remaining_time_in_millis,
    )
