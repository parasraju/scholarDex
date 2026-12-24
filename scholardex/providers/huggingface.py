"""Hugging Face Papers: public AI and computer-science paper search.

Only the original abstract (summary), not the Hub's AI-generated summary,
is used as research evidence. Full text is retrieved from the arXiv copy.
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

import requests

from ..models import Paper, PaperRef
from . import register
from ._common import TIMEOUT, USER_AGENT, arxiv_id, mapping, number, sequence, string

_API = "https://huggingface.co/api/papers"


def _identifier(ref: PaperRef) -> str:
    if ref.kind == "arxiv":
        return arxiv_id(ref.value)
    if ref.kind != "url":
        return ""
    try:
        parsed = urlsplit(ref.value)
        if parsed.scheme not in ("https", "http") or parsed.hostname not in (
            "huggingface.co", "www.huggingface.co", "hf.co",
        ):
            return ""
        if parsed.username or parsed.password:
            return ""
        path = unquote(parsed.path).strip("/")
        prefix, _, identifier = path.partition("/")
        if prefix != "papers":
            return ""
        return arxiv_id(identifier)
    except ValueError:
        return ""


def _from_item(item: dict) -> Paper:
    # Search responses can wrap metadata in `paper`, unlike /api/papers/{id}.
    raw = mapping(item.get("paper")) or item
    identifier = arxiv_id(raw.get("id"))
    title = string(raw.get("title"))
    if not identifier or not title:
        return Paper("")
    year = number(string(raw.get("publishedAt"))[:4])
    authors = []
    for author in sequence(raw.get("authors")):
        name = string(mapping(author).get("name")) if isinstance(author, dict) else string(author)
        if name:
            authors.append(name)
    # Hub upvotes are not citations.
    return Paper(
        title=title,
        authors=authors,
        year=year,
        source="Hugging Face Papers",
        url=f"https://huggingface.co/papers/{identifier}",
        oa_url=f"https://arxiv.org/abs/{identifier}",
        pdf_url=f"https://arxiv.org/pdf/{identifier}",
        arxiv_id=identifier,
        abstract=string(raw.get("summary")),
    )


class HuggingFaceProvider:
    name = "huggingface"

    def search(self, query: str, limit: int = 5) -> list[Paper]:
        if not query.strip() or limit <= 0:
            return []
        response = requests.get(
            f"{_API}/search",
            params={"q": query[:250], "limit": min(limit, 100)},
            headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, allow_redirects=False,
        )
        response.raise_for_status()
        raw = response.json()
        items = raw if isinstance(raw, list) else sequence(mapping(raw).get("papers"))
        return [paper for item in items if (paper := _from_item(mapping(item))).title][:limit]

    def can_resolve(self, ref: PaperRef) -> bool:
        return bool(_identifier(ref))

    def resolve(self, ref: PaperRef) -> Paper | None:
        identifier = _identifier(ref)
        if not identifier:
            return None
        response = requests.get(
            f"{_API}/{identifier}",
            headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, allow_redirects=False,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        paper = _from_item(mapping(response.json()))
        if paper.arxiv_id.casefold() == identifier.casefold():
            return paper
        if not re.search(r"v\d+$", identifier, re.I) and re.sub(
            r"v\d+$", "", paper.arxiv_id, flags=re.I
        ).casefold() == identifier.casefold():
            return paper
        return None


register(HuggingFaceProvider())
