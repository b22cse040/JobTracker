"""Per-request usage accounting attached to a recognition result.

Slowburn reports the dollar cost of every call it makes, so a `RequestUsage`
normally carries that figure directly. `price_for` remains for the cases where
only token counts are known (a hand-built record, or a price quoted before any
call is made).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from slowburn import PricingCache
from slowburn.pricing import ModelNotFoundError


def price_for(model: str) -> tuple[float, float] | None:
    """Slowburn's `(input, output)` cost per token in USD, or None if unknown.

    Delegates to the pricing cache Slowburn itself accounts against, so a quoted
    price and a reported cost can never disagree. Providers report versioned ids
    (`jev-1.14.0`) while configuration uses the unversioned name, so both are
    tried — and a `jev-*` id missing from the table falls back to `jev-latest`.
    """
    candidates = [model]
    if "/" in model:
        provider, bare = model.split("/", 1)
        candidates += [bare, f"{provider}/{bare}"]
        if bare.startswith("jev"):
            candidates.append("typesafe/jev-latest")
    elif model.startswith("jev"):
        candidates.append(f"typesafe/{model}")

    for candidate in candidates:
        try:
            return PricingCache.get_token_costs(candidate)
        except ModelNotFoundError:
            continue
    return None


@dataclass(frozen=True)
class RequestUsage:
    """Token usage, model, and (when known) dollar cost for one request.

    `reported_cost` is the authoritative figure Slowburn recorded for the call.
    When it is absent the cost is derived from the model's published price.
    """

    model: str
    input_tokens: int | None
    output_tokens: int | None
    reported_cost: float | None = None

    def total_tokens(self) -> int:
        return (self.input_tokens or 0) + (self.output_tokens or 0)

    def cost_usd(self) -> float | None:
        """USD cost of this request, or None if it cannot be determined."""
        if self.reported_cost is not None:
            return self.reported_cost
        price = price_for(self.model)
        if price is None:
            return None
        input_price, output_price = price
        return (self.input_tokens or 0) * input_price + (self.output_tokens or 0) * output_price


@dataclass
class Usage:
    """Usage across every request made for one message.

    `per_request` holds one entry per backend request, in the order they were
    issued; the aggregate counts derive from it.
    """

    per_request: list[RequestUsage]

    def requests(self) -> int:
        return len(self.per_request)

    def input_tokens(self) -> int:
        return sum(r.input_tokens or 0 for r in self.per_request)

    def output_tokens(self) -> int:
        return sum(r.output_tokens or 0 for r in self.per_request)

    def total_tokens(self) -> int:
        return self.input_tokens() + self.output_tokens()

    def cost_usd(self) -> float | None:
        """USD cost of every request, or None if any request's cost is unknown."""
        total = 0.0
        for request in self.per_request:
            cost = request.cost_usd()
            if cost is None:
                return None
            total += cost
        return total

    def summary(self) -> dict:
        return {
            "requests": self.requests(),
            "input_tokens": self.input_tokens(),
            "output_tokens": self.output_tokens(),
            "total_tokens": self.total_tokens(),
        }

    def as_dict(self) -> dict:
        return {**self.summary(), "per_request": [asdict(r) for r in self.per_request]}
