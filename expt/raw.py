"""Raw single-call backends: one request per question set, no NER orchestration.

`compare.py` compares *one call* of each method, not the full NER pipeline:

  generative  ask for JSON: relevant? and if so, which lifecycle status
  decisions   ask typed `choice` questions: the same two answers

Each backend here issues exactly the requests `choose_many` is asked for and
nothing more. The NER pipeline in `ner/` is what the real product uses, but it
makes many calls per mail by design (segment, nominate, verify, polish), which
would swamp a comparison of the two APIs.

This module is an experiment/baseline and lives in `expt/` on purpose; nothing
in `src/` imports it.
"""

from __future__ import annotations

import json
from typing import Any

from ner.models.base import SlowBurnBacked


class RawDecisionBackend(SlowBurnBacked):
    """One Decisions request per `choose_many`, questions sent as-is."""

    async def choose_many(
        self, state: str, instructions: list[str], criteria: dict[str, str | None]
    ) -> list[dict[str, float]]:
        if not instructions:
            return []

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


class RawGenerativeBackend(SlowBurnBacked):
    """One chat completion per `choose_many`, asked for JSON, parsed to one-hot."""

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
            "You are a precise classifier. Answer each numbered question by selecting "
            "exactly one of the allowed labels, and return a single JSON object mapping "
            "each question number (as a string) to the chosen label. Choose the label "
            f"text exactly as given.\n\nAllowed labels:\n{label_lines}"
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


def create_generative(*, model: str, api_key: str | None = None, **kwargs: Any) -> RawGenerativeBackend:
    from ner.models.base import build_worker

    return RawGenerativeBackend(build_worker(model=model, api_key=api_key, **kwargs))


def create_decision(*, model: str, api_key: str | None = None, **kwargs: Any) -> RawDecisionBackend:
    from ner.models.base import build_worker

    return RawDecisionBackend(build_worker(model=model, api_key=api_key, **kwargs))
