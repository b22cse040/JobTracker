"""The mail contract: authenticate, list messages, fetch them, parse to text.

`fetch` owns that order so subclasses only supply transport specifics: which ids
match, how a raw message is downloaded, and how it becomes a `Mail`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from itertools import islice
from typing import Iterator

from .message import Mail


class MailService(ABC):
    """Auth + fetching + parsing for one mailbox."""

    def __init__(self) -> None:
        self._authenticated = False

    @abstractmethod
    def authenticate(self) -> None:
        """Acquire credentials; called lazily by `fetch` on first use."""

    @abstractmethod
    def _list_ids(self, query: str, limit: int) -> Iterator[str]:
        """Yield message ids matching `query`; all of them when `limit <= 0`."""

    @abstractmethod
    def _fetch_raw(self, message_id: str) -> dict:
        """Download one message in the provider's native representation."""

    @abstractmethod
    def parse(self, raw: dict) -> Mail:
        """Turn a raw message into plain-text `Mail`."""

    def fetch(self, query: str, limit: int) -> Iterator[Mail]:
        """Authenticate if needed, then yield parsed messages.

        `limit <= 0` means every match. Otherwise at most `limit` are yielded.
        """
        if not self._authenticated:
            self.authenticate()
        ids = self._list_ids(query, limit)
        for message_id in ids if limit <= 0 else islice(ids, limit):
            yield self.parse(self._fetch_raw(message_id))

    def close(self) -> None:
        """Release transport resources; subclasses may override."""
