import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cli.parsing import (
    MAILBOX_ALIASES,
    TimeWindow,
    is_sent_mailbox,
    parse_duration,
    parse_received_at,
    resolve_mailbox,
    split_mailboxes,
)

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)


class ParseDurationTest(unittest.TestCase):
    def test_compound_duration(self):
        self.assertEqual(parse_duration("8d:7h"), timedelta(days=8, hours=7))

    def test_single_unit(self):
        self.assertEqual(parse_duration("30d"), timedelta(days=30))
        self.assertEqual(parse_duration("90m"), timedelta(minutes=90))
        self.assertEqual(parse_duration("45s"), timedelta(seconds=45))
        self.assertEqual(parse_duration("2w"), timedelta(weeks=2))

    def test_three_segments(self):
        self.assertEqual(parse_duration("1w:2d:3h"), timedelta(weeks=1, days=2, hours=3))

    def test_case_and_whitespace_insensitive(self):
        self.assertEqual(parse_duration(" 8D : 7H "), timedelta(days=8, hours=7))

    def test_rejects_bare_number(self):
        # Guessing a unit here would silently change which mail a query returns.
        with self.assertRaises(ValueError):
            parse_duration("8")

    def test_rejects_unknown_unit(self):
        with self.assertRaises(ValueError):
            parse_duration("8x")

    def test_rejects_missing_number(self):
        with self.assertRaises(ValueError):
            parse_duration("d")

    def test_rejects_empty_and_trailing_segment(self):
        for text in ("", "   ", "8d:", ":8d"):
            with self.assertRaises(ValueError, msg=text):
                parse_duration(text)

    def test_rejects_negative_and_zero(self):
        for text in ("0d", "0h:0m"):
            with self.assertRaises(ValueError, msg=text):
                parse_duration(text)


class ParseReceivedAtTest(unittest.TestCase):
    def test_converts_offset_to_utc(self):
        parsed = parse_received_at("Tue, 10 Nov 2026 12:54:54 +0530")
        self.assertEqual(parsed, datetime(2026, 11, 10, 7, 24, 54, tzinfo=timezone.utc))

    def test_naive_date_is_assumed_utc(self):
        parsed = parse_received_at("Mon, 10 Nov 2026 10:00:00")
        self.assertEqual(parsed.tzinfo, timezone.utc)

    def test_missing_and_garbage_return_none(self):
        for value in (None, "", "garbage", "not a date"):
            self.assertIsNone(parse_received_at(value), value)


class MailboxTest(unittest.TestCase):
    def test_aliases_resolve(self):
        self.assertEqual(resolve_mailbox("inbox"), "INBOX")
        self.assertEqual(resolve_mailbox("sent"), "[Gmail]/Sent Mail")
        self.assertEqual(resolve_mailbox("SENT"), "[Gmail]/Sent Mail")

    def test_unknown_name_passes_through(self):
        self.assertEqual(resolve_mailbox("[Gmail]/Custom Folder"), "[Gmail]/Custom Folder")

    def test_empty_name_raises(self):
        with self.assertRaises(ValueError):
            resolve_mailbox("  ")

    def test_sent_detection_covers_alias_and_path(self):
        for name in ("sent", "Sent", "[Gmail]/Sent Mail", "Something/Sent"):
            self.assertTrue(is_sent_mailbox(name), name)

    def test_non_sent_folders(self):
        for name in ("inbox", "INBOX", "[Gmail]/All Mail", "[Gmail]/Drafts", "Sentimental"):
            self.assertFalse(is_sent_mailbox(name), name)

    def test_every_alias_round_trips(self):
        for alias, imap_name in MAILBOX_ALIASES.items():
            self.assertEqual(resolve_mailbox(alias), imap_name)


class SplitMailboxesTest(unittest.TestCase):
    def test_separate_values(self):
        self.assertEqual(split_mailboxes(["inbox", "sent"]), ["inbox", "sent"])

    def test_comma_separated(self):
        self.assertEqual(split_mailboxes(["inbox,sent"]), ["inbox", "sent"])

    def test_mixed_and_deduplicated(self):
        self.assertEqual(split_mailboxes(["inbox", "sent,inbox"]), ["inbox", "sent"])

    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            split_mailboxes([])
        with self.assertRaises(ValueError):
            split_mailboxes([",", "  "])


class TimeWindowTest(unittest.TestCase):
    def test_contains_inside(self):
        window = TimeWindow(parse_duration("8d:7h"))
        self.assertTrue(window.contains(NOW - timedelta(days=3), NOW))

    def test_rejects_older_than_window(self):
        window = TimeWindow(parse_duration("8d:7h"))
        self.assertFalse(window.contains(NOW - timedelta(days=9), NOW))

    def test_rejects_future(self):
        window = TimeWindow(parse_duration("1d"))
        self.assertFalse(window.contains(NOW + timedelta(hours=1), NOW))

    def test_rejects_missing_timestamp(self):
        self.assertFalse(TimeWindow(timedelta(days=1)).contains(None, NOW))

    def test_boundary_is_inclusive(self):
        window = TimeWindow(timedelta(days=8))
        self.assertTrue(window.contains(NOW - timedelta(days=8), NOW))

    def test_search_days_rounds_up(self):
        # 8d:7h needs 9 whole days server-side so the newest day is never missed.
        self.assertEqual(TimeWindow(parse_duration("8d:7h")).search_days(), 9)
        self.assertEqual(TimeWindow(parse_duration("30d")).search_days(), 30)
        self.assertEqual(TimeWindow(parse_duration("7h")).search_days(), 1)


if __name__ == "__main__":
    unittest.main()
