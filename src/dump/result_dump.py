"""The dump contract: persist one `MailResult` at a time."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Iterable

from .record import MailResult


class ResultDump(ABC):
    """Sink for processed-mail records."""

    @abstractmethod
    def dump(self, record: MailResult) -> None:
        """Persist a single record."""

    def dump_many(self, records: Iterable[MailResult]) -> None:
        for record in records:
            self.dump(record)

    def close(self) -> None:
        """Release any open resources; subclasses may override."""
