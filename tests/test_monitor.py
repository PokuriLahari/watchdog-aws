"""Tests for watchdog.monitor.check_site."""

from datetime import datetime, timezone

import pytest

from watchdog.fetcher import FetchError, FetchResult
from watchdog.hasher import compute_hash
from watchdog.monitor import HistoryEvent, Snapshot, check_site
from watchdog.url_validator import UnsafeURLError

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def now() -> datetime:
    return NOW


def make_lines(count):
    return [f"plain line {index}" for index in range(count)]


def page(lines):
    body = "".join(f"<p>{line}</p>" for line in lines)
    return f"<html><body>{body}</body></html>"


def indented_page(lines):
    body = "\n  ".join(f"<p>{line}</p>" for line in lines)
    return f"<html>\n  <body>\n  {body}\n  </body>\n</html>\n"


class FakeStore:
    """In-memory MonitorStore implementation."""

    def __init__(self):
        self.snapshots = {}
        self.history = []
        self.claimed = set()
        self.released = []
        self.fail_next_save = False

    def get_latest_snapshot(self, site_id):
        return self.snapshots.get(site_id)

    def save_snapshot(self, site_id, snapshot):
        if self.fail_next_save:
            self.fail_next_save = False
            raise RuntimeError("save failed")
        self.snapshots[site_id] = snapshot

    def append_history(self, site_id, event):
        self.history.append((site_id, event))

    def claim_notification(self, site_id, old_hash, new_hash, snapshot_version):
        key = (site_id, snapshot_version, old_hash, new_hash)
        if key in self.claimed:
            return False
        self.claimed.add(key)
        return True

    def release_notification(self, site_id, old_hash, new_hash, snapshot_version):
        key = (site_id, snapshot_version, old_hash, new_hash)
        self.released.append(key)
        self.claimed.discard(key)


class FakeNotifier:
    """Notifier fake that can be told to fail."""

    def __init__(self):
        self.calls = []
        self.attempts = 0
        self.fail = False

    def notify(self, **kwargs):
        self.attempts += 1
        if self.fail:
            raise RuntimeError("notify broken")
        self.calls.append(kwargs)


class FakeFetch:
    """Fetch fake serving scripted HTML pages in order."""

    def __init__(self, pages):
        self.pages = list(pages)
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        return FetchResult(
            final_url=url, status_code=200, html=self.pages.pop(0)
        )


class FailingFetch:
    """Fetch fake that always raises a fixed exception."""

    def __init__(self, exc):
        self.exc = exc

    def __call__(self, url):
        raise self.exc


def run(store, notifier, fetch):
    return check_site(
        "site-1",
        "https://example.com/page",
        store=store,
        notifier=notifier,
        fetch=fetch,
        now=now,
    )


def kinds(store):
    return [event.kind for _, event in store.history]


def test_first_check_saves_baseline_without_notifying():
    store, notifier = FakeStore(), FakeNotifier()
    fetch = FakeFetch([page(make_lines(10))])
    outcome = run(store, notifier, fetch)
    assert outcome.status == "baseline"
    assert outcome.notified is False
    assert outcome.previous_hash is None
    snapshot = store.snapshots["site-1"]
    assert snapshot.content_hash == outcome.content_hash
    assert kinds(store) == ["baseline"]
    assert notifier.calls == []


def test_second_identical_check_is_unchanged_and_writes_nothing():
    store, notifier = FakeStore(), FakeNotifier()
    pages = [page(make_lines(10)), page(make_lines(10))]
    fetch = FakeFetch(pages)
    run(store, notifier, fetch)
    before = list(store.history)
    outcome = run(store, notifier, fetch)
    assert outcome.status == "unchanged"
    assert outcome.notified is False
    assert store.history == before
    assert notifier.calls == []


def test_markup_whitespace_only_difference_is_unchanged():
    store, notifier = FakeStore(), FakeNotifier()
    lines = make_lines(10)
    fetch = FakeFetch([page(lines), indented_page(lines)])
    run(store, notifier, fetch)
    outcome = run(store, notifier, fetch)
    assert outcome.status == "unchanged"
    assert kinds(store) == ["baseline"]
    assert notifier.calls == []


def test_minor_change_notifies_once_and_updates_snapshot():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(100)
    edited = list(base)
    edited[3] = "Updated terms apply"
    fetch = FakeFetch([page(base), page(edited)])
    run(store, notifier, fetch)
    outcome = run(store, notifier, fetch)
    assert outcome.status == "changed"
    assert outcome.notified is True
    assert outcome.classification.value == "minor"
    assert len(notifier.calls) == 1
    call = notifier.calls[0]
    assert call["old_hash"] != call["new_hash"]
    assert call["result"].keyword_hits == ("updated",)
    snapshot = store.snapshots["site-1"]
    assert snapshot.content_hash == compute_hash("\n".join(edited))
    assert kinds(store) == ["baseline", "change"]
    change_event = store.history[-1][1]
    assert change_event.classification == "minor"
    assert change_event.changed_line_count == 2


def test_major_change_notifies():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(10)
    edited = list(base)
    edited[2] = "plain line 2 edited"
    fetch = FakeFetch([page(base), page(edited)])
    run(store, notifier, fetch)
    outcome = run(store, notifier, fetch)
    assert outcome.status == "changed"
    assert outcome.notified is True
    assert outcome.classification.value == "major"
    assert len(notifier.calls) == 1


def test_trivial_change_updates_snapshot_without_notifying():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(100)
    edited = list(base)
    edited[50] = "plain line 50 edited"
    fetch = FakeFetch([page(base), page(edited)])
    run(store, notifier, fetch)
    outcome = run(store, notifier, fetch)
    assert outcome.status == "changed"
    assert outcome.notified is False
    assert outcome.classification.value == "trivial"
    assert notifier.calls == []
    assert store.snapshots["site-1"].content_hash == outcome.content_hash
    assert kinds(store) == ["baseline", "change"]


def test_same_changed_check_run_twice_notifies_only_once():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(100)
    edited = list(base)
    edited[7] = "New sale section"
    fetch = FakeFetch([page(base), page(edited), page(edited)])
    run(store, notifier, fetch)
    first_snapshot = store.snapshots["site-1"]
    run(store, notifier, fetch)
    store.snapshots["site-1"] = first_snapshot
    outcome = run(store, notifier, fetch)
    assert outcome.status == "changed"
    assert outcome.notified is False
    assert len(notifier.calls) == 1
    assert store.snapshots["site-1"].content_hash == outcome.content_hash


def test_save_failure_after_notify_keeps_claim_and_recovers():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(100)
    edited = list(base)
    edited[9] = "Limited discount available"
    fetch = FakeFetch([page(base), page(edited), page(edited)])
    run(store, notifier, fetch)
    store.fail_next_save = True
    with pytest.raises(RuntimeError):
        run(store, notifier, fetch)
    assert len(notifier.calls) == 1
    outcome = run(store, notifier, fetch)
    assert outcome.status == "changed"
    assert outcome.notified is False
    assert len(notifier.calls) == 1
    assert store.snapshots["site-1"].content_hash == outcome.content_hash
    assert kinds(store)[-1] == "change"


def test_notifier_failure_releases_claim_and_retries_next_run():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(100)
    edited = list(base)
    edited[4] = "Prices updated today"
    fetch = FakeFetch([page(base), page(edited), page(edited)])
    run(store, notifier, fetch)
    notifier.fail = True
    outcome = run(store, notifier, fetch)
    assert outcome.status == "error"
    assert "notification failed" in outcome.error
    assert store.snapshots["site-1"].content_hash != outcome.content_hash
    assert kinds(store)[-1] == "error"
    assert store.released
    notifier.fail = False
    outcome = run(store, notifier, fetch)
    assert outcome.status == "changed"
    assert outcome.notified is True
    assert notifier.attempts == 2
    assert len(notifier.calls) == 1
    assert store.snapshots["site-1"].content_hash == outcome.content_hash


def test_fetch_error_leaves_store_untouched_and_records_message():
    store, notifier = FakeStore(), FakeNotifier()
    fetch = FailingFetch(FetchError("connection reset"))
    outcome = run(store, notifier, fetch)
    assert outcome.status == "error"
    assert "FetchError" in outcome.error
    assert "connection reset" in outcome.error
    assert store.snapshots == {}
    assert kinds(store) == ["error"]
    assert store.history[0][1].error == outcome.error
    assert notifier.calls == []


def test_unsafe_url_error_produces_error_and_untouched_snapshot():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(10)
    fetch = FakeFetch([page(base)])
    run(store, notifier, fetch)
    saved = store.snapshots["site-1"]
    failing = FailingFetch(UnsafeURLError("address is not globally routable"))
    outcome = run(store, notifier, failing)
    assert outcome.status == "error"
    assert "UnsafeURLError" in outcome.error
    assert store.snapshots["site-1"] is saved
    assert kinds(store) == ["baseline", "error"]
    assert store.history[-1][1].kind == "error"


def test_change_a_to_b_to_c_notifies_twice():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(100)
    second = list(base)
    second[1] = "New items launched"
    third = list(second)
    third[2] = "Free trial extended"
    fetch = FakeFetch([page(base), page(second), page(third)])
    first = run(store, notifier, fetch)
    second_outcome = run(store, notifier, fetch)
    third_outcome = run(store, notifier, fetch)
    assert first.status == "baseline"
    assert second_outcome.status == "changed"
    assert third_outcome.status == "changed"
    assert len(notifier.calls) == 2
    pairs = [(c["old_hash"], c["new_hash"]) for c in notifier.calls]
    assert pairs[0][1] == pairs[1][0]
    assert pairs[0][0] != pairs[0][1]
    assert pairs[1][0] != pairs[1][1]

class FakeClock:
    """Clock fake returning a distinct UTC datetime per call."""

    def __init__(self):
        self.tick = 0

    def __call__(self):
        self.tick += 1
        return datetime(2026, 1, 1, 0, self.tick, tzinfo=timezone.utc)


def test_a_b_a_b_a_notifies_four_times():
    store, notifier = FakeStore(), FakeNotifier()
    base = make_lines(100)
    changed = list(base)
    changed[6] = "New discount today"
    pages = [page(base), page(changed), page(base), page(changed), page(base)]
    fetch = FakeFetch(pages)
    clock = FakeClock()
    outcomes = [
        check_site(
            "site-1",
            "https://example.com/page",
            store=store,
            notifier=notifier,
            fetch=fetch,
            now=clock,
        )
        for _ in range(5)
    ]
    assert [o.status for o in outcomes] == [
        "baseline", "changed", "changed", "changed", "changed",
    ]
    assert all(
        o.classification.value in ("minor", "major") for o in outcomes[1:]
    )
    assert all(o.notified for o in outcomes[1:])
    assert len(notifier.calls) == 4
    assert store.snapshots["site-1"].content_hash == outcomes[-1].content_hash

