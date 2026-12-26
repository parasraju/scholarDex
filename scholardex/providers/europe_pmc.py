"""Europe PMC public API: open-access biomedical articles and preprints."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import requests

from ..models import Paper, PaperRef
from . import register
from ._common import (
    TIMEOUT, USER_AGENT, doi, mapping, number, public_link, sequence,
    string, strip_markup,
)

_API = "https://www.ebi.ac.uk/europepmc/webservices/rest"


def _is_oa(item: dict) -> bool:
    return string(item.get("isOpenAccess")).upper() == "Y"


def _from_item(item: dict) -> Paper:
    ident = string(item.get("id"))
    source = string(item.get("source"))
    pmc = string(item.get("pmcid")).upper()
    if not pmc and source == "PMC":
        pmc = ident.upper()
    is_oa = _is_oa(item)
    pmcid = pmc if is_oa and re.fullmatch(r"PMC\d+", pmc) else ""
    oa_url = f"https://europepmc.org/articles/{pmcid}" if pmcid else ""
    pdf_url = ""
    # Explicit Open Access records only. The full-text XML endpoint is preferred
    # for PMC IDs; other records may have a free-to-read publisher/repository PDF.
    if is_oa:
        for link in sequence(mapping(item.get("fullTextUrlList")).get("fullTextUrl")):
            link = mapping(link)
            if string(link.get("availabilityCode")).upper() not in ("OA", "F"):
                continue
            url = public_link(link.get("url"))
            if not url:
                continue
            if string(link.get("documentStyle")).lower() == "pdf":
                pdf_url = pdf_url or url
            oa_url = oa_url or url
    authors = []
    for author in sequence(mapping(item.get("authorList")).get("author")):
        author = mapping(author)
        name = string(author.get("fullName")) or " ".join(filter(None, (
            string(author.get("firstName")), string(author.get("lastName")),
        )))
        if name:
            authors.append(name)
    if not authors:
        authors = [name.strip() for name in string(item.get("authorString")).split(",") if name.strip()]
    identifier = doi(item.get("doi"))
    # Metadata pages are distinct from confirmed OA links.
    url = (
        f"https://europepmc.org/article/{source}/{ident}"
        if re.fullmatch(r"[A-Z]+", source) and re.fullmatch(r"[A-Za-z0-9.-]+", ident)
        else f"https://doi.org/{identifier}" if identifier else ""
    )
    return Paper(
        title=strip_markup(item.get("title")),
        authors=authors,
        year=number(item.get("pubYear")),
        source="Europe PMC",
        url=url,
        doi=identifier,
        citations=number(item.get("citedByCount"), 0),
        abstract=strip_markup(item.get("abstractText")),
        oa_url=oa_url or pdf_url,
        pdf_url=pdf_url,
        pmcid=pmcid,
    )


def _query(query: str, limit: int) -> list[dict]:
    resp = requests.get(
        _API + "/search",
        params={"query": query, "format": "json", "resultType": "core", "pageSize": limit},
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    return [mapping(item) for item in sequence(mapping(mapping(resp.json()).get("resultList")).get("result"))]


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class EuropePMCProvider:
    name = "europe_pmc"

    def search_including_metadata(self, query: str, limit: int) -> list[Paper]:
        return self.search(query, limit, open_access_only=False)

    def search(self, query: str, limit: int = 5, *, open_access_only: bool = True) -> list[Paper]:
        if not query.strip() or limit <= 0:
            return []
        items = _query(f"({query}) AND OPEN_ACCESS:Y" if open_access_only else query, limit)
        return [paper for item in items if (paper := _from_item(item)).title
                and (not open_access_only or paper.has_open_access)][:limit]

    def can_resolve(self, ref: PaperRef) -> bool:
        return ref.kind in ("doi", "pmid", "pmcid")

    def resolve(self, ref: PaperRef) -> Paper | None:
        if ref.kind == "doi":
            identifier = doi(ref.value)
            if not identifier:
                return None
            query = f"DOI:{_quoted(identifier)} AND OPEN_ACCESS:Y"
            def matches(item):
                return doi(item.get("doi")).lower() == identifier.lower() and _is_oa(item)
        elif ref.kind == "pmid" and ref.value.isdigit():
            query = f"EXT_ID:{ref.value} AND SRC:MED"
            def matches(item):
                return string(item.get("id")) == ref.value and string(item.get("source")) == "MED"
        elif ref.kind == "pmcid" and re.fullmatch(r"PMC\d+", ref.value):
            query = f"PMCID:{ref.value}"
            def matches(item):
                return string(item.get("pmcid")).upper() == ref.value or (
                    string(item.get("id")).upper() == ref.value and item.get("source") == "PMC"
                )
        else:
            return None
        candidates = [_from_item(item) for item in _query(query, 10) if matches(item)]
        candidates = [paper for paper in candidates if paper.title]
        return max(candidates, key=lambda p: (bool(p.pmcid), bool(p.pdf_url), bool(p.oa_url), bool(p.abstract)), default=None)


register(EuropePMCProvider())
