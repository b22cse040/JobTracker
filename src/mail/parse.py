"""Turn mail bodies and headers into plain text.

HTML is parsed with BeautifulSoup: markup, comments, scripts and styles are
dropped, and only the visible content text is kept. No HTML ever reaches the
NER pipeline.
"""

from __future__ import annotations

from email.header import decode_header, make_header

from bs4 import BeautifulSoup

_SKIP_TAGS = ("head", "noscript", "script", "style", "title")
_BLOCK_TAGS = (
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre",
    "section", "table", "td", "th", "tr", "ul",
)


def html_to_text(html: str) -> str:
    """Return only the visible text of `html`, with markup dropped."""
    if not html:
        return ""

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(_SKIP_TAGS):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_after("\n\n")

    return _normalize(soup.get_text())


def _normalize(text: str) -> str:
    """Collapse whitespace runs, keeping at most one blank line between blocks."""
    lines: list[str] = []
    for line in text.replace("\xa0", " ").splitlines():
        compact = line.strip()
        if compact:
            lines.append(compact)
        elif lines and lines[-1] != "":
            lines.append("")
    return "\n".join(lines).strip()


def decode_header_value(value: str) -> str:
    """Decode an RFC-2047 header (e.g. `=?UTF-8?B?...?=`), falling back to raw."""
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (LookupError, UnicodeDecodeError, ValueError):
        return value
