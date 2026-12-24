"""Small normalization helpers for untrusted bibliographic API responses."""

from __future__ import annotations

import html
import re
from urllib.parse import unquote, urlsplit

USER_AGENT = "ScholarDex/1.0.0 (+https://github.com/parasraju/scholarDex)"
TIMEOUT = (5, 15)

ARXIV_ID_RE = re.compile(
    r"(?:\d{4}\.\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v\d+)?", re.I
)
DOI_RE = re.compile(r"10\.\d{4,9}/\S+", re.I)


def string(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def sequence(value) -> list:
    return value if isinstance(value, list) else []


def number(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def authors(values) -> list[str]:
    return [name for val in sequence(values) if (name := string(val))]


def strip_markup(value) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", string(value)))
    return " ".join(text.split())


def doi(value) -> str:
    value = string(value)
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() in ("https", "http") and parsed.hostname in ("doi.org", "dx.doi.org"):
            value = unquote(parsed.path.lstrip("/"))
    except ValueError:
        return ""
    if value.lower().startswith("doi:"):
        value = value[4:].strip()
    return value if DOI_RE.fullmatch(value) else ""


def arxiv_id(value) -> str:
    value = string(value)
    if value.lower().startswith("arxiv:"):
        value = value[6:].strip()
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() in ("https", "http") and parsed.hostname in (
            "arxiv.org", "www.arxiv.org", "export.arxiv.org"
        ):
            path = unquote(parsed.path.strip("/"))
            prefix, _, value = path.partition("/")
            if prefix not in ("abs", "pdf", "html"):
                return ""
    except ValueError:
        return ""
    if value.lower().endswith(".pdf"):
        value = value[:-4]
    return value if ARXIV_ID_RE.fullmatch(value) else ""


def public_link(value) -> str:
    """Return only plausible HTTP(S) scholarly links, never file or script URLs."""
    value = string(value)
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme.lower() in ("https", "http")
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not any(ord(char) < 32 for char in value)
        ):
            return value
    except ValueError:
        pass
    return ""
