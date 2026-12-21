"""A user-level registry of mail credentials, API keys and models.

The registry replaces `.env`. It is deliberately split in two:

* ``registry.json`` — non-secret configuration (mail address, model ids, key
  names, the default model). Safe to read, diff and back up.
* the OS keychain (Windows Credential Manager, macOS Keychain, Secret Service)
  — API keys and the Gmail app password. Never written to the JSON.

Secrets are accessed through a small ``SecretStore`` interface so tests can use
an in-memory store and never touch the real keychain.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict

SERVICE = "jobtracker"
MAIL_TOKEN_SECRET = "mail-token"

_API_KEY_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


class SecretStore(Protocol):
    """The minimal secret backend the registry needs."""

    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...


class KeyringStore:
    """Secrets in the OS keychain, via the ``keyring`` package."""

    def __init__(self, service: str) -> None:
        self.service = service

    def get(self, name: str) -> str | None:
        keyring = _keyring()
        try:
            return keyring.get_password(self.service, name)
        except keyring.errors.KeyringError as exc:
            raise ValueError(f"could not read the OS keychain: {exc}") from exc

    def set(self, name: str, value: str) -> None:
        keyring = _keyring()
        try:
            keyring.set_password(self.service, name, value)
        except keyring.errors.KeyringError as exc:
            raise ValueError(f"could not write to the OS keychain: {exc}") from exc

    def delete(self, name: str) -> None:
        keyring = _keyring()
        try:
            keyring.delete_password(self.service, name)
        except keyring.errors.PasswordDeleteError:
            pass
        except keyring.errors.KeyringError as exc:
            raise ValueError(f"could not delete from the OS keychain: {exc}") from exc


def _keyring():
    """Import ``keyring`` lazily so tests can use ``MemoryStore`` without it."""
    try:
        import keyring
    except ImportError as exc:
        raise ValueError(
            "the 'keyring' package is not installed; run "
            "`pip install -r requirements.txt`."
        ) from exc
    return keyring


class MemoryStore:
    """An in-memory ``SecretStore`` for tests and dry environments."""

    def __init__(self, values: dict[str, str]) -> None:
        self.values = dict(values)

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)


class ModelEntry(BaseModel):
    """One registered model: the litellm id, the key name it uses, its base URL."""

    model_config = ConfigDict(frozen=True)

    model: str
    key: str
    api_base: str | None


class RegistryData(BaseModel):
    """The non-secret contents of ``registry.json``."""

    model_config = ConfigDict(frozen=True)

    mail: str | None
    default_model: str | None
    models: dict[str, ModelEntry]
    api_key_names: list[str]


class ResolvedModel(BaseModel):
    """A model id together with the credential needed to call it."""

    model_config = ConfigDict(frozen=True)

    model: str
    api_key: str
    api_base: str | None
    source: str


class MailCredentials(BaseModel):
    """The mailbox address and its app password."""

    model_config = ConfigDict(frozen=True)

    address: str
    token: str


class Pair(BaseModel):
    """A parsed ``NAME=value`` argument."""

    model_config = ConfigDict(frozen=True)

    name: str
    value: str


def parse_pair(raw: str) -> Pair:
    """Split ``NAME=value`` on the first ``=``; both sides must be non-empty."""
    name, separator, value = raw.partition("=")
    if not separator:
        raise ValueError(f"expected NAME=value, got {raw!r}")
    name, value = name.strip(), value.strip()
    if not name:
        raise ValueError("the name before '=' is empty")
    if not value:
        raise ValueError(f"the value for {name!r} is empty")
    return Pair(name=name, value=value)


def normalize_mail_token(raw: str) -> str:
    """Return the 16-character app password, ignoring cosmetic spaces.

    Google displays app passwords in four groups of four. Spaces are stripped
    here; anything that is not exactly 16 alphanumeric characters is rejected,
    since a mistyped token otherwise fails as an opaque IMAP login error.
    """
    token = "".join(raw.split())
    if len(token) != 16:
        raise ValueError(
            f"a mail token must be exactly 16 characters, got {len(token)}"
        )
    if not token.isascii() or not token.isalnum():
        raise ValueError("a mail token must contain only ASCII letters and digits")
    return token


def validate_email(address: str) -> str:
    """Validate a mailbox address, returning it stripped."""
    cleaned = address.strip()
    if not cleaned:
        raise ValueError("mail address is empty")
    local, separator, domain = cleaned.partition("@")
    if not separator or not local or not domain or cleaned.count("@") != 1:
        raise ValueError(f"{address!r} is not a mail address")
    if any(character.isspace() for character in cleaned):
        raise ValueError("mail address must not contain spaces")
    return cleaned


def validate_api_key_name(name: str) -> str:
    """Validate a registry key name (used in ``api-key:<name>``)."""
    cleaned = name.strip()
    if not _API_KEY_NAME.match(cleaned):
        raise ValueError(
            f"invalid API key name {name!r}; use letters, digits, '.', '_' or '-'"
        )
    return cleaned


def validate_model_name(name: str) -> str:
    """Validate a registry model name."""
    cleaned = name.strip()
    if not _API_KEY_NAME.match(cleaned):
        raise ValueError(
            f"invalid model name {name!r}; use letters, digits, '.', '_' or '-'"
        )
    return cleaned


def provider_of(model: str) -> str:
    """The provider prefix of a litellm id, e.g. ``openai/gpt-6-luna`` → ``openai``."""
    return model.split("/", 1)[0] if "/" in model else model


def api_key_secret(name: str) -> str:
    """The keychain entry name for a registered API key."""
    return f"api-key:{name}"


def jobtracker_home() -> Path:
    """The registry directory, overridable with ``JOBTRACKER_HOME``."""
    override = os.environ.get("JOBTRACKER_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".jobtracker"


def registry_path() -> Path:
    """The registry file inside ``jobtracker_home()``."""
    return jobtracker_home() / "registry.json"


class Registry:
    """Read and write the user-level registry.

    Every mutation saves immediately, so a command either leaves the registry
    consistent or raises before touching it. Secrets are stored through
    ``store``; the JSON never carries one.
    """

    def __init__(self, path: Path, store: SecretStore) -> None:
        self.path = path
        self.store = store
        self.data = RegistryData(
            mail=None,
            default_model=None,
            models={},
            api_key_names=[],
        )

    def reload(self) -> "Registry":
        """Read the JSON file if it exists, else keep the empty registry."""
        if not self.path.exists():
            return self
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"could not read registry {self.path}: {exc}") from exc
        models = {
            name: ModelEntry(
                model=spec["model"],
                key=spec["key"],
                api_base=spec.get("api_base"),
            )
            for name, spec in raw.get("models", {}).items()
        }
        self.data = RegistryData(
            mail=raw.get("mail"),
            default_model=raw.get("default_model"),
            models=models,
            api_key_names=list(raw.get("api_key_names", [])),
        )
        return self

    def save(self) -> None:
        """Write the non-secret data atomically, with owner-only permissions."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _harden(self.path.parent, 0o700)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(
            json.dumps(self.data.model_dump(), indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, self.path)
        _harden(self.path, 0o600)

    def set_mail(self, address: str) -> str:
        cleaned = validate_email(address)
        self.data = self.data.model_copy(update={"mail": cleaned})
        self.save()
        return cleaned

    def mail_address(self) -> str | None:
        return self.data.mail

    def clear_mail(self) -> None:
        self.data = self.data.model_copy(update={"mail": None})
        self.save()

    def set_mail_token(self, raw: str) -> str:
        token = normalize_mail_token(raw)
        self.store.set(MAIL_TOKEN_SECRET, token)
        return token

    def mail_token(self) -> str | None:
        return self.store.get(MAIL_TOKEN_SECRET)

    def clear_mail_token(self) -> None:
        self.store.delete(MAIL_TOKEN_SECRET)

    def set_api_key(self, name: str, value: str) -> str:
        cleaned = validate_api_key_name(name)
        secret = value.strip()
        if not secret:
            raise ValueError(f"the API key for {cleaned!r} is empty")
        self.store.set(api_key_secret(cleaned), secret)
        if cleaned not in self.data.api_key_names:
            names = [*self.data.api_key_names, cleaned]
            self.data = self.data.model_copy(update={"api_key_names": names})
            self.save()
        return cleaned

    def get_api_key(self, name: str) -> str | None:
        return self.store.get(api_key_secret(name))

    def remove_api_key(self, name: str) -> None:
        cleaned = name.strip()
        self.store.delete(api_key_secret(cleaned))
        names = [entry for entry in self.data.api_key_names if entry != cleaned]
        if names != self.data.api_key_names:
            self.data = self.data.model_copy(update={"api_key_names": names})
            self.save()

    def api_key_names(self) -> list[str]:
        return list(self.data.api_key_names)

    def add_model(self, name: str, entry: ModelEntry, make_default: bool) -> str:
        cleaned = validate_model_name(name)
        models = {**self.data.models, cleaned: entry}
        default = cleaned if make_default or self.data.default_model is None else self.data.default_model
        self.data = self.data.model_copy(update={"models": models, "default_model": default})
        self.save()
        return cleaned

    def get_model(self, name: str) -> ModelEntry | None:
        return self.data.models.get(name)

    def model_names(self) -> list[str]:
        return list(self.data.models)

    def remove_model(self, name: str) -> None:
        cleaned = name.strip()
        models = {key: value for key, value in self.data.models.items() if key != cleaned}
        default = self.data.default_model
        if default == cleaned:
            default = next(iter(models), None)
        self.data = self.data.model_copy(update={"models": models, "default_model": default})
        self.save()

    def set_default_model(self, name: str) -> str:
        cleaned = name.strip()
        if cleaned not in self.data.models:
            raise ValueError(f"no registered model named {cleaned!r}")
        self.data = self.data.model_copy(update={"default_model": cleaned})
        self.save()
        return cleaned

    def default_model_name(self) -> str | None:
        return self.data.default_model

    def resolve_model(self, selector: str | None) -> ResolvedModel:
        """Resolve a registry name (or a raw litellm id) to a model and its key."""
        if selector is None:
            name = self.data.default_model
            if name is None:
                raise ValueError(
                    "no default model; register one with `jobt add model <NAME>=<model_id>`"
                )
            entry = self.data.models[name]
            source = name
        elif selector in self.data.models:
            entry = self.data.models[selector]
            source = selector
        else:
            entry = ModelEntry(
                model=selector,
                key=provider_of(selector),
                api_base=None,
            )
            source = "raw"

        api_key = self.get_api_key(entry.key)
        if api_key is None:
            raise ValueError(
                f"no API key named {entry.key!r}; run `jobt add api-key {entry.key}=<key>`"
            )
        return ResolvedModel(
            model=entry.model,
            api_key=api_key,
            api_base=entry.api_base,
            source=source,
        )

    def mail_credentials(self) -> MailCredentials:
        """The address and token, or an actionable error naming the command."""
        address = self.data.mail
        if address is None:
            raise ValueError("no mail address; run `jobt add mail <address>`")
        token = self.store.get(MAIL_TOKEN_SECRET)
        if token is None:
            raise ValueError("no mail token; run `jobt add mail-token <16-char token>`")
        return MailCredentials(address=address, token=token)


def open_registry(store: SecretStore) -> Registry:
    """Open the user-level registry, reading the file if it exists."""
    return Registry(registry_path(), store).reload()


def _harden(path: Path, mode: int) -> None:
    """Best-effort owner-only permissions; Windows ignores POSIX modes."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass
