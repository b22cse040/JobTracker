"""The per-email record written by every `ResultDump`."""

from __future__ import annotations

from dataclasses import dataclass

from usage import Usage


@dataclass(frozen=True)
class MailResult:
    """One processed mail: who/what it mentions, its status, when, and what it cost."""

    email_id: str
    name: str | None
    organizations: list[str]
    roles: list[str]
    status: str
    action_required: bool
    processed_at: float
    text: str
    usage: Usage

    def as_dict(self) -> dict:
        return {
            "email_id": self.email_id,
            "name": self.name,
            "organizations": self.organizations,
            "roles": self.roles,
            "status": self.status,
            "action_required": self.action_required,
            "processed_at": self.processed_at,
            "text": self.text,
            "usage": self.usage.summary(),
        }
