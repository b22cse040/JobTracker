import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import cli.process as process_module
from cli.process import Outcome, process_all
from mail import Mail
from usage import RequestUsage, Usage


def mail(mail_id: str) -> Mail:
    return Mail(id=mail_id, subject="s", sender="a@b.c", to="d@e.f", received_at=None, text="t")


class FakeBackend:
    """Records each request on its own `usage`, like the real backends."""

    def __init__(self, delay: float = 0.0):
        self.usage = Usage(per_request=[])
        self.delay = delay
        self.closed = False

    async def choose_many(self, state, instructions, criteria):
        if self.delay:
            await asyncio.sleep(self.delay)
        self.usage.per_request.append(RequestUsage("jev-model", 100, 10))
        return [{k: 1.0 / len(criteria) for k in criteria} for _ in instructions]

    def close(self):
        self.closed = True


def make_process_mail(requests_per_mail: int = 2):
    """A stand-in for extract.process_mail that reports the backend's own usage."""

    async def fake(mail_obj, backend, exclude_sender=False):
        for _ in range(requests_per_mail):
            await backend.choose_many("s", ["q"], {"a": None, "b": None})
        return {
            "mail": mail_obj,
            "usage": Usage(per_request=list(backend.usage.per_request)),
            "exclude_sender": exclude_sender,
        }

    return fake


class ProcessAllTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._original = process_module.process_mail

    def tearDown(self):
        process_module.process_mail = self._original

    async def test_empty_input_returns_empty(self):
        self.assertEqual(await process_all([], FakeBackend), [])

    async def test_one_outcome_per_mail(self):
        process_module.process_mail = make_process_mail()
        mails = [(mail(f"m{i}"), False) for i in range(5)]
        outcomes = await process_all(mails, FakeBackend)

        self.assertEqual(len(outcomes), 5)
        self.assertTrue(all(o.ok for o in outcomes))

    async def test_preserves_input_order(self):
        process_module.process_mail = make_process_mail()
        # Staggered delays so completion order differs from input order.
        mails = [(mail(f"m{i}"), False) for i in range(5)]
        outcomes = await process_all(mails, lambda: FakeBackend(delay=0.01 * (5 - len(mails))))

        self.assertEqual([o.mail.id for o in outcomes], [m.id for m, _ in mails])

    async def test_is_sent_flag_is_carried_through(self):
        process_module.process_mail = make_process_mail()
        mails = [(mail("in-1"), False), (mail("sent-1"), True)]
        outcomes = await process_all(mails, FakeBackend)

        self.assertEqual([o.is_sent for o in outcomes], [False, True])
        self.assertTrue(outcomes[1].record["exclude_sender"])
        self.assertFalse(outcomes[0].record["exclude_sender"])

    async def test_usage_is_not_shared_between_mails(self):
        # The reason a backend per mail is required: a shared one would
        # interleave request lists and corrupt per-mail accounting.
        process_module.process_mail = make_process_mail(requests_per_mail=2)
        mails = [(mail(f"m{i}"), False) for i in range(6)]
        outcomes = await process_all(mails, FakeBackend)

        for outcome in outcomes:
            self.assertEqual(len(outcome.record["usage"].per_request), 2)

    async def test_runs_concurrently(self):
        process_module.process_mail = make_process_mail(requests_per_mail=1)
        mails = [(mail(f"m{i}"), False) for i in range(6)]

        async def timed():
            loop = asyncio.get_running_loop()
            start = loop.time()
            await process_all(mails, lambda: FakeBackend(delay=0.05))
            return loop.time() - start

        elapsed = await timed()
        # Six sequential 50ms waits would need ~0.30s; concurrent is ~0.05s.
        self.assertLess(elapsed, 0.20)

    async def test_on_done_fires_once_per_mail(self):
        process_module.process_mail = make_process_mail()
        seen: list[str] = []
        mails = [(mail(f"m{i}"), False) for i in range(4)]
        await process_all(mails, FakeBackend, on_done=lambda o: seen.append(o.mail.id))

        self.assertEqual(sorted(seen), ["m0", "m1", "m2", "m3"])

    async def test_on_done_fires_for_failures_too(self):
        async def flaky(mail_obj, backend, exclude_sender=False):
            if mail_obj.id == "bad":
                raise RuntimeError("boom")
            return {"mail": mail_obj, "usage": Usage(per_request=[]), "exclude_sender": False}

        process_module.process_mail = flaky
        seen: list[str] = []
        await process_all(
            [(mail("ok"), False), (mail("bad"), False)],
            FakeBackend,
            on_done=lambda o: seen.append(o.mail.id),
        )

        self.assertEqual(sorted(seen), ["bad", "ok"])

    async def test_on_done_is_optional(self):
        process_module.process_mail = make_process_mail()
        outcomes = await process_all([(mail("m1"), False)], FakeBackend)
        self.assertEqual(len(outcomes), 1)

    async def test_one_failure_does_not_sink_the_batch(self):
        def factory():
            return FakeBackend()

        async def flaky(mail_obj, backend, exclude_sender=False):
            if mail_obj.id == "bad":
                raise RuntimeError("boom")
            return {"mail": mail_obj, "usage": Usage(per_request=[]), "exclude_sender": exclude_sender}

        process_module.process_mail = flaky
        mails = [(mail("good-1"), False), (mail("bad"), False), (mail("good-2"), False)]
        outcomes = await process_all(mails, factory)

        self.assertEqual(len(outcomes), 3)
        self.assertTrue(outcomes[0].ok)
        self.assertFalse(outcomes[1].ok)
        self.assertTrue(outcomes[2].ok)
        self.assertIn("boom", str(outcomes[1].error))
        self.assertIsNone(outcomes[1].record)

    async def test_cancellation_propagates(self):
        async def cancelled(mail_obj, backend, exclude_sender=False):
            raise asyncio.CancelledError()

        process_module.process_mail = cancelled
        with self.assertRaises(asyncio.CancelledError):
            await process_all([(mail("m1"), False)], FakeBackend)

    async def test_backend_is_closed_after_each_mail(self):
        process_module.process_mail = make_process_mail()
        backends: list[FakeBackend] = []

        def factory():
            backend = FakeBackend()
            backends.append(backend)
            return backend

        await process_all([(mail(f"m{i}"), False) for i in range(3)], factory)

        self.assertEqual(len(backends), 3)
        self.assertTrue(all(b.closed for b in backends))

    async def test_backend_is_closed_even_when_the_mail_fails(self):
        # A leaked worker would keep its pool slot, so cleanup has to be unconditional.
        async def boom(mail_obj, backend, exclude_sender=False):
            raise RuntimeError("boom")

        process_module.process_mail = boom
        backend = FakeBackend()

        outcomes = await process_all([(mail("m"), False)], lambda: backend)

        self.assertFalse(outcomes[0].ok)
        self.assertTrue(backend.closed)


class OutcomeTest(unittest.TestCase):
    def test_ok_requires_record_without_error(self):
        self.assertTrue(Outcome(mail=mail("m"), is_sent=False, record={"x": 1}).ok)

    def test_error_is_not_ok(self):
        self.assertFalse(Outcome(mail=mail("m"), is_sent=False, error=RuntimeError("x")).ok)

    def test_missing_record_is_not_ok(self):
        self.assertFalse(Outcome(mail=mail("m"), is_sent=False).ok)


if __name__ == "__main__":
    unittest.main()
