import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pydantic import ValidationError

from lifecycle import (
    ACTION_INSTRUCTION,
    APPLIED,
    INTERVIEW,
    LifecycleDecision,
    NOT_RELEVANT,
    STATUS_INSTRUCTION,
    classify_lifecycle,
)
from pipeline import invoke_with
from usage import Usage


class StubBackend:
    """Returns canned distributions and records every question batch."""

    def __init__(self, status_probs: dict[str, float], action_probs: dict[str, float] | None = None):
        self.status_probs = status_probs
        self.action_probs = action_probs
        self.calls: list[list[str]] = []
        self.usage = Usage(per_request=[])

    async def choose_many(self, state, instructions, criteria):
        self.calls.append(list(instructions))
        if instructions == [STATUS_INSTRUCTION]:
            return [dict(self.status_probs)]
        if instructions == [ACTION_INSTRUCTION]:
            return [dict(self.action_probs or {})]
        raise AssertionError(f"unexpected instructions: {instructions}")


class LifecycleDecisionTest(unittest.TestCase):
    def test_rejects_unknown_status(self):
        with self.assertRaises(ValidationError):
            LifecycleDecision(status="Not-A-Status", action_required=False, probability=0.5)

    def test_rejects_out_of_range_probability(self):
        with self.assertRaises(ValidationError):
            LifecycleDecision(status=APPLIED, action_required=False, probability=1.5)
        with self.assertRaises(ValidationError):
            LifecycleDecision(status=APPLIED, action_required=False, probability=-0.1)

    def test_is_immutable(self):
        decision = LifecycleDecision(status=APPLIED, action_required=False, probability=0.5)
        with self.assertRaises(ValidationError):
            decision.status = INTERVIEW

    def test_relevance_follows_status(self):
        relevant = LifecycleDecision(status=APPLIED, action_required=False, probability=0.5)
        irrelevant = LifecycleDecision(status=NOT_RELEVANT, action_required=False, probability=0.5)
        self.assertTrue(relevant.is_relevant)
        self.assertFalse(irrelevant.is_relevant)


class ClassifyLifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_not_relevant_forces_action_false_without_a_second_call(self):
        backend = StubBackend({NOT_RELEVANT: 0.9, APPLIED: 0.1})
        decision = await classify_lifecycle(backend, "newsletter")

        self.assertEqual(decision.status, NOT_RELEVANT)
        self.assertFalse(decision.action_required)
        self.assertFalse(decision.is_relevant)
        self.assertAlmostEqual(decision.probability, 0.9)
        self.assertEqual(len(backend.calls), 1)

    async def test_action_required_is_asked_for_interview(self):
        backend = StubBackend({INTERVIEW: 0.8, APPLIED: 0.2}, {"yes": 0.9, "no": 0.1})
        decision = await classify_lifecycle(backend, "interview invite")

        self.assertEqual(decision.status, INTERVIEW)
        self.assertTrue(decision.action_required)
        self.assertEqual(backend.calls[1], [ACTION_INSTRUCTION])

    async def test_applied_never_asks_for_action(self):
        backend = StubBackend({APPLIED: 0.95})
        decision = await classify_lifecycle(backend, "application received")

        self.assertEqual(decision.status, APPLIED)
        self.assertFalse(decision.action_required)
        self.assertEqual(len(backend.calls), 1)


class InvokeWithTest(unittest.IsolatedAsyncioTestCase):
    async def test_not_relevant_short_circuits_before_ner(self):
        backend = StubBackend({NOT_RELEVANT: 1.0})
        result = await invoke_with(backend, "an unrelated message")

        self.assertEqual(result.status, NOT_RELEVANT)
        self.assertFalse(result.is_relevant)
        self.assertEqual(result.entities, [])
        self.assertEqual(len(backend.calls), 1)


if __name__ == "__main__":
    unittest.main()
