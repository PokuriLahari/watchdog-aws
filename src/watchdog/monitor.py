"""Core monitoring logic for WatchDog AWS."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from watchdog.classifier import ChangeResult, Classification, classify_change
from watchdog.fetcher import FetchError, fetch_html
from watchdog.hasher import compute_hash
from watchdog.normalizer import normalize_html
from watchdog.url_validator import UnsafeURLError


@dataclass(frozen=True)
class Snapshot:
    """Stored snapshot of a site's normalized text."""

    content_hash: str
    text: str
    fetched_at: str


@dataclass(frozen=True)
class HistoryEvent:
    """History record of one check."""

    kind: str
    checked_at: str
    content_hash: str | None
    previous_hash: str | None
    classification: str | None
    changed_line_count: int | None
    keyword_hits: tuple[str, ...]
    error: str | None


class MonitorStore(Protocol):
    """Persistence interface used by check_site."""

    def get_latest_snapshot(self, site_id: str) -> Snapshot | None: ...

    def save_snapshot(self, site_id: str, snapshot: Snapshot) -> None: ...

    def append_history(self, site_id: str, event: HistoryEvent) -> None: ...

    def claim_notification(
        self, site_id: str, old_hash: str, new_hash: str, snapshot_version: str
    ) -> bool: ...

    def release_notification(
        self, site_id: str, old_hash: str, new_hash: str, snapshot_version: str
    ) -> None: ...


class Notifier(Protocol):
    """Notification interface used by check_site."""

    def notify(
        self,
        *,
        site_id: str,
        url: str,
        result: ChangeResult,
        old_hash: str,
        new_hash: str,
        checked_at: str,
    ) -> None: ...


@dataclass(frozen=True)
class CheckOutcome:
    """Result of one check_site call."""

    status: str
    classification: Classification | None
    notified: bool
    content_hash: str | None
    previous_hash: str | None
    error: str | None


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def check_site(
    site_id: str,
    url: str,
    *,
    store: MonitorStore,
    notifier: Notifier,
    fetch=fetch_html,
    now=_utc_now,
) -> CheckOutcome:
    """Run one check of *url* and persist the outcome."""
    checked_at = now().isoformat()
    try:
        fetched = fetch(url)
    except (FetchError, UnsafeURLError) as exc:
        error = f"{type(exc).__name__}: {exc}"
        store.append_history(
            site_id,
            HistoryEvent(
                "error", checked_at, None, None, None, None, (), error
            ),
        )
        return CheckOutcome("error", None, False, None, None, error)
    text = normalize_html(fetched.html)
    new_hash = compute_hash(text)
    previous = store.get_latest_snapshot(site_id)
    if previous is None:
        store.save_snapshot(site_id, Snapshot(new_hash, text, checked_at))
        store.append_history(
            site_id,
            HistoryEvent(
                "baseline", checked_at, new_hash, None, None, None, (), None
            ),
        )
        return CheckOutcome("baseline", None, False, new_hash, None, None)
    if previous.content_hash == new_hash:
        return CheckOutcome(
            "unchanged", None, False, new_hash, previous.content_hash, None
        )
    result = classify_change(previous.text, text)
    notified = False
    if result.classification in (Classification.MINOR, Classification.MAJOR):
        if store.claim_notification(
            site_id, previous.content_hash, new_hash, previous.fetched_at
        ):
            try:
                notifier.notify(
                    site_id=site_id,
                    url=url,
                    result=result,
                    old_hash=previous.content_hash,
                    new_hash=new_hash,
                    checked_at=checked_at,
                )
            except Exception as exc:
                store.release_notification(
                    site_id, previous.content_hash, new_hash, previous.fetched_at
                )
                error = f"notification failed: {type(exc).__name__}: {exc}"
                store.append_history(
                    site_id,
                    HistoryEvent(
                        "error",
                        checked_at,
                        new_hash,
                        previous.content_hash,
                        None,
                        None,
                        (),
                        error,
                    ),
                )
                return CheckOutcome(
                    "error", None, False, new_hash, previous.content_hash, error
                )
            notified = True
    store.save_snapshot(site_id, Snapshot(new_hash, text, checked_at))
    store.append_history(
        site_id,
        HistoryEvent(
            "change",
            checked_at,
            new_hash,
            previous.content_hash,
            str(result.classification),
            result.changed_line_count,
            result.keyword_hits,
            None,
        ),
    )
    return CheckOutcome(
        "changed", result.classification, notified, new_hash,
        previous.content_hash, None,
    )

