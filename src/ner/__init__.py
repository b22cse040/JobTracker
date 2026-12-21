"""NERModel: a zero-shot named-entity recognizer implementing the 'accurate' pipeline.

This is a self-contained implementation of the coarse-to-fine recognition
approach. It needs only a `ChoiceBackend` — an async
`choose_many(state, instructions, criteria)` returning label distributions. Bring
your own backend, or use the bundled `DecisionBackend`.
"""

from .models.decisions import DecisionBackend, create_backend
from choice_backend import ChoiceBackend
from usage import RequestUsage, Usage
from .model import NERModel, Entity, Result
from .schema import EntityType, Schema
from .segmenter import split_sentences, units

__all__ = [
    "NERModel",
    "Entity",
    "Result",
    "EntityType",
    "Schema",
    "split_sentences",
    "units",
    "ChoiceBackend",
    "DecisionBackend",
    "create_backend",
    "Usage",
    "RequestUsage",
]