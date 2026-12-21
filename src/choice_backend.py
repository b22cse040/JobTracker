"""The backend contract NERModel drives.

A `ChoiceBackend` turns a batch of questions into a per-fragment label
distribution. NERModel calls `choose_many` at every point it needs Jev (or any
model) to decide: segment classification, window nomination, verification,
boundary refinement, re-typing and propagation all funnel through this one
interface.
"""

from __future__ import annotations

from typing import Protocol


class ChoiceBackend(Protocol):
    """The model interface NERModel calls: returns a label distribution per fragment.

    Parameters
    ----------
    state:
        Optional context — the enclosing sentence (or empty string).
    instructions:
        One question per fragment, e.g. "which option is exactly one complete Person?".
    criteria:
        Maps every answer label to a one-line description (entities plus the
        control labels `none` / `mixed` / `partial` / `NONE`).

    Returns
    -------
    One `{label: probability}` distribution per instruction, in order.
    """

    async def choose_many(
        self, state: str, instructions: list[str], criteria: dict[str, str | None]
    ) -> list[dict[str, float]]: ...