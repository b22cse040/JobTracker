"""The decision backend: `choice` questions through a Decisions API.

This is the backend the pipeline uses. It turns each instruction into a
Decisions-format `choice` question and sends it through Slowburn's
`SlowBurnLLM.call_decision`, which supplies the concurrency cap, retries with
backoff, per-call dollar accounting, and the backpressure that pauses instead of
crashing when a budget window is exhausted.

The Decisions API is what makes one backend cover every provider: LiteLLM
translates the same request for `typesafe/jev-latest` and `openai/gpt-6-luna`, so
only the model id differs. Both return a calibrated probability distribution per
question, which is exactly what `NERModel` needs — no parsing generated text.
"""

from __future__ import annotations

from typing import Any

from .base import SlowBurnBacked, build_worker
from .prompts import MAX_QUESTIONS


class DecisionBackend(SlowBurnBacked):
    """`ChoiceBackend` over a Decisions API through a SlowBurn worker."""

    async def choose_many(
        self, state: str, instructions: list[str], criteria: dict[str, str | None]
    ) -> list[dict[str, float]]:
        if not instructions:
            return []

        results: list[dict[str, float]] = []
        for start in range(0, len(instructions), MAX_QUESTIONS):
            chunk = instructions[start : start + MAX_QUESTIONS]
            results.extend(await self._ask(state, chunk, criteria))
        return results

    async def _ask(
        self, state: str, instructions: list[str], criteria: dict[str, str | None]
    ) -> list[dict[str, float]]:
        """Ask one Decisions request; returns one distribution per instruction."""
        questions = [
            {
                "type": "choice",
                "name": f"q{i}",
                "instructions": instruction,
                "choices": [
                    {"value": label, "description": description}
                    for label, description in criteria.items()
                ],
            }
            for i, instruction in enumerate(instructions)
        ]
        response = await self.llm.call_decision(input=state or "", questions=questions)

        # Answers carry the question name, so index by name: a short or reordered
        # response then fails loudly instead of silently pairing labels with the
        # wrong fragments.
        by_name = {answer.name: answer for answer in response.answers}
        results: list[dict[str, float]] = []
        for i in range(len(instructions)):
            answer = by_name[f"q{i}"]
            probs = {label: 0.0 for label in criteria}
            for probability in answer.probabilities:
                probs[str(probability.value)] = float(probability.probability)
            total = sum(probs.values()) or 1.0
            results.append({label: value / total for label, value in probs.items()})
        return results


def create_backend(
    *,
    model: str,
    api_key: str | None = None,
    api_base: str | None = None,
    timeout: float = 60.0,
    name: str | None = None,
    pool: Any = None,
    limits: Any = None,
    **kwargs: Any,
) -> DecisionBackend:
    """Build a decision backend around a fresh Slowburn worker.

    `api_key` defaults to None, which tells LiteLLM to resolve the key from the
    provider's own environment variable — the normal case. Pass it explicitly only
    to override that.

    Pass `pool` (a `LimitPool` from `pipeline.build_limit_pool_for`) to share one
    concurrency cap and budget across many workers — the CLI creates one worker
    per message, so without a shared pool the cap would multiply per message.

    `limits` builds a standalone worker's own limits instead; the two are
    mutually exclusive because a worker takes either a pool or a limit config.
    """
    llm = build_worker(
        model=model,
        api_key=api_key,
        api_base=api_base,
        timeout=timeout,
        name=name,
        pool=pool,
        limits=limits,
    )
    return DecisionBackend(llm, name=name)
