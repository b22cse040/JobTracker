"""Map a mail and its NER result onto a dump record."""

from __future__ import annotations

import time
from email.utils import parseaddr
from typing import Iterable

from choice_backend import ChoiceBackend
from dump.record import MailResult
from lifecycle import NOT_RELEVANT
from mail.message import Mail
from ner.model import Result
from pipeline import invoke_with
from usage import Usage


def to_record(
    mail: Mail,
    result: Result,
    processed_at: float,
    usage: Usage,
    exclude_sender: bool = False,
) -> MailResult:
    """Summarize `result` as one `MailResult`.

    `name` is the highest-scoring person (earliest occurrence breaks ties), or
    None when no person was recognized. Organizations and roles keep first-seen
    order and are de-duplicated. `usage` covers this mail only.

    Set `exclude_sender` when reading a sent folder: there `From` is the mailbox
    owner, so the sender's own name is dropped from the candidates and `name`
    names the correspondent instead.
    """
    people = [entity for entity in result.entities if entity.label == "person"]
    if exclude_sender:
        own = _sender_tokens(mail)
        if own:
            people = [entity for entity in people if not _is_sender(entity.text, own)]
    name = None
    if people:
        best = max(people, key=lambda entity: (entity.score, -entity.start))
        name = best.text.strip() or None
    return MailResult(
        email_id=mail.id,
        name=name,
        organizations=_unique(
            entity.text for entity in result.entities if entity.label == "organization"
        ),
        roles=_unique(entity.text for entity in result.entities if entity.label == "role"),
        status=result.status or NOT_RELEVANT,
        action_required=result.action_required,
        processed_at=processed_at,
        text=result.text,
        usage=usage,
    )


def _sender_tokens(mail: Mail) -> set[str]:
    """Lower-cased words of the sender's name, used to spot name variants.

    `Avery Quinn Chen` and `Avery Chen` share tokens, so matching on words
    catches the shortened forms NER often produces; matching the whole string
    would miss them. The local part of the address is included too, since the
    model sometimes returns the handle itself (e.g. `averychen`) as a person.
    """
    name, address = parseaddr(mail.sender)
    tokens = {token for token in _normalize(name).split() if token}
    local = address.split("@")[0] if address else ""
    if local:
        tokens.add(_normalize(local))
    return tokens


def _is_sender(text: str, own_tokens: set[str]) -> bool:
    """True when `text` is the sender: every one of its words belongs to them."""
    tokens = [token for token in _normalize(text).split() if token]
    return bool(tokens) and all(token in own_tokens for token in tokens)


def _normalize(value: str) -> str:
    """Casefold and collapse whitespace so `A  B` matches `a b`."""
    return " ".join(value.split()).casefold()


def _unique(texts: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    values: list[str] = []
    for text in texts:
        value = text.strip()
        if value and value not in seen:
            seen.add(value)
            values.append(value)
    return values


async def process_mail(
    mail: Mail, backend: ChoiceBackend, exclude_sender: bool = False
) -> MailResult:
    """Run the relevance gate + NER over `mail.text` and build its record.

    `backend.usage` is that backend's complete request list: each message gets its
    own worker, whose reporter accumulates only this message's calls. No
    before/after diffing is needed.
    """
    result = await invoke_with(backend, mail.text)
    usage = Usage(per_request=list(backend.usage.per_request))
    return to_record(mail, result, time.time(), usage, exclude_sender=exclude_sender)
