"""Tests for the user-level registry and its secret handling.

Secrets go through an in-memory store, so these tests never touch the real OS
keychain and can assert that nothing secret reaches the JSON file.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from registry import (
    MemoryStore,
    ModelEntry,
    Registry,
    normalize_mail_token,
    parse_pair,
    provider_of,
    validate_email,
)


def entry(model, key, api_base=None):
    return ModelEntry(model=model, key=key, api_base=api_base)


def make_registry(tmp, secrets=None):
    path = Path(tmp) / "registry.json"
    store = MemoryStore(secrets or {})
    return Registry(path, store).reload(), path, store


class PairTest(unittest.TestCase):
    def test_splits_on_the_first_equals(self):
        pair = parse_pair("name=a=b")
        self.assertEqual(pair.name, "name")
        self.assertEqual(pair.value, "a=b")

    def test_requires_an_equals(self):
        with self.assertRaises(ValueError):
            parse_pair("name")

    def test_rejects_empty_sides(self):
        for raw in ("=value", "name=", "  =  "):
            with self.assertRaises(ValueError):
                parse_pair(raw)


class MailTokenTest(unittest.TestCase):
    def test_strips_the_cosmetic_spaces(self):
        self.assertEqual(normalize_mail_token("abcd efgh ijkl mnop"), "abcdefghijklmnop")

    def test_requires_exactly_sixteen_characters(self):
        for raw in ("a" * 15, "a" * 17, "abcd efgh ijkl mno"):
            with self.assertRaises(ValueError):
                normalize_mail_token(raw)

    def test_rejects_non_alphanumeric(self):
        with self.assertRaises(ValueError):
            normalize_mail_token("abcd-efgh-ijkl!")


class EmailTest(unittest.TestCase):
    def test_accepts_a_plain_address(self):
        self.assertEqual(validate_email("  you@example.com "), "you@example.com")

    def test_rejects_addresses_without_both_sides(self):
        for address in ("", "you", "@example.com", "you@", "you @example.com"):
            with self.assertRaises(ValueError):
                validate_email(address)


class ProviderTest(unittest.TestCase):
    def test_uses_the_prefix(self):
        self.assertEqual(provider_of("openai/gpt-6-luna"), "openai")

    def test_a_model_without_a_provider_is_its_own_name(self):
        self.assertEqual(provider_of("gpt-6-luna"), "gpt-6-luna")


class MailRegistryTest(unittest.TestCase):
    def test_mail_round_trips_through_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, path, _ = make_registry(tmp)
            registry.set_mail("you@example.com")
            reloaded = Registry(path, MemoryStore({})).reload()

        self.assertEqual(reloaded.mail_address(), "you@example.com")

    def test_mail_token_lives_in_the_secret_store_not_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, path, store = make_registry(tmp)
            registry.set_mail("you@example.com")
            registry.set_mail_token("abcd efgh ijkl mnop")
            saved = path.read_text(encoding="utf-8")

        self.assertEqual(registry.mail_token(), "abcdefghijklmnop")
        self.assertEqual(store.get("mail-token"), "abcdefghijklmnop")
        self.assertNotIn("abcdefghijklmnop", saved)

    def test_missing_credentials_name_the_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            with self.assertRaises(ValueError) as ctx:
                registry.mail_credentials()
        self.assertIn("jobt add mail", str(ctx.exception))

    def test_credentials_need_the_token_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            registry.set_mail("you@example.com")
            with self.assertRaises(ValueError) as ctx:
                registry.mail_credentials()
        self.assertIn("jobt add mail-token", str(ctx.exception))

    def test_credentials_return_the_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            registry.set_mail("you@example.com")
            registry.set_mail_token("abcdefghijklmnop")
            credentials = registry.mail_credentials()

        self.assertEqual(credentials.address, "you@example.com")
        self.assertEqual(credentials.token, "abcdefghijklmnop")


class ApiKeyRegistryTest(unittest.TestCase):
    def test_key_goes_to_the_store_and_only_its_name_to_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, path, store = make_registry(tmp)
            registry.set_api_key("openai", "sk-secret-value")
            saved = path.read_text(encoding="utf-8")

        self.assertEqual(registry.get_api_key("openai"), "sk-secret-value")
        self.assertEqual(store.get("api-key:openai"), "sk-secret-value")
        self.assertEqual(registry.api_key_names(), ["openai"])
        self.assertIn("openai", saved)
        self.assertNotIn("sk-secret-value", saved)

    def test_names_are_not_duplicated(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            registry.set_api_key("openai", "one")
            registry.set_api_key("openai", "two")
        self.assertEqual(registry.api_key_names(), ["openai"])
        self.assertEqual(registry.get_api_key("openai"), "two")

    def test_bad_names_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            for name in ("", "has space", "has=equals"):
                with self.assertRaises(ValueError):
                    registry.set_api_key(name, "value")

    def test_remove_deletes_the_secret_and_the_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, store = make_registry(tmp)
            registry.set_api_key("openai", "sk-secret-value")
            registry.remove_api_key("openai")

        self.assertIsNone(registry.get_api_key("openai"))
        self.assertIsNone(store.get("api-key:openai"))
        self.assertEqual(registry.api_key_names(), [])


class ModelRegistryTest(unittest.TestCase):
    def test_first_model_becomes_the_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            registry.add_model("gpt", entry("openai/gpt-6-luna", "openai"), False)
            registry.add_model("jev", entry("typesafe/jev-latest", "typesafe"), False)

        self.assertEqual(registry.default_model_name(), "gpt")
        self.assertEqual(registry.model_names(), ["gpt", "jev"])

    def test_make_default_switches_the_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            registry.add_model("gpt", entry("openai/gpt-6-luna", "openai"), False)
            registry.add_model("jev", entry("typesafe/jev-latest", "typesafe"), True)

        self.assertEqual(registry.default_model_name(), "jev")

    def test_set_default_requires_a_registered_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            with self.assertRaises(ValueError):
                registry.set_default_model("nope")

    def test_removing_the_default_promotes_another(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            registry.add_model("gpt", entry("openai/gpt-6-luna", "openai"), False)
            registry.add_model("jev", entry("typesafe/jev-latest", "typesafe"), False)
            registry.remove_model("gpt")

        self.assertEqual(registry.default_model_name(), "jev")

    def test_model_round_trips_through_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, path, _ = make_registry(tmp)
            registry.add_model(
                "gpt",
                entry("openai/gpt-6-luna", "openai", "https://gateway.example.com/v1"),
                False,
            )
            reloaded = Registry(path, MemoryStore({})).reload()
            restored = reloaded.get_model("gpt")

        self.assertEqual(restored.model, "openai/gpt-6-luna")
        self.assertEqual(restored.key, "openai")
        self.assertEqual(restored.api_base, "https://gateway.example.com/v1")


class ResolveModelTest(unittest.TestCase):
    def test_resolves_the_default_model_and_its_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp, {"api-key:openai": "sk-test"})
            registry.add_model("gpt", entry("openai/gpt-6-luna", "openai"), False)
            resolved = registry.resolve_model(None)

        self.assertEqual(resolved.model, "openai/gpt-6-luna")
        self.assertEqual(resolved.api_key, "sk-test")
        self.assertEqual(resolved.source, "gpt")

    def test_resolves_a_registered_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(
                tmp, {"api-key:openai": "sk-test", "api-key:typesafe": "apikey-test"}
            )
            registry.add_model("gpt", entry("openai/gpt-6-luna", "openai"), False)
            registry.add_model("jev", entry("typesafe/jev-latest", "typesafe"), False)
            resolved = registry.resolve_model("jev")

        self.assertEqual(resolved.model, "typesafe/jev-latest")
        self.assertEqual(resolved.api_key, "apikey-test")

    def test_a_raw_model_id_uses_its_provider_prefix_as_the_key_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp, {"api-key:openai": "sk-test"})
            resolved = registry.resolve_model("openai/gpt-6-luna")

        self.assertEqual(resolved.source, "raw")
        self.assertEqual(resolved.api_key, "sk-test")

    def test_no_model_registered_raises_actionably(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            with self.assertRaises(ValueError) as ctx:
                registry.resolve_model(None)
        self.assertIn("jobt add model", str(ctx.exception))

    def test_missing_key_names_the_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, _, _ = make_registry(tmp)
            registry.add_model("gpt", entry("openai/gpt-6-luna", "openai"), False)
            with self.assertRaises(ValueError) as ctx:
                registry.resolve_model(None)
        self.assertIn("jobt add api-key openai", str(ctx.exception))


class FileTest(unittest.TestCase):
    def test_the_file_is_readable_json_with_no_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry, path, _ = make_registry(tmp)
            registry.set_mail("you@example.com")
            registry.set_api_key("openai", "sk-secret-value")
            registry.add_model("gpt", entry("openai/gpt-6-luna", "openai"), False)
            saved = path.read_text(encoding="utf-8")
            data = json.loads(saved)

        self.assertEqual(data["mail"], "you@example.com")
        self.assertEqual(data["default_model"], "gpt")
        self.assertEqual(data["api_key_names"], ["openai"])
        self.assertNotIn("sk-secret-value", saved)


if __name__ == "__main__":
    unittest.main()
