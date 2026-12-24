"""Crossref bibliographic/DOI provider; links are metadata, not OA claims."""

from __future__ import annotations

from urllib.parse import quote

import requests

from ..models import Paper, PaperRef
from . import register
from ._common import (
    TIMEOUT, USER_AGENT, doi, mapping, number, public_link, sequence,
    string, strip_markup,
)

_API = "https://api.crossref.org/works"


def _clean_year(raw) -> int | None:
    dates = sequence(mapping(raw).get("date-parts"))
    parts = sequence(dates[0]) if dates else []
    return number(parts[0]) if parts else None


def _clean_abstract(text: str) -> str:
    return strip_markup(text)


def _from_item(item: dict, source: str = "Crossref") -> Paper:
    titles = sequence(item.get("title"))
    authors = []
    for author in sequence(item.get("author")):
        author = mapping(author)
        name = " ".join(filter(None, (string(author.get("given")), string(author.get("family")))))
        name = name or string(author.get("name"))
        if name:
            authors.append(name)
    identifier = doi(item.get("DOI"))
    return Paper(
        title=strip_markup(titles[0]) if titles else "",
        authors=authors,
        year=next((year for field in ("issued", "published-print", "published-online")
                   if (year := _clean_year(item.get(field))) is not None), None),
        source=source,
        url=public_link(item.get("URL")) or (f"https://doi.org/{identifier}" if identifier else ""),
        doi=identifier,
        citations=number(item.get("is-referenced-by-count"), 0),
        abstract=_clean_abstract(item.get("abstract")),
    )


class CrossrefProvider:
    name = "crossref"

    def search(self, query: str, limit: int = 5) -> list[Paper]:
        if not query.strip() or limit <= 0:
            return []
        resp = requests.get(
            _API,
            params={
                "query": query,
                "rows": limit,
                "select": "title,author,issued,DOI,abstract,URL,is-referenced-by-count",
            },
            timeout=TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
        resp.raise_for_status()
        items = sequence(mapping(mapping(resp.json()).get("message")).get("items"))
        return [paper for item in items if (paper := _from_item(mapping(item))).title][:limit]

    def can_resolve(self, ref: PaperRef) -> bool:
        return ref.kind == "doi"

    def resolve(self, ref: PaperRef) -> Paper | None:
        identifier = doi(ref.value)
        if not identifier:
            return None
        resp = requests.get(
            f"{_API}/{quote(identifier, safe='/')}",
            timeout=TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        paper = _from_item(mapping(mapping(resp.json()).get("message")))
        return paper if paper.title and paper.doi.lower() == identifier.lower() else None


register(CrossrefProvider())
