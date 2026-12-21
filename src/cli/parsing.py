"""Parsing for CLI inputs: durations, time windows and mailbox aliases.

These are pure functions with no I/O, so the awkward parts (unit parsing,
timezone handling, alias resolution) can be tested without a mailbox.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

# `m` is minutes here, not months: a CLI duration is a precise window, and
# months are not a fixed length. Use days for longer spans (60d instead of 2m).
_UNIT_SECONDS = {
    "s": 1,
    "m": 60,
    "h": 60 * 60,
    "d": 24 * 60 * 60,
    "w": 7 * 24 * 60 * 60,
}

# Friendly names for the Gmail folders that matter, mapped to their IMAP names.
MAILBOX_ALIASES = {
    "inbox": "INBOX",
    "sent": "[Gmail]/Sent Mail",
    "drafts": "[Gmail]/Drafts",
    "spam": "[Gmail]/Spam",
    "trash": "[Gmail]/Trash",
    "starred": "[Gmail]/Starred",
    "all": "[Gmail]/All Mail",
    "important": "[Gmail]/Important",
}

# Folders whose `From` is the mailbox owner, so their own name is not the subject.
SENT_ALIASES = frozenset({"sent"})


def parse_duration(text: str) -> timedelta:
    """Parse `8d:7h`, `30d`, `90m` or `1w:2d:3h` into a `timedelta`.

    Each colon-separated segment is a number followed by a unit from s/m/h/d/w.
    A bare number is rejected rather than guessed, because silently reading `8`
    as hours or days would quietly change which mail a query returns.
    """
    if not text or not text.strip():
        raise ValueError("duration is empty")

    total = 0
    for raw in text.split(":"):
        part = raw.strip().lower()
        if not part:
            raise ValueError(f"empty segment in duration {text!r}")
        number, unit = part[:-1], part[-1:]
        if unit not in _UNIT_SECONDS:
            raise ValueError(
                f"invalid duration segment {part!r} in {text!r}; "
                f"use a unit of {'/'.join(sorted(_UNIT_SECONDS))} (e.g. 8d:7h)"
            )
        if not number.isdigit():
            raise ValueError(f"invalid number in duration segment {part!r}")
        total += int(number) * _UNIT_SECONDS[unit]

    if total <= 0:
        raise ValueError(f"duration must be positive, got {text!r}")
    return timedelta(seconds=total)


def parse_received_at(value: str | None) -> datetime | None:
    """Parse an RFC 5322 `Date` header into an aware UTC datetime.

    Returns None when the header is missing or unparseable, so callers can decide
    whether an undated message belongs in a time window (it cannot, without a
    timestamp).
    """
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def resolve_mailbox(name: str) -> str:
    """Map a friendly name to its IMAP mailbox, passing exact names through.

    Unknown names are returned unchanged so a custom folder can be addressed by
    its real IMAP path without being listed here.
    """
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("mailbox name is empty")
    return MAILBOX_ALIASES.get(cleaned.casefold(), cleaned)


def is_sent_mailbox(name: str) -> bool:
    """True when `name` refers to a Sent folder (by alias or IMAP path)."""
    cleaned = name.strip().strip('"').casefold()
    if cleaned in SENT_ALIASES:
        return True
    return cleaned.split("/")[-1] in ("sent", "sent mail")


def split_mailboxes(values: list[str]) -> list[str]:
    """Expand repeated or comma-separated `--mail` values, preserving order."""
    names: list[str] = []
    for value in values:
        for piece in value.split(","):
            name = piece.strip()
            if name and name not in names:
                names.append(name)
    if not names:
        raise ValueError("at least one mailbox is required")
    return names


@dataclass(frozen=True)
class TimeWindow:
    """A duration measured back from "now", used to filter mail by Date header.

    IMAP's `SINCE` only has day granularity, so the server-side search is a
    superset and `contains` is the authoritative check.
    """

    duration: timedelta

    def since(self, now: datetime) -> datetime:
        return now - self.duration

    def contains(self, received_at: datetime | None, now: datetime) -> bool:
        if received_at is None:
            return False
        return self.since(now) <= received_at <= now

    def search_days(self) -> int:
        """Whole days to ask the server for, rounded up to the next day.

        Rounding up only widens the server-side search; `contains` still applies
        the exact cutoff, so no message is wrongly included.
        """
        seconds = self.duration.total_seconds()
        return max(1, -(-int(seconds) // (24 * 60 * 60)))
