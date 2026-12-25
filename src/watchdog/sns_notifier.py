"""SNS-backed notifier implementing the Notifier protocol."""

from watchdog.monitor import ChangeResult


class SnsNotifier:
    """Publish change notifications to an SNS topic."""

    def __init__(self, *, topic_arn: str, sns_client, max_preview_lines: int = 10):
        self.topic_arn = topic_arn
        self.sns = sns_client
        self.max_preview_lines = max_preview_lines

    def notify(
        self,
        *,
        site_id: str,
        url: str,
        result: ChangeResult,
        old_hash: str,
        new_hash: str,
        checked_at: str,
    ) -> None:
        """Publish a plain-text notification for a classified change."""
        subject = f"WatchDog: {result.classification.value} change detected"
        hits = ", ".join(result.keyword_hits) if result.keyword_hits else "none"
        lines = [
            f"URL: {url}",
            f"Classification: {result.classification.value}",
            f"Checked at: {checked_at}",
            f"Changed line count: {result.changed_line_count}",
            f"Keyword hits: {hits}",
            "",
            "Changed lines:",
        ]
        candidates = [
            f"- {line}" for line in result.removed_lines
        ] + [f"+ {line}" for line in result.added_lines]
        shown = 0
        skipped = 0
        for candidate in candidates:
            candidate = candidate[:200]
            if shown < self.max_preview_lines:
                lines.append(candidate)
                shown += 1
            else:
                skipped += 1
        if skipped:
            lines.append(f"... and {skipped} more changed lines")
        self.sns.publish(
            TopicArn=self.topic_arn, Subject=subject, Message="\n".join(lines)
        )
