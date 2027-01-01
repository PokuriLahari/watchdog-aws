"""AWS-backed MonitorStore and site registry adapters."""

import time
from dataclasses import dataclass

from watchdog.monitor import HistoryEvent, Snapshot


MAX_HISTORY_LIMIT = 200


@dataclass(frozen=True)
class Site:
    """A monitored website registered in DynamoDB."""

    site_id: str
    url: str
    enabled: bool
    created_at: str


def _string(value: str) -> dict:
    return {"S": value}


class AwsMonitorStore:
    """MonitorStore implementation backed by S3 and DynamoDB."""

    def __init__(
        self,
        *,
        bucket: str,
        table_name: str,
        s3_client,
        dynamodb_client,
        claim_ttl_seconds: int = 2_592_000,
        clock=time.time,
    ):
        self.bucket = bucket
        self.table_name = table_name
        self.s3 = s3_client
        self.ddb = dynamodb_client
        self.claim_ttl_seconds = claim_ttl_seconds
        self.clock = clock

    def _claim_key(self, site_id, old_hash, new_hash, snapshot_version):
        return {
            "pk": _string(f"SITE#{site_id}"),
            "sk": _string(f"CLAIM#{snapshot_version}#{old_hash}#{new_hash}"),
        }

    def save_snapshot(self, site_id: str, snapshot: Snapshot) -> None:
        """Store the snapshot body in S3, then the pointer in DynamoDB."""
        key = (
            f"snapshots/{site_id}/{snapshot.fetched_at}_"
            f"{snapshot.content_hash[:16]}.txt"
        )
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=snapshot.text.encode("utf-8"),
            ContentType="text/plain; charset=utf-8",
        )
        self.ddb.put_item(
            TableName=self.table_name,
            Item={
                "pk": _string(f"SITE#{site_id}"),
                "sk": _string("LATEST"),
                "content_hash": _string(snapshot.content_hash),
                "fetched_at": _string(snapshot.fetched_at),
                "s3_key": _string(key),
            },
        )

    def get_latest_snapshot(self, site_id: str) -> Snapshot | None:
        """Return the latest snapshot for *site_id*, or None."""
        response = self.ddb.get_item(
            TableName=self.table_name,
            Key={"pk": _string(f"SITE#{site_id}"), "sk": _string("LATEST")},
        )
        item = response.get("Item")
        if not item:
            return None
        obj = self.s3.get_object(
            Bucket=self.bucket, Key=item["s3_key"]["S"]
        )
        text = obj["Body"].read().decode("utf-8")
        return Snapshot(
            item["content_hash"]["S"], text, item["fetched_at"]["S"]
        )

    def append_history(self, site_id: str, event: HistoryEvent) -> None:
        """Append a history item for *site_id*."""
        item = {
            "pk": _string(f"SITE#{site_id}"),
            "sk": _string(f"HIST#{event.checked_at}#{event.kind}"),
        }
        for name, value in (
            ("content_hash", event.content_hash),
            ("previous_hash", event.previous_hash),
            ("classification", event.classification),
            ("error", event.error),
        ):
            if value is not None:
                item[name] = _string(value)
        if event.changed_line_count is not None:
            item["changed_line_count"] = {"N": str(event.changed_line_count)}
        if event.keyword_hits:
            item["keyword_hits"] = {
                "L": [{"S": hit} for hit in event.keyword_hits]
            }
        self.ddb.put_item(TableName=self.table_name, Item=item)

    def list_history(self, site_id: str, limit: int = 50) -> list[HistoryEvent]:
        """Return up to *limit* history events for *site_id*, newest first."""
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_HISTORY_LIMIT
        ):
            raise ValueError(
                f"limit must be an int between 1 and {MAX_HISTORY_LIMIT}"
            )
        kwargs = {
            "TableName": self.table_name,
            "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
            "ExpressionAttributeValues": {
                ":pk": _string(f"SITE#{site_id}"),
                ":prefix": _string("HIST#"),
            },
            "ScanIndexForward": False,
        }
        events: list[HistoryEvent] = []
        while True:
            kwargs["Limit"] = limit - len(events)
            response = self.ddb.query(**kwargs)
            events.extend(self._history_from_item(i) for i in response["Items"])
            if len(events) >= limit:
                return events[:limit]
            last = response.get("LastEvaluatedKey")
            if not last:
                return events
            kwargs["ExclusiveStartKey"] = last

    def _history_from_item(self, item: dict) -> HistoryEvent:
        _, checked_at, kind = item["sk"]["S"].split("#", 2)
        hits = item.get("keyword_hits", {}).get("L", [])
        return HistoryEvent(
            kind=kind,
            checked_at=checked_at,
            content_hash=item.get("content_hash", {}).get("S"),
            previous_hash=item.get("previous_hash", {}).get("S"),
            classification=item.get("classification", {}).get("S"),
            changed_line_count=(
                int(item["changed_line_count"]["N"])
                if "changed_line_count" in item
                else None
            ),
            keyword_hits=tuple(hit["S"] for hit in hits),
            error=item.get("error", {}).get("S"),
        )

    def claim_notification(
        self,
        site_id: str,
        old_hash: str,
        new_hash: str,
        snapshot_version: str,
    ) -> bool:
        """Claim the notification for this transition; True if first caller."""
        key = self._claim_key(site_id, old_hash, new_hash, snapshot_version)
        try:
            self.ddb.put_item(
                TableName=self.table_name,
                Item={
                    **key,
                    "ttl": {
                        "N": str(int(self.clock()) + self.claim_ttl_seconds)
                    },
                },
                ConditionExpression="attribute_not_exists(pk)",
            )
        except self.ddb.exceptions.ConditionalCheckFailedException:
            return False
        return True

    def release_notification(
        self,
        site_id: str,
        old_hash: str,
        new_hash: str,
        snapshot_version: str,
    ) -> None:
        """Release a previously claimed notification."""
        self.ddb.delete_item(
            TableName=self.table_name,
            Key=self._claim_key(site_id, old_hash, new_hash, snapshot_version),
        )


class SiteRegistry:
    """Registry of monitored websites stored in DynamoDB."""

    def __init__(
        self, *, table_name: str, dynamodb_client, page_size: int | None = None
    ):
        self.table_name = table_name
        self.ddb = dynamodb_client
        self.page_size = page_size

    def add_site(
        self, site_id: str, url: str, created_at: str, enabled: bool = True
    ) -> None:
        """Add or overwrite the registry entry for *site_id*."""
        self.ddb.put_item(
            TableName=self.table_name,
            Item={
                "pk": _string("SITES"),
                "sk": _string(f"SITE#{site_id}"),
                "url": _string(url),
                "enabled": {"BOOL": enabled},
                "created_at": _string(created_at),
            },
        )

    def get_site(self, site_id: str) -> Site | None:
        """Return the registry entry for *site_id*, or None."""
        response = self.ddb.get_item(
            TableName=self.table_name,
            Key={"pk": _string("SITES"), "sk": _string(f"SITE#{site_id}")},
        )
        item = response.get("Item")
        return self._site_from_item(item) if item else None

    def list_sites(self, enabled_only: bool = False) -> list[Site]:
        """Return registered sites, optionally only the enabled ones."""
        values = {":pk": _string("SITES")}
        kwargs = {
            "TableName": self.table_name,
            "KeyConditionExpression": "pk = :pk",
            "ExpressionAttributeValues": values,
        }
        if self.page_size is not None:
            kwargs["Limit"] = self.page_size
        if enabled_only:
            kwargs["FilterExpression"] = "enabled = :enabled"
            values[":enabled"] = {"BOOL": True}
        sites: list[Site] = []
        while True:
            response = self.ddb.query(**kwargs)
            sites.extend(
                self._site_from_item(item) for item in response["Items"]
            )
            last = response.get("LastEvaluatedKey")
            if not last:
                return sites
            kwargs["ExclusiveStartKey"] = last

    def remove_site(self, site_id: str) -> None:
        """Delete the registry entry for *site_id*."""
        self.ddb.delete_item(
            TableName=self.table_name,
            Key={"pk": _string("SITES"), "sk": _string(f"SITE#{site_id}")},
        )

    def _site_from_item(self, item: dict) -> Site:
        return Site(
            site_id=item["sk"]["S"].split("#", 1)[1],
            url=item["url"]["S"],
            enabled=item["enabled"]["BOOL"],
            created_at=item["created_at"]["S"],
        )
