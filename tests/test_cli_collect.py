import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cli.collect import apply_limit, build_query, collect
from cli.parsing import TimeWindow
from mail import Mail
from mail.service import MailService

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)


def mail(uid: str, days_ago: float, subject: str = "s", date_header: str | None = None) -> Mail:
    """A message dated `days_ago` before NOW, or with an explicit Date header."""
    if date_header is not None:
        received = date_header
    else:
        received = (NOW - timedelta(days=days_ago)).strftime("%a, %d %b %Y %H:%M:%S +0000")
    return Mail(id=uid, subject=subject, sender="a@b.c", to="d@e.f", received_at=received, text="body")


class StubService(MailService):
    """Returns a fixed list of mails and records the query/limit it was asked for."""

    def __init__(self, mails: list[Mail]):
        super().__init__()
        self._mails = mails
        self.query = None
        self.limit = None

    def authenticate(self) -> None:
        self._authenticated = True

    def _list_ids(self, query, limit):
        self.query, self.limit = query, limit
        for m in self._mails:
            yield m.id

    def _fetch_raw(self, message_id):
        return {"id": message_id}

    def parse(self, raw):
        return next(m for m in self._mails if m.id == raw["id"])


class BuildQueryTest(unittest.TestCase):
    def test_sender_and_window(self):
        window = TimeWindow(timedelta(days=30))
        self.assertEqual(build_query("a@b.c", window), "from:a@b.c newer_than:30d")

    def test_window_rounds_up_for_sub_day_durations(self):
        window = TimeWindow(timedelta(hours=7))
        self.assertEqual(build_query(None, window), "newer_than:1d")

    def test_no_filters_is_empty(self):
        self.assertEqual(build_query(None, None), "")


class CollectTest(unittest.TestCase):
    def test_filters_out_of_window(self):
        service = StubService([mail("1", 1), mail("2", 10)])
        collection = collect(["INBOX"], {"INBOX": service}, "", TimeWindow(timedelta(days=8)), 0, now=NOW)

        self.assertEqual([m.id for m, _ in collection.mails()], ["1"])
        self.assertEqual(collection.out_of_window(), 1)

    def test_counts_undated_separately(self):
        service = StubService([mail("1", 1), mail("2", 0, date_header="")])
        collection = collect(["INBOX"], {"INBOX": service}, "", TimeWindow(timedelta(days=8)), 0, now=NOW)

        self.assertEqual(collection.undated(), 1)
        self.assertEqual(collection.total(), 1)

    def test_merges_newest_first_across_mailboxes(self):
        inbox = StubService([mail("in-1", 2), mail("in-2", 5)])
        sent = StubService([mail("sent-1", 1), mail("sent-2", 3)])
        collection = collect(
            ["INBOX", "[Gmail]/Sent Mail"],
            {"INBOX": inbox, "[Gmail]/Sent Mail": sent},
            "",
            TimeWindow(timedelta(days=8)),
            0,
            now=NOW,
        )

        self.assertEqual([m.id for m, _ in collection.mails()], ["sent-1", "in-1", "sent-2", "in-2"])

    def test_marks_sent_mail(self):
        inbox = StubService([mail("in-1", 2)])
        sent = StubService([mail("sent-1", 1)])
        collection = collect(
            ["INBOX", "[Gmail]/Sent Mail"],
            {"INBOX": inbox, "[Gmail]/Sent Mail": sent},
            "",
            TimeWindow(timedelta(days=8)),
            0,
            now=NOW,
        )

        flags = {m.id: sent_flag for m, sent_flag in collection.mails()}
        self.assertFalse(flags["in-1"])
        self.assertTrue(flags["sent-1"])

    def test_does_not_cap_per_mailbox(self):
        # --limit applies to the merged stream, so each folder is searched in full.
        inbox = StubService([mail(f"in-{i}", i) for i in range(1, 6)])
        sent = StubService([mail("sent-1", 0.5)])
        collection = collect(
            ["INBOX", "[Gmail]/Sent Mail"],
            {"INBOX": inbox, "[Gmail]/Sent Mail": sent},
            "",
            TimeWindow(timedelta(days=8)),
            2,
            now=NOW,
        )

        self.assertEqual(inbox.limit, 0)
        self.assertEqual(collection.total(), 6)

    def test_passes_query_through(self):
        service = StubService([])
        collect(["INBOX"], {"INBOX": service}, "from:x@y.z newer_than:3d", TimeWindow(timedelta(days=3)), 0, now=NOW)
        self.assertEqual(service.query, "from:x@y.z newer_than:3d")


class ApplyLimitTest(unittest.TestCase):
    def make(self, count: int):
        service = StubService([mail(str(i), i) for i in range(1, count + 1)])
        return collect(["INBOX"], {"INBOX": service}, "", TimeWindow(timedelta(days=30)), 0, now=NOW)

    def test_keeps_newest_n(self):
        selected = apply_limit(self.make(5), 2)
        self.assertEqual([m.id for m, _ in selected], ["1", "2"])

    def test_zero_means_unlimited(self):
        selected = apply_limit(self.make(5), 0)
        self.assertEqual(len(selected), 5)

    def test_negative_means_unlimited(self):
        selected = apply_limit(self.make(5), -1)
        self.assertEqual(len(selected), 5)

    def test_limit_larger_than_available(self):
        selected = apply_limit(self.make(3), 100)
        self.assertEqual(len(selected), 3)

    def test_empty_collection(self):
        service = StubService([])
        collection = collect(["INBOX"], {"INBOX": service}, "", TimeWindow(timedelta(days=1)), 0, now=NOW)
        self.assertEqual(apply_limit(collection, 10), [])


if __name__ == "__main__":
    unittest.main()
