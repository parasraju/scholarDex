"""arXiv public Atom API provider (preprints, including legacy identifiers)."""

from __future__ import annotations

import re
import shlex
from xml.etree import ElementTree as ET

import requests

from ..models import Paper, PaperRef
from . import register
from ._common import TIMEOUT, USER_AGENT, arxiv_id, doi, number

_API = "https://export.arxiv.org/api/query"
_ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _entry_to_paper(entry: ET.Element) -> Paper | None:
    identifier = arxiv_id(entry.findtext("a:id", "", _ATOM))
    title = " ".join(entry.findtext("a:title", "", _ATOM).split())
    if not identifier or not title:
        # Invalid identifiers can return a synthetic Atom entry labelled Error.
        return None
    names = [
        name.text.strip()
        for name in entry.findall("a:author/a:name", _ATOM)
        if name.text and name.text.strip()
    ]
    abs_url = f"https://arxiv.org/abs/{identifier}"
    return Paper(
        title=title,
        authors=names,
        year=number(entry.findtext("a:published", "", _ATOM)[:4]),
        source="arXiv",
        url=abs_url,
        oa_url=abs_url,
        pdf_url=f"https://arxiv.org/pdf/{identifier}",
        arxiv_id=identifier,
        doi=doi(entry.findtext("arxiv:doi", "", _ATOM)),
        abstract=" ".join(entry.findtext("a:summary", "", _ATOM).split()),
    )


def _query(params: dict) -> list[Paper]:
    resp = requests.get(_API, params=params, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    return [paper for entry in root.findall("a:entry", _ATOM) if (paper := _entry_to_paper(entry))]


def _search_expression(query: str) -> str:
    # Natural-language queries need a field for each keyword/quoted phrase.
    # Bare unfielded words yield unrelated matches in the Atom search syntax.
    try:
        terms = shlex.split(query)
    except ValueError:
        terms = query.split()
    def field(term: str) -> str:
        escaped = term.replace("\\", "\\\\").replace('"', '\\"')
        return f'all:"{escaped}"'
    return " AND ".join(field(term) for term in terms if term)


class ArxivProvider:
    name = "arxiv"

    def search(self, query: str, limit: int = 5) -> list[Paper]:
        if not query.strip() or limit <= 0:
            return []
        return _query({"search_query": _search_expression(query), "start": 0,
                       "max_results": limit, "sortBy": "relevance"})[:limit]

    def can_resolve(self, ref: PaperRef) -> bool:
        return ref.kind == "arxiv"

    def resolve(self, ref: PaperRef) -> Paper | None:
        identifier = arxiv_id(ref.value)
        if not identifier:
            return None
        papers = _query({"id_list": identifier, "max_results": 1})
        for paper in papers:
            # A version-less identifier may legitimately return the latest version.
            if paper.arxiv_id.lower() == identifier.lower():
                return paper
            if not re.search(r"v\d+$", identifier, re.I) and re.sub(
                r"v\d+$", "", paper.arxiv_id, flags=re.I
            ).lower() == identifier.lower():
                return paper
        return None


register(ArxivProvider())
