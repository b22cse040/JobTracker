"""Tests for the run-level wiring: limit pools and the pipeline entry points."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pipeline import build_limit_pool_for
from settings import DEFAULT_CONCURRENCY, DEFAULT_MODEL_NAME, Settings


class BuildLimitPoolTest(unittest.TestCase):
    def test_pool_builds_from_default_settings(self):
        pool = build_limit_pool_for(DEFAULT_MODEL_NAME, Settings())
        self.assertIsNotNone(pool)

    def test_pool_builds_with_a_budget(self):
        pool = build_limit_pool_for(DEFAULT_MODEL_NAME, Settings(budget_usd=1.0))
        self.assertIsNotNone(pool)

    def test_invalid_budget_window_raises(self):
        with self.assertRaises(ValueError):
            build_limit_pool_for(DEFAULT_MODEL_NAME, Settings(budget_usd=1.0, budget_window="nope"))

    def test_pool_builds_with_an_api_base(self):
        # A gateway or self-hosted endpoint sets api_base; it must reach the pool.
        pool = build_limit_pool_for(
            DEFAULT_MODEL_NAME, Settings(api_base="https://gateway.example.com/v1")
        )
        self.assertIsNotNone(pool)

    def test_pool_builds_with_an_api_key(self):
        pool = build_limit_pool_for(DEFAULT_MODEL_NAME, Settings(api_key="sk-test"))
        self.assertIsNotNone(pool)

    def test_defaults_are_sane(self):
        self.assertGreater(DEFAULT_CONCURRENCY, 0)


class SettingsEnvironmentTest(unittest.TestCase):
    def test_environment_settings_carry_no_credentials(self):
        with mock.patch.dict(os.environ, {"JOBTRACKER_CONCURRENCY": "4"}, clear=True):
            settings = Settings.from_environment()
        self.assertIsNone(settings.api_key)
        self.assertEqual(settings.model, DEFAULT_MODEL_NAME)
        self.assertEqual(settings.concurrency, 4)


if __name__ == "__main__":
    unittest.main()
