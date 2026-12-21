"""Mail access: authenticate, fetch messages, and parse them down to plain text."""

from .imap import IMAPService, to_imap_criteria
from .message import Mail
from .parse import decode_header_value, html_to_text
from .service import MailService

__all__ = [
    "IMAPService",
    "Mail",
    "MailService",
    "decode_header_value",
    "html_to_text",
    "to_imap_criteria",
]
