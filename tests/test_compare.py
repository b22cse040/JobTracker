"""Tests for compare.py: target definitions and key routing.

The measurement itself calls real APIs, so only the parts that decide *which* key
goes to which provider are unit-tested — that routing is where a mistake is
silent and expensive (a TypeSafe key sent to OpenAI).
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "expt"))

import compare
from usage import RequestUsage, Usage


class TargetsTest(unittest.TestCase):
    def test_default_comparison_is_the_two_decision_backends(self):
        labels = [compare.label_of(t) for t in compare.TARGETS]
        self.assertEqual(
            labels,
            ["GPT-6-Luna (Decisions)", "TypeSafe Jev (Decisions)"],
        )

    def test_generative_is_opt_in(self):
        # Off by default: the comparison of record is decisions vs decisions.
        self.assertNotIn(compare.GENERATIVE_TARGET, compare.TARGETS)
        self.assertEqual(compare.GENERATIVE_TARGET.method, "generative")

    def test_default_targets_are_all_decision(self):
        self.assertTrue(all(t.method == "decision" for t in compare.TARGETS))

    def test_every_method_has_a_factory(self):
        for target in compare.TARGETS + (compare.GENERATIVE_TARGET,):
            self.assertIn(target.method, compare.FACTORIES)


class KeyForTest(unittest.TestCase):
    class FakeRegistry:
        def __init__(self, keys):
            self.keys = keys

        def get_api_key(self, name):
            return self.keys.get(name)

    def test_reads_the_named_api_key_from_the_registry(self):
        registry = self.FakeRegistry({"openai": "sk-openai", "typesafe": "apikey-ts"})
        with mock.patch.object(compare, "open_registry", return_value=registry):
            self.assertEqual(compare.key_for("openai"), "sk-openai")
            self.assertEqual(compare.key_for("typesafe"), "apikey-ts")

    def test_an_unregistered_provider_has_no_key(self):
        registry = self.FakeRegistry({})
        with mock.patch.object(compare, "open_registry", return_value=registry):
            self.assertIsNone(compare.key_for("openai"))
            self.assertIsNone(compare.key_for("typesafe"))


class ParserTest(unittest.TestCase):
    def test_defaults_to_the_bundled_sample(self):
        args = compare.build_parser().parse_args([])
        self.assertIsNone(args.mail)
        self.assertEqual(args.limit, 40)
        self.assertEqual(args.runs, 1)

    def test_parses_mail_args(self):
        args = compare.build_parser().parse_args(
            ["--mail", "inbox", "sent", "--time", "7d", "--limit", "40", "--runs", "2"]
        )
        self.assertEqual(args.mail, ["inbox", "sent"])
        self.assertEqual(args.window, "7d")
        self.assertEqual(args.limit, 40)
        self.assertEqual(args.runs, 2)


class CollectTextsTest(unittest.TestCase):
    def test_sample_mode_returns_one_mail(self):
        args = compare.build_parser().parse_args([])
        mails, where = compare.collect_texts(args)

        self.assertEqual(len(mails), 1)
        self.assertTrue(mails[0].text.strip())
        self.assertIn("sample", where)


class PriceLineTest(unittest.TestCase):
    def test_decisions_rows_say_output_is_not_billed(self):
        # A Decisions call returns no generated text, so its usage has zero output
        # tokens and the model's output rate never applies. Showing that rate
        # would overstate the cost.
        gpt_decision = compare.TARGETS[0]
        line = compare.price_line(gpt_decision)
        self.assertIn("$0.1/1M in", line)
        self.assertIn("output not billed", line)
        self.assertNotIn("/1M out", line)

    def test_every_decision_row_is_input_only(self):
        for target in compare.TARGETS:
            if target.method == "decision":
                self.assertIn("output not billed", compare.price_line(target))

    def test_generative_row_shows_the_output_rate(self):
        line = compare.price_line(compare.GENERATIVE_TARGET)
        self.assertIn("/1M out", line)
        self.assertNotIn("not billed", line)

    def test_unknown_model_is_reported_as_unknown(self):
        unknown = compare.Target("x", "nope/not-a-model", "decision")
        self.assertEqual(compare.price_line(unknown), "price unknown")


class AppendTest(unittest.TestCase):
    def test_old_single_run_file_is_read_as_one_run(self):
        # Earlier versions wrote {input, targets}; --append must not lose it.
        legacy = {
            "input": "30 mail(s) from INBOX over 30d",
            "targets": [{"label": "x", "ok": True}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "comparison.json"
            path.write_text(json.dumps(legacy), encoding="utf-8")
            with mock.patch.object(compare, "DATA_PATH", path):
                runs = compare.load_runs()

        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["input"], legacy["input"])

    def test_missing_file_is_an_empty_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(compare, "DATA_PATH", Path(tmp) / "nope.json"):
                self.assertEqual(compare.load_runs(), [])

    def test_corrupt_file_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "comparison.json"
            path.write_text("{not json", encoding="utf-8")
            with mock.patch.object(compare, "DATA_PATH", path):
                self.assertEqual(compare.load_runs(), [])

    def test_write_then_load_round_trips(self):
        results = [
            compare.Result(target=compare.TARGETS[1], seconds=2.5, runs=1, mailed=3)
        ]
        results[0].usage = Usage(per_request=[RequestUsage("typesafe/jev-latest", 1000, 0)])

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "comparison.json"
            with mock.patch.object(compare, "DATA_PATH", path):
                compare.write_data([compare.new_run(results, "test input")])
                runs = compare.load_runs()

        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["input"], "test input")
        self.assertEqual(runs[0]["targets"][0]["label"], "TypeSafe Jev (Decisions)")

    def test_new_run_records_a_timestamp(self):
        run = compare.new_run([], "x")
        self.assertIn("recorded_at", run)


class LabelTest(unittest.TestCase):
    def test_chart_and_json_labels_match(self):
        # A mismatch made recorded runs unfindable when re-plotting.
        for target in compare.TARGETS:
            self.assertEqual(
                compare.label_of(target),
                compare.target_record(
                    compare.Result(target=target, error="x")
                )["label"],
            )

    def test_labels_have_no_newlines(self):
        for target in compare.TARGETS:
            self.assertNotIn("\n", compare.label_of(target))


class PlotTest(unittest.TestCase):
    def test_plots_and_writes_a_file(self):
        results = []
        for target, seconds, cost in zip(compare.TARGETS, (10.0, 4.0, 2.5), (0.003, 0.0017, 0.0009)):
            r = compare.Result(target=target, seconds=seconds, runs=1)
            r.usage = Usage(per_request=[RequestUsage("m", 1000, 0, reported_cost=cost)])
            results.append(r)

        history = [compare.new_run(results, "run 1"), compare.new_run(results, "run 2")]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(compare, "CHART_PATH", Path(tmp) / "c.png"):
                path = compare.plot(results, "run 2", history=history)
            self.assertTrue(path.exists())
            self.assertGreater(path.stat().st_size, 1000)


class ClassifyTest(unittest.IsolatedAsyncioTestCase):
    """Relevance + status must be at most two calls, never a full NER pipeline."""

    class Stub:
        def __init__(self, relevance="relevant"):
            self.calls = []
            self.relevance = relevance

        async def choose_many(self, state, instructions, criteria):
            self.calls.append(instructions[0])
            if instructions[0] == compare.RELEVANCE_INSTRUCTION:
                return [{k: (1.0 if k == self.relevance else 0.0) for k in criteria}]
            return [{k: (1.0 if k == "Interview" else 0.0) for k in criteria}]

    async def test_relevant_mail_costs_two_calls(self):
        backend = self.Stub("relevant")
        relevant, status = await compare.classify(backend, "text")

        self.assertTrue(relevant)
        self.assertEqual(status, "Interview")
        self.assertEqual(len(backend.calls), 2)

    async def test_irrelevant_mail_costs_one_call(self):
        backend = self.Stub("irrelevant")
        relevant, status = await compare.classify(backend, "text")

        self.assertFalse(relevant)
        self.assertIsNone(status)
        self.assertEqual(len(backend.calls), 1)

    async def test_status_is_only_asked_when_relevant(self):
        backend = self.Stub("irrelevant")
        await compare.classify(backend, "text")
        self.assertNotIn(compare.STATUS_INSTRUCTION, backend.calls)

    async def test_status_criteria_cover_the_lifecycle(self):
        from lifecycle import STATUS_CRITERIA as PRODUCT

        self.assertEqual(set(compare.STATUS_CRITERIA), set(PRODUCT))


class RequestAccountingTest(unittest.IsolatedAsyncioTestCase):
    async def test_cumulative_usage_is_not_double_counted(self):
        # Every backend's usage list is cumulative. Summing it per mail without
        # diffing inflated a 40-mail run to 24,029 requests.
        from pipeline import invoke_with

        class Cumulative:
            def __init__(self):
                self.usage = Usage(per_request=[])

            async def choose_many(self, state, instructions, criteria):
                self.usage.per_request.append(RequestUsage("m", 10, 0))
                return [{k: 1.0 / len(criteria) for k in criteria} for _ in instructions]

        backend = Cumulative()
        totals = []
        for _ in range(3):
            result = await invoke_with(backend, "text")
            totals.append(result.usage.requests())

        # Each call must report only its own requests, not everything so far.
        self.assertEqual(sum(totals), len(backend.usage.per_request))


class ResultTest(unittest.TestCase):
    def test_a_skipped_result_is_not_ok(self):
        target = compare.TARGETS[0]
        self.assertFalse(compare.Result(target=target, error="no key").ok)

    def test_measured_result_reports_cost(self):
        from usage import RequestUsage, Usage

        target = compare.TARGETS[1]
        result = compare.Result(target=target, seconds=2.0)
        result.usage = Usage(per_request=[RequestUsage("typesafe/jev-latest", 1_000_000, 0)])
        self.assertTrue(result.ok)
        self.assertAlmostEqual(result.cost, 0.042)


class PredictionRecordTest(unittest.TestCase):
    """Metrics need per-mail answers, not just the per-target totals."""

    def test_run_stores_one_prediction_per_mail(self):
        target = compare.TARGETS[0]
        result = compare.Result(target=target, mailed=2)
        result.predictions = [
            compare.Prediction(mail_id="1", is_relevant=True, status="Applied"),
            compare.Prediction(mail_id="2", is_relevant=False, status=None),
        ]

        run = compare.new_run([result], "test input")
        recorded = run["predictions"][0]["predictions"]

        self.assertEqual(len(recorded), 2)
        self.assertEqual(recorded[0], {"mail_id": "1", "is_relevant": True, "status": "Applied"})
        self.assertEqual(recorded[1], {"mail_id": "2", "is_relevant": False, "status": None})

    def test_failed_target_contributes_no_predictions(self):
        result = compare.Result(target=compare.TARGETS[0], error="no key")
        self.assertEqual(compare.new_run([result], "x")["predictions"], [])


class MeasureTest(unittest.IsolatedAsyncioTestCase):
    async def test_every_mail_yields_a_prediction(self):
        from mail import Mail

        target = compare.Target("stub", "openai/gpt-6-luna", "decision")
        mails = [
            Mail(id="1", subject="a", sender="", text="relevant text"),
            Mail(id="2", subject="b", sender="", text="irrelevant text"),
        ]

        class StubBackend:
            def __init__(self):
                self.usage = Usage(per_request=[])

            async def choose_many(self, state, instructions, criteria):
                if instructions[0] == compare.RELEVANCE_INSTRUCTION:
                    relevant = state == "relevant text"
                    return [{k: (1.0 if (k == "relevant") == relevant else 0.0) for k in criteria}]
                return [{k: (1.0 if k == "Applied" else 0.0) for k in criteria}]

            def close(self):
                pass

        settings = compare.Settings.from_environment()
        with mock.patch.object(compare, "key_for", return_value="sk-test"), \
             mock.patch.object(compare, "build_limit_pool_for", return_value=None), \
             mock.patch.dict(compare.FACTORIES, {"decision": lambda **_: StubBackend()}):
            result = await compare.measure(target, settings, mails)

        self.assertTrue(result.ok)
        self.assertEqual([p.mail_id for p in result.predictions], ["1", "2"])
        self.assertTrue(result.predictions[0].is_relevant)
        self.assertEqual(result.predictions[0].status, "Applied")
        self.assertFalse(result.predictions[1].is_relevant)
        self.assertIsNone(result.predictions[1].status)


if __name__ == "__main__":
    unittest.main()
