"""Append-only JSONL writer for `MailResult` records."""

from __future__ import annotations

import json
from pathlib import Path

from .record import MailResult
from .result_dump import ResultDump


class JSONResultDump(ResultDump):
    """Write one JSON object per line, flushing after each record.

    Opening in append mode means interrupted runs keep everything already
    written, and re-runs add to the file rather than replacing it.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = None

    def dump(self, record: MailResult) -> None:
        handle = self._handle()
        handle.write(json.dumps(record.as_dict(), ensure_ascii=False) + "\n")
        handle.flush()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def __enter__(self) -> "JSONResultDump":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False

    def _handle(self):
        if self._file is None:
            self._file = self.path.open("a", encoding="utf-8")
        return self._file
