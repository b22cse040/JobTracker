"""Tests for the two backends: decision (used) and generative (compare only).

Workers are replaced with fakes so these run offline; the point is the request
translation and the probability mapping, not network behaviour.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from expt.generative import GenerativeBackend
from ner.models.decisions import DecisionBackend
from ner.models.prompts import MAX_QUESTIONS


class FakeProbability:
    def __init__(self, value, probability):
        self.value = value
        self.probability = probability


class FakeAnswer:
    def __init__(self, probabilities, name="q0"):
        self.probabilities = probabilities
        self.name = name


class FakeResponse:
    def __init__(self, answers):
        self.answers = answers


class FakeReporter:
    def __init__(self):
        self.calls = []


class FakeLLM:
    """Stands in for SlowBurnLLM: records requests, returns canned answers."""

    model_name = "openai/gpt-6-luna"

    def __init__(self, answer_for=None):
        self.requests = []
        self.llm_requests = []
        self._reporter = FakeReporter()
        self.answer_for = answer_for or (lambda instructions: ["person"] * len(instructions))
        self.stopped = False
        self.content = "{}"

    def get_reporter(self):
        class Future:
            def __init__(self, value):
                self._value = value

            def result(self):
                return self._value

        return Future(self._reporter)

    async def call_decision(self, *, input, questions):
        self.requests.append((input, questions))
        choices = self.answer_for([q["instructions"] for q in questions])
        answers = []
        for index, choice in enumerate(choices):
            probs = [
                FakeProbability(c["value"], 1.0 if c["value"] == choice else 0.0)
                for c in questions[0]["choices"]
            ]
            answers.append(FakeAnswer(probs, name=f"q{index}"))
        self._record_call()
        return FakeResponse(answers)

    async def call_llm(self, *, prompt, system_prompt=None, litellm_params=None):
        self.llm_requests.append(
            {"prompt": prompt, "system": system_prompt, "params": litellm_params}
        )
        self._record_call()
        return self.content

    def _record_call(self):
        self._reporter.calls.append(
            {"model": "gpt-6-luna", "input_tokens": 100, "output_tokens": 5, "cost_usd": 0.0001}
        )

    def stop(self):
        self.stopped = True


CRITERIA = {"person": "a name", "organization": "a company", "none": None}


class DecisionBackendTest(unittest.IsolatedAsyncioTestCase):
    async def test_returns_one_distribution_per_instruction(self):
        backend = DecisionBackend(FakeLLM())
        result = await backend.choose_many("state", ["q1", "q2", "q3"], CRITERIA)

        self.assertEqual(len(result), 3)
        for distribution in result:
            self.assertEqual(set(distribution), set(CRITERIA))

    async def test_distributions_are_normalised(self):
        backend = DecisionBackend(FakeLLM())
        result = await backend.choose_many("state", ["q"], CRITERIA)

        self.assertAlmostEqual(sum(result[0].values()), 1.0)
        self.assertAlmostEqual(result[0]["person"], 1.0)

    async def test_every_instruction_becomes_one_choice_question(self):
        backend = DecisionBackend(FakeLLM())
        await backend.choose_many("sentence", ["q1", "q2"], CRITERIA)

        _, questions = backend.llm.requests[0]
        self.assertEqual([q["instructions"] for q in questions], ["q1", "q2"])
        self.assertTrue(all(q["type"] == "choice" for q in questions))

    async def test_criteria_become_choices_with_descriptions(self):
        backend = DecisionBackend(FakeLLM())
        await backend.choose_many("s", ["q"], CRITERIA)

        choices = backend.llm.requests[0][1][0]["choices"]
        self.assertEqual({c["value"]: c["description"] for c in choices}, CRITERIA)

    async def test_state_is_sent_as_input(self):
        backend = DecisionBackend(FakeLLM())
        await backend.choose_many("the enclosing sentence", ["q"], CRITERIA)
        self.assertEqual(backend.llm.requests[0][0], "the enclosing sentence")

    async def test_empty_state_is_sent_as_empty_string(self):
        backend = DecisionBackend(FakeLLM())
        await backend.choose_many("", ["q"], CRITERIA)
        self.assertEqual(backend.llm.requests[0][0], "")

    async def test_no_instructions_makes_no_request(self):
        backend = DecisionBackend(FakeLLM())
        self.assertEqual(await backend.choose_many("s", [], CRITERIA), [])
        self.assertEqual(backend.llm.requests, [])

    async def test_batches_are_chunked_to_the_question_limit(self):
        backend = DecisionBackend(FakeLLM())
        instructions = [f"q{i}" for i in range(MAX_QUESTIONS + 5)]
        result = await backend.choose_many("s", instructions, CRITERIA)

        self.assertEqual(len(result), len(instructions))
        self.assertEqual(len(backend.llm.requests), 2)
        self.assertEqual(len(backend.llm.requests[0][1]), MAX_QUESTIONS)
        self.assertEqual(len(backend.llm.requests[1][1]), 5)


class AnswerAlignmentTest(unittest.IsolatedAsyncioTestCase):
    async def test_answers_are_matched_by_question_name_not_position(self):
        # A provider returning answers out of order must not scramble labels.
        class ReorderingLLM(FakeLLM):
            async def call_decision(self, *, input, questions):
                response = await super().call_decision(input=input, questions=questions)
                response.answers = tuple(reversed(response.answers))
                return response

        llm = ReorderingLLM(answer_for=lambda instructions: ["person", "organization"])
        backend = DecisionBackend(llm)
        result = await backend.choose_many("s", ["q0", "q1"], CRITERIA)

        self.assertEqual(result[0]["person"], 1.0)
        self.assertEqual(result[1]["organization"], 1.0)


class GenerativeBackendTest(unittest.IsolatedAsyncioTestCase):
    async def test_parses_a_json_label_map_into_one_hot(self):
        llm = FakeLLM()
        llm.content = '{"0": "person", "1": "organization"}'
        backend = GenerativeBackend(llm)
        result = await backend.choose_many("s", ["q0", "q1"], CRITERIA)

        self.assertEqual(result[0]["person"], 1.0)
        self.assertEqual(result[1]["organization"], 1.0)

    async def test_unparseable_response_falls_back_to_uniform(self):
        llm = FakeLLM()
        llm.content = "I cannot answer that."
        backend = GenerativeBackend(llm)
        result = await backend.choose_many("s", ["q"], CRITERIA)

        self.assertAlmostEqual(result[0]["person"], 1.0 / len(CRITERIA))

    async def test_unknown_label_falls_back_to_uniform(self):
        llm = FakeLLM()
        llm.content = '{"0": "not-a-label"}'
        backend = GenerativeBackend(llm)
        result = await backend.choose_many("s", ["q"], CRITERIA)

        self.assertAlmostEqual(result[0]["person"], 1.0 / len(CRITERIA))

    async def test_json_inside_a_code_fence_is_parsed(self):
        llm = FakeLLM()
        llm.content = '```json\n{"0": "none"}\n```'
        backend = GenerativeBackend(llm)
        result = await backend.choose_many("s", ["q"], CRITERIA)

        self.assertEqual(result[0]["none"], 1.0)

    async def test_it_requests_json_output(self):
        llm = FakeLLM()
        backend = GenerativeBackend(llm)
        await backend.choose_many("s", ["q"], CRITERIA)

        self.assertEqual(
            llm.llm_requests[0]["params"], {"response_format": {"type": "json_object"}}
        )

    async def test_no_instructions_makes_no_request(self):
        llm = FakeLLM()
        backend = GenerativeBackend(llm)
        self.assertEqual(await backend.choose_many("s", [], CRITERIA), [])
        self.assertEqual(llm.llm_requests, [])


class UsageTest(unittest.IsolatedAsyncioTestCase):
    async def test_usage_reflects_reported_calls(self):
        backend = DecisionBackend(FakeLLM())
        await backend.choose_many("s", ["q1", "q2"], CRITERIA)

        usage = backend.usage
        self.assertEqual(usage.requests(), 1)
        self.assertEqual(usage.input_tokens(), 100)
        self.assertEqual(usage.output_tokens(), 5)
        self.assertAlmostEqual(usage.cost_usd(), 0.0001)

    async def test_reported_cost_is_used_verbatim(self):
        backend = DecisionBackend(FakeLLM())
        await backend.choose_many("s", ["q"], CRITERIA)
        self.assertAlmostEqual(backend.usage.per_request[0].cost_usd(), 0.0001)

    async def test_usage_is_empty_before_any_call(self):
        backend = DecisionBackend(FakeLLM())
        self.assertEqual(backend.usage.requests(), 0)


class CloseTest(unittest.IsolatedAsyncioTestCase):
    async def test_close_stops_the_worker(self):
        llm = FakeLLM()
        backend = DecisionBackend(llm)
        backend.close()
        self.assertTrue(llm.stopped)


class BuildWorkerRetryTest(unittest.TestCase):
    def test_pool_path_installs_the_same_retry_policy_as_create_llm(self):
        # A worker built from a pool bypasses create_llm, which is where Slowburn
        # installs its retry policy. Without this the pooled worker silently has
        # no retries, so one dropped connection loses the whole message.
        from ner.models.base import _retry_options

        options = _retry_options()
        self.assertGreater(options["num_retries"]["call_decision"], 0)
        self.assertGreater(options["num_retries"]["call_llm"], 0)
        self.assertEqual(options["num_retries"]["*"], 0)
        self.assertTrue(options["retry_on"]["call_decision"])

    def test_decision_retries_exclude_nontransient_errors(self):
        from litellm import BadRequestError

        from ner.models.base import _retry_options

        # An invalid Decisions request cannot be fixed by repeating it.
        self.assertNotIn(BadRequestError, _retry_options()["retry_on"]["call_decision"])


if __name__ == "__main__":
    unittest.main()
