"""Tests for the `jobt add/list/remove/use` registry commands.

The registry is redirected to a temporary file and an in-memory secret store, so
no real keychain entry is created.
"""

import contextlib
import importlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

cli_main = importlib.import_module("cli.main")
from registry import MemoryStore, Registry


def run_cli(registry, argv):
    output = io.StringIO()
    with mock.patch.object(cli_main, "open_registry", side_effect=lambda store: registry):
        with contextlib.redirect_stdout(output):
            code = cli_main.main(argv)
    return code, output.getvalue()


class AddCommandTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "registry.json"
        self.store = MemoryStore({})
        self.registry = Registry(self.path, self.store).reload()

    def test_add_mail(self):
        code, output = run_cli(self.registry, ["add", "mail", "you@example.com"])

        self.assertEqual(code, 0)
        self.assertEqual(self.registry.mail_address(), "you@example.com")
        self.assertIn("you@example.com", output)

    def test_add_mail_token_strips_spaces(self):
        code, _ = run_cli(self.registry, ["add", "mail-token", "abcd efgh ijkl mnop"])

        self.assertEqual(code, 0)
        self.assertEqual(self.store.get("mail-token"), "abcdefghijklmnop")

    def test_short_token_is_rejected(self):
        code, _ = run_cli(self.registry, ["add", "mail-token", "too-short"])

        self.assertEqual(code, 1)
        self.assertIsNone(self.store.get("mail-token"))

    def test_add_api_key_from_name_equals_value(self):
        code, output = run_cli(self.registry, ["add", "api-key", "openai=sk-secret"])

        self.assertEqual(code, 0)
        self.assertEqual(self.registry.get_api_key("openai"), "sk-secret")
        self.assertIn("openai", output)
        self.assertNotIn("sk-secret", output)

    def test_add_api_key_prompts_when_the_value_is_omitted(self):
        with mock.patch.object(cli_main.getpass, "getpass", return_value="sk-prompted"):
            code, _ = run_cli(self.registry, ["add", "api-key", "openai"])

        self.assertEqual(code, 0)
        self.assertEqual(self.registry.get_api_key("openai"), "sk-prompted")

    def test_add_model_defaults_the_key_to_the_provider(self):
        code, output = run_cli(
            self.registry, ["add", "model", "gpt=openai/gpt-6-luna"]
        )

        self.assertEqual(code, 0)
        self.assertEqual(self.registry.default_model_name(), "gpt")
        self.assertEqual(self.registry.get_model("gpt").key, "openai")
        self.assertIn("key: openai", output)

    def test_add_model_can_switch_the_default(self):
        run_cli(self.registry, ["add", "model", "gpt=openai/gpt-6-luna"])
        run_cli(self.registry, ["add", "model", "jev=typesafe/jev-latest", "--default"])

        self.assertEqual(self.registry.default_model_name(), "jev")


class RegistryCommandsTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "registry.json"
        self.store = MemoryStore({})
        self.registry = Registry(self.path, self.store).reload()

    def test_use_switches_the_default(self):
        run_cli(self.registry, ["add", "model", "gpt=openai/gpt-6-luna"])
        run_cli(self.registry, ["add", "model", "jev=typesafe/jev-latest"])

        code, output = run_cli(self.registry, ["use", "model", "jev"])

        self.assertEqual(code, 0)
        self.assertEqual(self.registry.default_model_name(), "jev")
        self.assertIn("jev", output)

    def test_remove_api_key(self):
        run_cli(self.registry, ["add", "api-key", "openai=sk-secret"])
        code, _ = run_cli(self.registry, ["remove", "api-key", "openai"])

        self.assertEqual(code, 0)
        self.assertIsNone(self.registry.get_api_key("openai"))
        self.assertEqual(self.registry.api_key_names(), [])

    def test_remove_model(self):
        run_cli(self.registry, ["add", "model", "gpt=openai/gpt-6-luna"])
        code, _ = run_cli(self.registry, ["remove", "model", "gpt"])

        self.assertEqual(code, 0)
        self.assertEqual(self.registry.model_names(), [])
        self.assertIsNone(self.registry.default_model_name())

    def test_list_never_prints_a_secret(self):
        run_cli(self.registry, ["add", "mail", "you@example.com"])
        run_cli(self.registry, ["add", "mail-token", "abcdefghijklmnop"])
        run_cli(self.registry, ["add", "api-key", "openai=sk-secret-value"])
        run_cli(self.registry, ["add", "model", "gpt=openai/gpt-6-luna"])

        code, output = run_cli(self.registry, ["list"])

        self.assertEqual(code, 0)
        self.assertIn("you@example.com", output)
        self.assertIn("stored (16 chars)", output)
        self.assertIn("gpt", output)
        self.assertIn("openai", output)
        self.assertNotIn("abcdefghijklmnop", output)
        self.assertNotIn("sk-secret-value", output)


if __name__ == "__main__":
    unittest.main()
