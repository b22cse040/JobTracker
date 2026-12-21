"""IMAP-backed `MailService`, authenticating with a Gmail app password.

Unlike the OAuth transport there is no client secret and no refresh token: a
16-character app password (generated once at
<https://myaccount.google.com/apppasswords>) stands in for the account password
and keeps working until it is revoked or the account password changes.

Gmail search syntax (`in:inbox newer_than:7d`) is not IMAP, so a small subset is
translated into IMAP `SEARCH` criteria by `to_imap_criteria`. Anything the
translator does not recognise raises rather than being ignored, so a typo can
never silently fetch the wrong mail.
"""

from __future__ import annotations

import email
import imaplib
from datetime import date, timedelta
from email import policy
from typing import Iterator

from .message import Mail
from .parse import decode_header_value, html_to_text
from .service import MailService

DEFAULT_HOST = "imap.gmail.com"
DEFAULT_PORT = 993
DEFAULT_MAILBOX = "INBOX"
# imaplib has no timeout of its own; without one an unreachable host stalls the
# whole run instead of failing.
DEFAULT_TIMEOUT = 30.0

# IMAP dates must use English month abbreviations regardless of system locale,
# so build them explicitly instead of formatting with %b.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# Terms that describe which mailbox to read; the mailbox is chosen by `select`.
_INERT_TERMS = frozenset({"in:inbox", "in:anywhere", "in:all"})

_TEXT_FIELDS = {"from": "FROM", "to": "TO", "cc": "CC", "subject": "SUBJECT"}


def _tokenize(query: str) -> list[str]:
    """Split on whitespace, keeping `"quoted phrases"` together.

    Inside quotes a backslash escapes the next character, so a value containing a
    literal `"` can be written as `\\"`.
    """
    tokens: list[str] = []
    current: list[str] = []
    quoted = False
    escaped = False
    for char in query:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\" and quoted:
            escaped = True
        elif char == '"':
            quoted = not quoted
            current.append(char)
        elif char.isspace() and not quoted:
            if current:
                tokens.append("".join(current))
                current = []
        else:
            current.append(char)
    if current:
        tokens.append("".join(current))
    return tokens


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _days(value: str) -> int:
    """Parse a `newer_than:` duration such as `7d`, `2m` or `1y`."""
    units = {"d": 1, "m": 30, "y": 365}
    if value and value[-1].lower() in units and value[:-1].isdigit():
        return int(value[:-1]) * units[value[-1].lower()]
    if value.isdigit():
        return int(value)
    raise ValueError(f"invalid duration {value!r}; expected something like 7d, 2m or 1y")


def _imap_date(day: date) -> str:
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def to_imap_criteria(query: str, today: date | None = None) -> str:
    """Translate a Gmail-style query into IMAP SEARCH criteria.

    Supported: `newer_than:`/`older_than:` (d/m/y), `from:`, `to:`, `cc:`,
    `subject:`, `is:read`, `is:unread`, the inert `in:` mailbox terms, and bare
    words (matched anywhere with `TEXT`). Anything else raises `ValueError`.
    """
    today = today or date.today()
    parts: list[str] = []
    for token in _tokenize(query or ""):
        low = token.lower()
        if low in _INERT_TERMS:
            continue
        if ":" not in token:
            parts.append(f'TEXT "{_escape(_unquote(token))}"')
            continue

        key, _, value = token.partition(":")
        key, value = key.lower(), _unquote(value)
        if key in ("newer_than", "older_than"):
            day = today - timedelta(days=_days(value))
            parts.append(f"{'SINCE' if key == 'newer_than' else 'BEFORE'} {_imap_date(day)}")
        elif key in _TEXT_FIELDS:
            parts.append(f'{_TEXT_FIELDS[key]} "{_escape(value)}"')
        elif key == "is" and value.lower() in ("read", "unread"):
            parts.append("SEEN" if value.lower() == "read" else "UNSEEN")
        else:
            raise ValueError(
                f"unsupported query term {token!r}. Supported: newer_than:, older_than:, "
                "from:, to:, cc:, subject:, is:read, is:unread, in:inbox, and bare words."
            )
    return " ".join(parts) or "ALL"


class IMAPService(MailService):
    """Read-only Gmail mailbox over IMAP.

    Parameters
    ----------
    username:
        The full Gmail address, e.g. `you@gmail.com`.
    password:
        A Google **app password**, not the account password.
    host, port:
        IMAP server; defaults to Gmail over SSL.
    mailbox:
        Mailbox to read; defaults to `INBOX`.
    """

    def __init__(
        self,
        username: str,
        password: str,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        mailbox: str = DEFAULT_MAILBOX,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        super().__init__()
        self.username = username
        self.password = password
        self.host = host
        self.port = port
        self.mailbox = mailbox
        self.timeout = timeout
        self._conn: imaplib.IMAP4_SSL | None = None

    def authenticate(self) -> None:
        if not self.username or not self.password:
            raise ValueError(
                "no mail address or token configured. Run `jobt add mail <address>` "
                "and `jobt add mail-token <16-char token>`. Create an app password at "
                "https://myaccount.google.com/apppasswords"
            )
        try:
            conn = imaplib.IMAP4_SSL(self.host, self.port, timeout=self.timeout)
        except OSError as exc:
            raise RuntimeError(
                f"could not connect to {self.host}:{self.port} within {self.timeout}s: {exc}"
            ) from exc
        # Google displays app passwords in four groups of four; the spaces are cosmetic.
        try:
            conn.login(self.username, self.password.replace(" ", ""))
        except imaplib.IMAP4.error as exc:
            conn.logout()
            raise RuntimeError(
                f"IMAP login failed for {self.username}: {exc}. Use a Google app password "
                "(not the account password); it requires 2-Step Verification on the account."
            ) from exc
        # Mailbox names may contain spaces or brackets (`[Gmail]/Sent Mail`), and
        # imaplib sends the argument verbatim, so it must be quoted itself.
        try:
            status, _ = conn.select(f'"{self.mailbox}"', readonly=True)
        except imaplib.IMAP4.error as exc:
            conn.logout()
            raise RuntimeError(f"could not select mailbox {self.mailbox!r} on {self.host}: {exc}") from exc
        if status != "OK":
            conn.logout()
            raise RuntimeError(
                f"could not select mailbox {self.mailbox!r} on {self.host}. "
                'Gmail uses INBOX or quoted names such as "[Gmail]/Sent Mail".'
            )
        self._conn = conn
        self._authenticated = True

    def _list_ids(self, query: str, limit: int) -> Iterator[str]:
        """Yield matching message ids newest first; all of them when `limit <= 0`."""
        conn = self._client()
        status, data = conn.uid("SEARCH", None, to_imap_criteria(query))
        if status != "OK":
            raise RuntimeError(f"IMAP search failed for {query!r}: {data}")
        uids = data[0].split()
        selected = uids if limit <= 0 else uids[-limit:]
        for uid in reversed(selected):
            yield uid.decode()

    def _fetch_raw(self, message_id: str) -> dict:
        conn = self._client()
        status, data = conn.uid("FETCH", message_id, "(BODY.PEEK[])")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            raise RuntimeError(f"IMAP fetch failed for message {message_id}: {data}")
        return {"uid": message_id, "raw": data[0][1]}

    def parse(self, raw: dict) -> Mail:
        message = email.message_from_bytes(raw["raw"], policy=policy.default)
        return Mail(
            id=raw.get("uid", ""),
            subject=_header(message, "Subject"),
            sender=_header(message, "From"),
            to=_header(message, "To"),
            cc=_header(message, "Cc"),
            bcc=_header(message, "Bcc"),
            received_at=_header(message, "Date") or None,
            text=self._plain_text(message),
        )

    @classmethod
    def _plain_text(cls, message) -> str:
        """Prefer text/plain parts; only convert HTML when no plain part exists."""
        plain: list[str] = []
        html: list[str] = []
        for part in message.walk():
            if part.get_content_maintype() == "multipart":
                continue
            if part.get_content_disposition() == "attachment" or part.get_filename():
                continue
            content_type = part.get_content_type()
            if content_type == "text/plain":
                plain.append(_part_text(part))
            elif content_type == "text/html":
                html.append(_part_text(part))
        if plain:
            return "\n\n".join(text.strip() for text in plain if text.strip())
        return "\n\n".join(converted for converted in map(html_to_text, html) if converted)

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except imaplib.IMAP4.error:
                pass
            self._conn.logout()
            self._conn = None
            self._authenticated = False

    def _client(self) -> imaplib.IMAP4_SSL:
        if self._conn is None:
            raise RuntimeError("IMAPService is not authenticated; call authenticate() first")
        return self._conn


def _header(message, name: str) -> str:
    """Return a header value as text, decoding RFC 2047 encoded words.

    `policy.default` already decodes most headers, but returns a header object
    rather than a plain string, so this normalises both cases.
    """
    value = message.get(name)
    return decode_header_value(str(value)) if value is not None else ""


def _part_text(part) -> str:
    """Decode one MIME part to text, tolerating unknown charsets and bad bytes."""
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError):
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace")
    return content if isinstance(content, str) else str(content)
