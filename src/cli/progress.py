"""Progress reporting for a concurrent run.

A plain `tqdm` bar cannot be advanced from the event loop safely while it also
renders elapsed time, so the bar is only ever touched from the single task that
consumes results. Each message increments it exactly once as it completes, which
means the bar tracks real progress rather than dispatch progress.
"""

from __future__ import annotations

import sys
import time
from typing import IO

from tqdm import tqdm


class Progress:
    """A tqdm bar wired for async use.

    Parameters
    ----------
    total:
        Number of messages expected.
    stream:
        Where to draw; defaults to stderr so it never mixes with the record log
        printed on stdout.
    disable:
        Turn the bar off (used when output is not a terminal).
    """

    def __init__(self, total: int, stream: IO[str] | None = None, disable: bool = False) -> None:
        self._bar = tqdm(
            total=total,
            desc="processing",
            unit="mail",
            file=stream or sys.stderr,
            disable=disable,
            # Elapsed time is part of the default bar; keep it explicit so the
            # format is stable regardless of tqdm version defaults.
            bar_format=(
                "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt} "
                "[{elapsed} elapsed, {rate_fmt}{postfix}]"
            ),
            dynamic_ncols=True,
        )
        self._started = time.perf_counter()

    def advance(self, detail: str | None = None) -> None:
        """Mark one message finished, optionally showing its label."""
        if detail:
            self._bar.set_postfix_str(detail, refresh=False)
        self._bar.update(1)

    @property
    def elapsed(self) -> float:
        """Seconds since the bar was created."""
        return time.perf_counter() - self._started

    def close(self) -> None:
        self._bar.close()

    def __enter__(self) -> "Progress":
        return self

    def __exit__(self, *exc_info) -> bool:
        self.close()
        return False
