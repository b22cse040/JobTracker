"""Shared plumbing for backends built on a SlowBurn worker.

Both backends in this package are a thin adaptation over a `SlowBurnLLM`, so the
cost accounting lives here: Slowburn records a call when it finishes, and reading
its `CostReporter` gives the exact per-call figures without duplicating any
bookkeeping.
"""

from __future__ import annotations

import logging
from typing import Any

from slowburn import SlowBurnLLM, create_llm
from slowburn import _DEFAULT_DECISION_RETRY_ON, _DEFAULT_RETRY_ON
from slowburn.config import slowburn_config

from usage import RequestUsage, Usage

# Concurry warns on every call that actual token usage exceeded the pre-call
# estimate. That is expected for decision models (the estimate is a character
# heuristic; the provider reports the real count), so the warning is noise here.
logging.getLogger("concurry.core.limit.limit").setLevel(logging.ERROR)


def build_worker(
    *,
    model: str,
    api_key: str | None = None,
    api_base: str | None = None,
    timeout: float = 60.0,
    name: str | None = None,
    pool: Any = None,
    limits: Any = None,
) -> Any:
    """Create a `SlowBurnLLM` worker, optionally sharing an existing limit pool.

    Retries are configured explicitly rather than left to defaults. A worker built
    from a pool skips `create_llm`, which is where Slowburn normally installs its
    retry policy — so omitting them here silently disables retries, and a single
    dropped connection fails the whole message. Passing the same policy keeps a
    pooled worker behaving exactly like one built by `create_llm`.
    """
    retry = _retry_options()
    if pool is not None:
        return SlowBurnLLM.options(limits=pool, **retry).init(
            name=name or model,
            model_name=model,
            api_key=api_key,
            api_base=api_base,
            timeout=timeout,
        )
    return create_llm(
        model=model,
        api_key=api_key,
        api_base=api_base,
        timeout=timeout,
        limits=limits,
        name=name,
    )


def _retry_options() -> dict[str, Any]:
    """The retry policy `create_llm` would apply, as `SlowBurnLLM.options` kwargs.

    Mirrors `create_llm`: chat calls retry transient errors (including validation
    failures), while decision calls retry only transient transport errors, since a
    malformed Decisions request cannot be fixed by repeating it.
    """
    defaults = slowburn_config.defaults
    return {
        "num_retries": {"call_llm": defaults.num_retries, "call_decision": defaults.num_retries, "*": 0},
        "retry_on": {"call_llm": _DEFAULT_RETRY_ON, "call_decision": _DEFAULT_DECISION_RETRY_ON, "*": []},
        "retry_wait": {"call_llm": defaults.retry_wait, "call_decision": defaults.retry_wait, "*": 1},
        "retry_algorithm": {
            "call_llm": defaults.retry_algorithm,
            "call_decision": defaults.retry_algorithm,
            "*": defaults.retry_algorithm,
        },
        "retry_jitter": {"call_llm": defaults.retry_jitter, "call_decision": defaults.retry_jitter, "*": 0},
    }


class SlowBurnBacked:
    """A backend that delegates its requests to one SlowBurn worker.

    Parameters
    ----------
    llm:
        A live `SlowBurnLLM` worker. One worker per unit of cost attribution
        (the CLI creates one per message) makes that unit's `usage` exact.
    name:
        Human-readable label used in progress output and logs.
    """

    def __init__(self, llm: Any, name: str | None = None) -> None:
        self.llm = llm
        self.name = name or getattr(llm, "model_name", None) or "model"

    @property
    def reporter(self):
        """The worker's `CostReporter`, unwrapped from its future."""
        reporter = self.llm.get_reporter()
        return reporter.result() if hasattr(reporter, "result") else reporter

    @property
    def usage(self) -> Usage:
        """Every request this worker has made, in completion order.

        Rebuilt from the worker's `CostReporter` on each read, so no accounting
        is duplicated here — Slowburn already recorded it when the call
        finished.
        """
        return Usage(
            per_request=[
                RequestUsage(
                    model=call["model"],
                    input_tokens=call["input_tokens"],
                    output_tokens=call["output_tokens"],
                    reported_cost=call["cost_usd"],
                )
                for call in self.reporter.calls
            ]
        )

    def close(self) -> None:
        """Stop the underlying worker and release its pool slot."""
        self.llm.stop()
