import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from usage import RequestUsage, Usage, price_for


class PriceForTest(unittest.TestCase):
    def test_jev_input_price(self):
        price = price_for("typesafe/jev-latest")
        self.assertIsNotNone(price)
        self.assertAlmostEqual(price[0], 0.042 / 1_000_000)
        self.assertEqual(price[1], 0.0)

    def test_bare_jev_name_resolves(self):
        self.assertEqual(price_for("jev-latest"), price_for("typesafe/jev-latest"))

    def test_provider_prefix_resolves(self):
        self.assertIsNotNone(price_for("openai/gpt-6-luna"))
        self.assertAlmostEqual(price_for("openai/gpt-6-luna")[0], 0.10 / 1_000_000)

    def test_unknown_jev_version_falls_back_to_latest(self):
        self.assertEqual(price_for("typesafe/jev-9.9.9"), price_for("typesafe/jev-latest"))

    def test_unknown_model_has_no_price(self):
        self.assertIsNone(price_for("definitely-not-a-model"))


class CostUsdTest(unittest.TestCase):
    def test_jev_input_cost(self):
        usage = Usage(per_request=[RequestUsage("typesafe/jev-latest", 1_000_000, 0)])
        self.assertAlmostEqual(usage.cost_usd(), 0.042)

    def test_input_and_output_tokens(self):
        usage = Usage(per_request=[RequestUsage("openai/gpt-6-luna", 1_000_000, 1_000_000)])
        self.assertAlmostEqual(usage.cost_usd(), 0.60)

    def test_reported_cost_wins_over_price_table(self):
        # Slowburn reports the settled cost; a price lookup must not override it.
        request = RequestUsage("openai/gpt-6-luna", 1_000_000, 1_000_000, reported_cost=0.25)
        self.assertAlmostEqual(request.cost_usd(), 0.25)

    def test_reported_zero_cost_is_respected(self):
        request = RequestUsage("openai/gpt-6-luna", 10, 10, reported_cost=0.0)
        self.assertEqual(request.cost_usd(), 0.0)

    def test_unknown_model_has_no_cost(self):
        usage = Usage(per_request=[RequestUsage("unknown-model", 10, 10)])
        self.assertIsNone(usage.cost_usd())

    def test_empty_usage_costs_zero(self):
        self.assertEqual(Usage(per_request=[]).cost_usd(), 0.0)


if __name__ == "__main__":
    unittest.main()
