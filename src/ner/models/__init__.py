"""Model backends that satisfy the `ChoiceBackend` protocol in `src.choice_backend`.

`prompts.py` holds the provider-agnostic prompt surface. `decisions.py` is the
backend the pipeline uses. The generative comparison backend lives in
`expt/generative.py`: it is experiment code, not a product backend.
"""

from .base import SlowBurnBacked
from .decisions import DecisionBackend, create_backend
from .prompts import (
    MIXED_DESC,
    NONE_DESC,
    PARTIAL_DESC,
    SEGMENT_INSTRUCTION,
    VOTE_SUFFIXES,
)

__all__ = [
    "DecisionBackend",
    "SlowBurnBacked",
    "create_backend",
    "NONE_DESC",
    "MIXED_DESC",
    "PARTIAL_DESC",
    "SEGMENT_INSTRUCTION",
    "VOTE_SUFFIXES",
]
