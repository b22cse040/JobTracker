"""Concurrent pipeline execution for collected mail.

Every message is known before any model call happens, so the whole batch is
dispatched at once with `asyncio.gather` rather than one message at a time.

**Usage attribution needs a backend per mail.** Each message gets its own
Slowburn worker, whose `CostReporter` accumulates only that message's calls, so
the record's cost is exact without any before/after diffing.

**Call volume is capped globally**, not per message: every worker is built on the
same `LimitPool` (see `pipeline.build_limit_pool_for`). Each message fans out to
many model calls internally, so a message-level limit would not bound the
connections actually opened.

Failures are isolated per message: one bad mail never cancels the others, and a
failed message's worker is still stopped.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable, Sequence

from choice_backend import ChoiceBackend
from dump.record import MailResult
from extract import process_mail
from mail import Mail


@dataclass(frozen=True)
class Outcome:
    """The result of processing one message: a record, or the error that stopped it."""

    mail: Mail
    is_sent: bool
    record: MailResult | None = None
    error: BaseException | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.record is not None


BackendFactory = Callable[[], ChoiceBackend]
DoneCallback = Callable[[Outcome], None]


def _close(backend: ChoiceBackend) -> None:
    """Stop a backend's worker, if it has one to stop."""
    close = getattr(backend, "close", None)
    if close is not None:
        close()


async def _process_one(
    mail: Mail, is_sent: bool, factory: BackendFactory, on_done: DoneCallback | None
) -> Outcome:
    backend = factory()
    try:
        record = await process_mail(mail, backend, exclude_sender=is_sent)
        outcome = Outcome(mail=mail, is_sent=is_sent, record=record)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - one mail must not sink the run
        outcome = Outcome(mail=mail, is_sent=is_sent, error=exc)
    finally:
        _close(backend)
    if on_done is not None:
        on_done(outcome)
    return outcome


async def process_all(
    mails: Sequence[tuple[Mail, bool]],
    factory: BackendFactory,
    on_done: DoneCallback | None = None,
) -> list[Outcome]:
    """Run the pipeline over every `(mail, is_sent)` pair concurrently.

    Returns one `Outcome` per input, **in input order** — `gather` preserves
    ordering — so the newest-first order from collection survives even though
    messages finish in an arbitrary order.

    `factory` is called once per message and must return a new, unshared backend.
    `on_done` fires as each message finishes (completion order), for progress
    reporting; it runs on the event loop, so it must not block.
    """
    if not mails:
        return []
    return list(
        await asyncio.gather(
            *(_process_one(mail, sent, factory, on_done) for mail, sent in mails)
        )
    )
