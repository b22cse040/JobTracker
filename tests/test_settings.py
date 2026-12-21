"""Tests for registry-backed credentials and environment-driven limits."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from registry import MemoryStore, ModelEntry, Registry
from settings import (
    DEFAULT_BUDGET_WINDOW,
    DEFAULT_CONCURRENCY,
    DEFAULT_MODEL_NAME,
    DEFAULT_TIMEOUT,
    Settings,
    normalize_budget_window,
)


class FromEnvironmentTest(unittest.TestCase):
    def test_empty_environment_uses_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_environment()

        self.assertEqual(settings.model, DEFAULT_MODEL_NAME)
        self.assertIsNone(settings.api_key)
        self.assertIsNone(settings.api_base)
        self.assertEqual(settings.timeout, DEFAULT_TIMEOUT)
        self.assertEqual(settings.concurrency, DEFAULT_CONCURRENCY)
        self.assertIsNone(settings.budget_usd)
        self.assertEqual(settings.budget_window, DEFAULT_BUDGET_WINDOW)

    def test_reads_run_limits(self):
        env = {
            "JOBTRACKER_TIMEOUT": "15",
            "JOBTRACKER_CONCURRENCY": "3",
            "JOBTRACKER_BUDGET": "0.25",
            "JOBTRACKER_BUDGET_WINDOW": "hourly",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            settings = Settings.from_environment()

        self.assertEqual(settings.timeout, 15.0)
        self.assertEqual(settings.concurrency, 3)
        self.assertEqual(settings.budget_usd, 0.25)
        self.assertEqual(settings.budget_window, "hourly")

    def test_blank_limit_values_fall_back_to_defaults(self):
        env = {"JOBTRACKER_BUDGET": "", "JOBTRACKER_CONCURRENCY": ""}
        with mock.patch.dict(os.environ, env, clear=True):
            settings = Settings.from_environment()

        self.assertIsNone(settings.budget_usd)
        self.assertEqual(settings.concurrency, DEFAULT_CONCURRENCY)

    def test_non_numeric_concurrency_raises(self):
        with mock.patch.dict(os.environ, {"JOBTRACKER_CONCURRENCY": "many"}, clear=True):
            with self.assertRaises(ValueError):
                Settings.from_environment()

    def test_non_numeric_budget_raises(self):
        with mock.patch.dict(os.environ, {"JOBTRACKER_BUDGET": "cheap"}, clear=True):
            with self.assertRaises(ValueError):
                Settings.from_environment()

    def test_settings_are_immutable(self):
        settings = Settings()
        with self.assertRaises(Exception):
            settings.model = "other"


class FromRegistryTest(unittest.TestCase):
    def registry(self, keys):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "registry.json"
        return Registry(path, MemoryStore(keys)).reload()

    def test_resolves_the_default_model_and_key(self):
        registry = self.registry({"api-key:openai": "sk-test"})
        registry.add_model(
            "gpt", ModelEntry(model="openai/gpt-6-luna", key="openai", api_base=None), False
        )

        with mock.patch("settings.open_registry", return_value=registry):
            settings = Settings.from_registry(None)

        self.assertEqual(settings.model, "openai/gpt-6-luna")
        self.assertEqual(settings.api_key, "sk-test")
        self.assertIsNone(settings.api_base)

    def test_uses_the_model_entry_base_url(self):
        registry = self.registry({"api-key:openai": "sk-test"})
        registry.add_model(
            "gpt",
            ModelEntry(
                model="openai/gpt-6-luna",
                key="openai",
                api_base="https://gateway.example.com/v1",
            ),
            False,
        )

        with mock.patch("settings.open_registry", return_value=registry):
            settings = Settings.from_registry(None)

        self.assertEqual(settings.api_base, "https://gateway.example.com/v1")

    def test_a_raw_selector_uses_its_provider_key(self):
        registry = self.registry({"api-key:typesafe": "apikey-test"})

        with mock.patch("settings.open_registry", return_value=registry):
            settings = Settings.from_registry("typesafe/jev-latest")

        self.assertEqual(settings.model, "typesafe/jev-latest")
        self.assertEqual(settings.api_key, "apikey-test")

    def test_a_missing_key_raises_actionably(self):
        registry = self.registry({})
        registry.add_model(
            "gpt", ModelEntry(model="openai/gpt-6-luna", key="openai", api_base=None), False
        )

        with mock.patch("settings.open_registry", return_value=registry):
            with self.assertRaises(ValueError) as ctx:
                Settings.from_registry(None)

        self.assertIn("jobt add api-key openai", str(ctx.exception))

    def test_run_limits_still_come_from_the_environment(self):
        registry = self.registry({"api-key:openai": "sk-test"})
        registry.add_model(
            "gpt", ModelEntry(model="openai/gpt-6-luna", key="openai", api_base=None), False
        )

        with mock.patch("settings.open_registry", return_value=registry):
            with mock.patch.dict(os.environ, {"JOBTRACKER_CONCURRENCY": "4"}, clear=True):
                settings = Settings.from_registry(None)

        self.assertEqual(settings.concurrency, 4)


class WithOverridesTest(unittest.TestCase):
    def test_none_leaves_the_configured_value_alone(self):
        base = Settings(model="typesafe/jev-latest", concurrency=7)
        self.assertEqual(base.with_overrides(model=None, concurrency=None), base)

    def test_given_values_replace(self):
        base = Settings(model="typesafe/jev-latest", concurrency=7)
        updated = base.with_overrides(model="openai/gpt-6-luna", concurrency=2)

        self.assertEqual(updated.model, "openai/gpt-6-luna")
        self.assertEqual(updated.concurrency, 2)
        self.assertEqual(updated.timeout, base.timeout)

    def test_budget_can_be_set_by_flag(self):
        settings = Settings().with_overrides(budget_usd=1.5, budget_window="weekly")
        self.assertEqual(settings.budget_usd, 1.5)
        self.assertEqual(settings.budget_window, "weekly")


class CheckTest(unittest.TestCase):
    def test_missing_key_raises_with_a_clear_message(self):
        with self.assertRaises(ValueError) as ctx:
            Settings(model="openai/gpt-6-luna", api_key=None).check()
        self.assertIn("jobt add api-key", str(ctx.exception))

    def test_mismatched_key_and_model_raises(self):
        # A TypeSafe key with an OpenAI model fails deep inside the provider;
        # catching it here names the actual mistake.
        with self.assertRaises(ValueError) as ctx:
            Settings(model="openai/gpt-6-luna", api_key="apikey-abc").check()
        self.assertIn("registered API key", str(ctx.exception))

    def test_matched_openai_pair_passes(self):
        Settings(model="openai/gpt-6-luna", api_key="sk-abc").check()

    def test_matched_typesafe_pair_passes(self):
        Settings(model="typesafe/jev-latest", api_key="apikey-abc").check()

    def test_unknown_provider_key_is_allowed_through(self):
        # A proxy or gateway token has no recognizable shape; don't guess.
        Settings(model="custom/gateway-model", api_key="some-token").check()


class BudgetWindowTest(unittest.TestCase):
    def test_accepts_adverb_spellings(self):
        for name, expected in (
            ("daily", "day"),
            ("minutely", "minute"),
            ("hourly", "hour"),
            ("weekly", "week"),
        ):
            self.assertEqual(normalize_budget_window(name), expected)

    def test_accepts_per_prefixed_spellings(self):
        self.assertEqual(normalize_budget_window("per_day"), "day")
        self.assertEqual(normalize_budget_window("per_minute"), "minute")

    def test_accepts_bare_singular(self):
        self.assertEqual(normalize_budget_window("day"), "day")

    def test_is_case_insensitive(self):
        self.assertEqual(normalize_budget_window("DAILY"), "day")

    def test_unknown_window_raises(self):
        with self.assertRaises(ValueError):
            normalize_budget_window("fortnightly")


if __name__ == "__main__":
    unittest.main()
