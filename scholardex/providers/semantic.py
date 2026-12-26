"""Semantic Scholar Graph API provider; prefers explicitly available public PDFs."""

from __future__ import annotations

import os
import re
from urllib.parse import quote, urlsplit

import requests

from ..models import Paper, PaperRef
from . import register
from ._common import (
    TIMEOUT, USER_AGENT, arxiv_id, doi, mapping, number, public_link,
    sequence, string,
)

_API = "https://api.semanticscholar.org/graph/v1/paper"
_SEARCH_FIELDS = "title,authors,year,externalIds,abstract,citationCount,url,openAccessPdf"


def _headers() -> dict:
    headers = {"User-Agent": USER_AGENT}
    # Optional key belongs only to api.semanticscholar.org, never PDF hosts.
    key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip()
    if key:
        headers["x-api-key"] = key
    return headers


def _from_item(item: dict) -> Paper:
    ids = mapping(item.get("externalIds"))
    pdf_url = public_link(mapping(item.get("openAccessPdf")).get("url"))
    return Paper(
        title=string(item.get("title")),
        authors=[name for a in sequence(item.get("authors"))
                 if (name := string(mapping(a).get("name")))],
        year=number(item.get("year")),
        source="Semantic Scholar",
        url=public_link(item.get("url")),
        doi=doi(ids.get("DOI")),
        arxiv_id=arxiv_id(ids.get("ArXiv")),
        citations=number(item.get("citationCount"), 0),
        abstract=string(item.get("abstract")),
        oa_url=pdf_url,
        pdf_url=pdf_url,
    )


def _paper_id(ref: PaperRef) -> str:
    if ref.kind == "doi":
        identifier = doi(ref.value)
        return f"DOI:{identifier}" if identifier else ""
    if ref.kind == "arxiv":
        identifier = arxiv_id(ref.value)
        return f"ARXIV:{identifier}" if identifier else ""
    if ref.kind == "pmid":
        return f"PMID:{ref.value}" if ref.value.isdigit() else ""
    if ref.kind == "pmcid":
        return f"PMCID:{ref.value[3:]}" if re.fullmatch(r"PMC\d+", ref.value) else ""
    if ref.kind == "url":
        url = public_link(ref.value)
        if not url:
            return ""
        host = urlsplit(url).hostname
        allowed = ("semanticscholar.org", "arxiv.org", "aclweb.org", "acm.org", "biorxiv.org")
        if host and any(host == domain or host.endswith("." + domain) for domain in allowed):
            if host in ("semanticscholar.org", "www.semanticscholar.org"):
                paper_hash = urlsplit(url).path.rstrip("/").split("/")[-1]
                if re.fullmatch(r"[a-f0-9]{40}", paper_hash, re.I):
                    return paper_hash
            return "URL:" + url
    return ""


class SemanticProvider:
    name = "semantic"

    def search_including_metadata(self, query: str, limit: int) -> list[Paper]:
        return self.search(query, limit, open_access_only=False)

    def search(self, query: str, limit: int = 5, *, open_access_only: bool = True) -> list[Paper]:
        if not query.strip() or limit <= 0:
            return []
        params = {"query": query, "limit": limit, "fields": _SEARCH_FIELDS}
        if open_access_only:
            params["openAccessPdf"] = ""
        resp = requests.get(
            f"{_API}/search", params=params,
            timeout=TIMEOUT,
            headers=_headers(),
            allow_redirects=False,
        )
        resp.raise_for_status()
        return [paper for item in sequence(mapping(resp.json()).get("data"))
                if (paper := _from_item(mapping(item))).title
                and (not open_access_only or paper.pdf_url)][:limit]

    def can_resolve(self, ref: PaperRef) -> bool:
        return bool(_paper_id(ref))

    def resolve(self, ref: PaperRef) -> Paper | None:
        identifier = _paper_id(ref)
        if not identifier:
            return None
        resp = requests.get(
            f"{_API}/{quote(identifier, safe=':')}",
            params={"fields": _SEARCH_FIELDS},
            timeout=TIMEOUT,
            headers=_headers(),
            allow_redirects=False,
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        item = mapping(resp.json())
        paper = _from_item(item)
        if ref.kind == "doi" and paper.doi.lower() != ref.value.lower():
            return None
        if ref.kind == "arxiv" and re.sub(r"v\d+$", "", paper.arxiv_id, flags=re.I).lower() != re.sub(
            r"v\d+$", "", ref.value, flags=re.I
        ).lower():
            return None
        return paper if paper.title else None


register(SemanticProvider())
