"""Query construction and mail collection for the CLI.

`build_query` turns structured CLI flags into the Gmail-style string the IMAP
transport already understands, and `collect` walks the requested mailboxes,
applies the exact time window, and returns the newest messages first.

The ordering matters: IMAP's `SINCE` is day-granular, so it can only narrow the
search. The precise cutoff is applied here on each message's `Date` header, and
the merged result is sorted by recency before `--limit` is enforced globally
rather than per mailbox.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterator

from mail import Mail, MailService

from .parsing import TimeWindow, is_sent_mailbox, parse_received_at


def build_query(sender: str | None = None, window: TimeWindow | None = None) -> str:
    """Compose an IMAP-facing query string from the structured options.

    Only `from:` and `newer_than:` are emitted: anything the search cannot
    express precisely (sub-day cutoffs) is re-checked in `collect`.
    """
    parts: list[str] = []
    if sender:
        parts.append(f"from:{sender}")
    if window is not None:
        parts.append(f"newer_than:{window.search_days()}d")
    return " ".join(parts)


@dataclass
class MailboxResult:
    """Messages gathered from one mailbox, with per-folder accounting."""

    mailbox: str
    fetched: int = 0
    out_of_window: int = 0
    undated: int = 0
    mails: list[Mail] = field(default_factory=list)


@dataclass
class Collection:
    """The merged, newest-first result of a run across one or more mailboxes."""

    now: datetime
    results: list[MailboxResult]

    def mails(self) -> Iterator[tuple[Mail, bool]]:
        """Yield `(mail, is_sent)` newest first across every mailbox."""
        merged: list[tuple[datetime, Mail, bool]] = []
        for result in self.results:
            sent = is_sent_mailbox(result.mailbox)
            for mail in result.mails:
                received = parse_received_at(mail.received_at)
                # Undated mail is excluded by the window, so it never reaches here;
                # the fallback only guards against a caller bypassing `collect`.
                merged.append((received or self.now, mail, sent))
        merged.sort(key=lambda item: item[0], reverse=True)
        for _, mail, sent in merged:
            yield mail, sent

    def fetched(self) -> int:
        return sum(result.fetched for result in self.results)

    def out_of_window(self) -> int:
        return sum(result.out_of_window for result in self.results)

    def undated(self) -> int:
        return sum(result.undated for result in self.results)

    def total(self) -> int:
        return sum(len(result.mails) for result in self.results)


def collect(
    mailboxes: list[str],
    services: dict[str, MailService],
    query: str,
    window: TimeWindow,
    limit: int,
    now: datetime | None = None,
) -> Collection:
    """Fetch `mailboxes` via their services, keeping only in-window mail.

    Each mailbox is searched for its whole window, not `limit` messages: since
    `--limit` applies to the merged, newest-first stream, capping per mailbox
    would silently drop newer mail from a folder visited later.

    `services` maps a resolved mailbox name to the service already pointed at it.
    """
    now = now or datetime.now(timezone.utc)
    results: list[MailboxResult] = []

    for mailbox in mailboxes:
        service = services[mailbox]
        result = MailboxResult(mailbox=mailbox)
        for mail in service.fetch(query, limit=0):
            received = parse_received_at(mail.received_at)
            result.fetched += 1
            if received is None:
                result.undated += 1
                continue
            if not window.contains(received, now):
                result.out_of_window += 1
                continue
            result.mails.append(mail)
        results.append(result)

    return Collection(now=now, results=results)


def apply_limit(collection: Collection, limit: int) -> list[tuple[Mail, bool]]:
    """Return at most `limit` of the newest messages, or all when limit <= 0."""
    stream = collection.mails()
    if limit <= 0:
        return list(stream)
    selected: list[tuple[Mail, bool]] = []
    for item in stream:
        if len(selected) >= limit:
            break
        selected.append(item)
    return selected
