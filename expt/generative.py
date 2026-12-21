"""The generative backend: chat completions that must be parsed into labels.

This backend exists **only** for `compare.py`, to price the alternative approach
against the Decisions API. It is not used by the pipeline.

A generative chat model answers with text, not a calibrated distribution, so this
backend asks it to pick exactly one allowed label per question as JSON and
returns a one-hot distribution over the criteria. That difference is the point of
the comparison: the same questions, the same `NERModel`, but confidence has to be
inferred from what the model happened to type.

Requests still go through a SlowBurn worker (`call_llm`), so it gets the same
concurrency cap, retries and cost accounting as the decision backend.

This module is an experiment/baseline and lives in `expt/` on purpose; nothing
in `src/` imports it.
"""

from __future__ import annotations

import json
from typing import Any

from ner.models.base import SlowBurnBacked, build_worker


class GenerativeBackend(SlowBurnBacked):
    """`ChoiceBackend` over chat completions, parsing one label per question."""

    async def choose_many(
        self, state: str, instructions: list[str], criteria: dict[str, str | None]
    ) -> list[dict[str, float]]:
        if not instructions:
            return []

        label_lines = "\n".join(
            f"- {label}" if description is None else f"- {label}: {description}"
            for label, description in criteria.items()
        )
        system = (
            "You are a precise NER classifier. Answer each numbered question by selecting "
            "exactly one of the allowed labels, and return a single JSON object mapping each "
            "question number (as a string) to the chosen label. Choose the label text exactly "
            f"as given.\n\nAllowed labels:\n{label_lines}"
        )
        parts = []
        if state:
            parts.append(f"Passage:\n{state}\n")
        parts.append("Questions:")
        for i, instruction in enumerate(instructions):
            parts.append(f"{i}. {instruction}")

        content = await self.llm.call_llm(
            prompt="\n".join(parts),
            system_prompt=system,
            litellm_params={"response_format": {"type": "json_object"}},
        )

        answers = _parse(content)
        normalized = {label.strip(): label for label in criteria}
        uniform = {label: 1.0 / len(criteria) for label in criteria}
        results: list[dict[str, float]] = []
        for i in range(len(instructions)):
            chosen = answers.get(str(i))
            if isinstance(chosen, str) and chosen.strip() in normalized:
                label = normalized[chosen.strip()]
                results.append({k: (1.0 if k == label else 0.0) for k in criteria})
            elif isinstance(chosen, str) and chosen in criteria:
                results.append({k: (1.0 if k == chosen else 0.0) for k in criteria})
            else:
                results.append(dict(uniform))
        return results


def _parse(content: str) -> dict:
    """Parse the JSON object from a model response, tolerating code fences."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            return {}
        try:
            data = json.loads(content[start : end + 1])
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


def create_backend(
    *,
    model: str,
    api_key: str | None = None,
    api_base: str | None = None,
    timeout: float = 60.0,
    name: str | None = None,
    pool: Any = None,
) -> GenerativeBackend:
    """Build a generative backend around a fresh Slowburn worker.

    Like the decision backend, `api_key` is supplied by the caller (the
    experiment reads it from the registry), and `pool` shares one concurrency
    cap and budget across workers.
    """
    llm = build_worker(
        model=model,
        api_key=api_key,
        api_base=api_base,
        timeout=timeout,
        name=name,
        pool=pool,
    )
    return GenerativeBackend(llm, name=name)
