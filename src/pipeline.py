"""End-to-end pipeline: classify the lifecycle status, then run NER.

`invoke` is the convenience entry point: it builds a backend and delegates to
`invoke_with`, which classifies the message's lifecycle status and only runs
entity recognition when the status is not `Not-Relevant`. Reuse one backend
across many texts by calling `invoke_with` directly. An irrelevant email never
reaches `NERModel.recognize`.

Concurrency and budget are enforced by the shared `LimitPool` a backend's worker
is built on, not by this module: every call — relevance gate or NER — acquires
from the same pool, so the in-flight cap and the dollar budget are global no
matter how many messages run at once.

The API key comes from `Settings`, which resolves it from the user-level registry
(and the OS keychain), so a stray provider environment variable cannot silently
override it.
"""

from __future__ import annotations

from typing import Any

from slowburn import build_limit_pool

from choice_backend import ChoiceBackend
from lifecycle import NOT_RELEVANT, classify_lifecycle
from ner import NERModel
from ner.model import Result
from ner.models.decisions import create_backend
from ner.schema import DEFAULT_SCHEMA
from settings import Settings, normalize_budget_window
from usage import Usage


def build_limit_pool_for(model: str, settings: Settings | None = None) -> Any:
    """Build one limit pool shared by every worker in a run.

    A pool — rather than per-worker limits — is what makes the caps real: each
    message gets its own worker (so its cost is attributable), but all of them
    acquire from this pool, so concurrency bounds total in-flight requests and
    the budget bounds total spend.

    The credential and base URL live on the pool because each worker is built
    from it; a worker never has to be told where to send the request.
    """
    settings = settings or Settings.from_registry(None)
    limits: dict[str, Any] = {"concurrency": settings.concurrency}
    if settings.budget_usd is not None:
        window = normalize_budget_window(settings.budget_window)
        limits[f"budget_per_{window}"] = settings.budget_usd
    return build_limit_pool(
        model=model,
        api_key=settings.api_key,
        api_base=settings.api_base,
        timeout=settings.timeout,
        limits=limits,
    )


async def invoke(text: str, *, model: str | None = None, settings: Settings | None = None) -> Result:
    """Classify `text`, then recognize entities when it is relevant.

    Builds a fresh backend, then delegates to `invoke_with`. Use `invoke_with`
    directly to reuse one backend across many texts, and a shared limit pool to
    bound a whole run.
    """
    settings = settings or Settings.from_registry(None)
    backend = create_backend(
        model=model or settings.model,
        api_key=settings.api_key,
        api_base=settings.api_base,
        timeout=settings.timeout,
    )
    try:
        return await invoke_with(backend, text)
    finally:
        backend.close()


async def invoke_with(backend: ChoiceBackend, text: str) -> Result:
    """Classify `text` and recognize entities using `backend`.

    The returned `Result` always carries `status` and `action_required`; when the
    status is `Not-Relevant`, `recognize` never runs and `entities`/`trace` are
    empty.

    `result.usage` covers **only this call**, not everything the backend has done
    so far. A backend accumulates usage across calls, so the request list is
    snapshotted before and after; without that, a caller looping over mails and
    summing the results would double-count every earlier mail.
    """
    tracker = getattr(backend, "usage", None)
    before = len(tracker.per_request) if tracker is not None else 0

    decision = await classify_lifecycle(backend, text)
    if decision.status == NOT_RELEVANT:
        usage = Usage(per_request=_since(tracker, before, decision))
        return Result(
            text=text,
            entities=[],
            trace=[],
            usage=usage,
            status=decision.status,
            action_required=decision.action_required,
        )
    model = NERModel(backend, schema=DEFAULT_SCHEMA)
    result = await model.recognize(text)
    result.status = decision.status
    result.action_required = decision.action_required
    result.usage = Usage(per_request=_since(tracker, before, result))
    return result


def _since(tracker: Any, before: int, result: Result) -> list:
    """This call's requests only, falling back to the result's own usage."""
    if tracker is None:
        return list(result.usage.per_request)
    return list(tracker.per_request[before:])
