"""A single mail, generalized to its envelope plus plain-text body.

`Mail` is transport-agnostic: it describes what arrived and who it was between,
with the body already reduced to plain text. Anything derived from the body —
people, organizations, roles, job status — belongs to the pipeline, not here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Mail:
    """One message handed to the NER pipeline.

    Addressing mirrors the RFC 5322 headers: `sender` is `From`, `to` is `To`,
    and `cc`/`bcc` are `Cc`/`Bcc`. They hold the raw header values (a display
    name plus address, decoded from RFC 2047 when encoded) because that is what
    the sender wrote; split out addresses with `email.utils.getaddresses` if you
    need structured values.

    `text` is always plain text: HTML parts are converted and markup is never
    passed on to the model.
    """

    id: str
    subject: str
    sender: str
    to: str = ""
    cc: str = ""
    bcc: str = ""
    received_at: str | None = None
    text: str = ""
