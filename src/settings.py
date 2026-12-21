"""Run settings: credentials from the registry, limits from the environment.

The credential trio — model, key, base URL — comes from the user-level registry
(``~/.jobtracker``), with secrets in the OS keychain. Pass a registry model name
or a raw litellm id as the selector; ``None`` selects the default model.

Run limits are still plain environment variables, because they are not secrets:

    JOBTRACKER_CONCURRENCY=10
    JOBTRACKER_BUDGET=              # dollars per window; empty means no cap
    JOBTRACKER_BUDGET_WINDOW=daily
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace

from registry import KeyringStore, SERVICE, open_registry

# The fallback model used when no registry entry is selected.
DEFAULT_MODEL_NAME = "openai/gpt-6-luna"

DEFAULT_CONCURRENCY = 10
DEFAULT_TIMEOUT = 60.0
DEFAULT_BUDGET_WINDOW = "daily"

# Recognizable API-key prefixes per model provider, used only to catch a
# key/model pairing mistake before it becomes an opaque auth error. Providers not
# listed here are accepted as-is.
_KEY_PREFIXES = {
    "openai": "sk-",
    "typesafe": "apikey",
}

# The window names Slowburn accepts for `budget_per_<window>`, plus the -ly
# spellings people naturally type ("minutely" for "minute").
_BUDGET_WINDOWS = {
    "per_second": "second",
    "per_minute": "minute",
    "per_hour": "hour",
    "per_day": "day",
    "per_week": "week",
    "secondly": "second",
    "minutely": "minute",
    "hourly": "hour",
    "daily": "day",
    "weekly": "week",
}


def normalize_budget_window(name: str) -> str:
    """Normalize a budget window name to a Slowburn alias.

    Accepts `daily`, `minutely`, `per_hour` and friends, since spelling varies
    between Slowburn's `budget_per_<alias>` shorthand and normal English. An
    unknown window raises rather than silently budgeting over the wrong period.
    """
    cleaned = name.strip().lower()
    if cleaned in _BUDGET_WINDOWS:
        return _BUDGET_WINDOWS[cleaned]
    if cleaned in ("second", "minute", "hour", "day", "week"):
        return cleaned
    valid = ", ".join(sorted(_BUDGET_WINDOWS))
    raise ValueError(f"unknown budget window {name!r}; expected one of {valid}")


def _env(name: str) -> str | None:
    """Read an environment variable, treating blank as unset.

    A blank value is how a setting is commented out in place, so it must behave
    like the variable was never set rather than like an empty string. The words
    `none`, `null` and `nil` are also treated as unset: writing `KEY=None` means
    "unset", and silently sending a request to a host called `null` would be a
    confusing failure.
    """
    value = os.environ.get(name)
    if value is None:
        return None
    stripped = value.strip()
    if not stripped or stripped.lower() in ("none", "null", "nil"):
        return None
    return stripped


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


@dataclass(frozen=True)
class Settings:
    """Defaults for one run: registry credentials plus environment limits."""

    model: str = DEFAULT_MODEL_NAME
    api_key: str | None = None
    api_base: str | None = None
    timeout: float = DEFAULT_TIMEOUT
    concurrency: int = DEFAULT_CONCURRENCY
    budget_usd: float | None = None
    budget_window: str = DEFAULT_BUDGET_WINDOW

    @classmethod
    def from_environment(cls) -> "Settings":
        """Run limits only; model credentials must be supplied separately."""
        budget = _env("JOBTRACKER_BUDGET")
        return cls(
            model=DEFAULT_MODEL_NAME,
            api_key=None,
            api_base=None,
            timeout=_env_float("JOBTRACKER_TIMEOUT", DEFAULT_TIMEOUT),
            concurrency=_env_int("JOBTRACKER_CONCURRENCY", DEFAULT_CONCURRENCY),
            budget_usd=float(budget) if budget is not None else None,
            budget_window=_env("JOBTRACKER_BUDGET_WINDOW") or DEFAULT_BUDGET_WINDOW,
        )

    @classmethod
    def from_registry(cls, selector: str | None) -> "Settings":
        """Resolve a registry model name (or raw litellm id) plus run limits."""
        resolved = open_registry(KeyringStore(SERVICE)).resolve_model(selector)
        return cls.from_environment().with_overrides(
            model=resolved.model,
            api_key=resolved.api_key,
            api_base=resolved.api_base,
        )

    def with_overrides(self, **kwargs: object) -> "Settings":
        """Return a copy with the given fields replaced, ignoring None values.

        Flags are optional, so "not passed" must not clear a configured default.
        """
        given = {key: value for key, value in kwargs.items() if value is not None}
        return replace(self, **given)

    def check(self) -> None:
        """Raise if the settings cannot work together.

        The key and the model are independent settings, which means they can be
        paired wrongly — a TypeSafe key with an OpenAI model fails deep inside the
        provider with an opaque auth error. Comparing the key's shape to the
        model's provider catches that here, with a message that names the fix.

        Only conclusive mismatches are reported: an unrecognised key shape (a
        proxy key, a gateway token) is allowed through, since this cannot know
        what an arbitrary endpoint accepts.
        """
        if not self.api_key:
            raise ValueError(
                "no API key for this model. Register one with "
                "`jobt add api-key <name>=<key>`."
            )

        provider = self.model.split("/", 1)[0] if "/" in self.model else ""
        expected = _KEY_PREFIXES.get(provider)
        if expected is None:
            return
        if self.api_key.startswith(expected):
            return
        matching = [name for name, prefix in _KEY_PREFIXES.items() if self.api_key.startswith(prefix)]
        hint = (
            f" This key looks like a {matching[0]} key, so the model "
            f"should be a {matching[0]} model."
            if matching
            else ""
        )
        raise ValueError(
            f"the model is {self.model!r}, but the registered API key does not "
            f"look like a {provider} key (expected it to start with {expected!r}).{hint}"
        )
