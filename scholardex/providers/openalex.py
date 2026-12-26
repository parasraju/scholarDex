"""OpenAlex multidisciplinary open-access discovery API.

Basic queries can be made without a key, subject to a shared daily budget.
An optional user-supplied OPENALEX_API_KEY raises the free personal allowance.
"""

from __future__ import annotations

import os
import re
from urllib.parse import quote, urlsplit

import requests

from ..models import Paper, PaperRef
from . import register
from ._common import (
    TIMEOUT, USER_AGENT, arxiv_id, doi, mapping, number, public_link, sequence, string,
)

_API = "https://api.openalex.org/works"
_FIELDS = "id,doi,title,display_name,publication_year,authorships,cited_by_count,abstract_inverted_index,open_access,best_oa_location,ids"


def _headers() -> dict:
    headers = {"User-Agent": USER_AGENT}
    key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _abstract(index) -> str:
    # Use a sparse map instead of allocating an attacker-controlled array.
    words: dict[int, str] = {}
    for word, positions in mapping(index).items():
        if not isinstance(word, str):
            continue
        for pos in sequence(positions):
            if isinstance(pos, int) and not isinstance(pos, bool) and 0 <= pos < 100_000:
                words[pos] = word
    return " ".join(words[pos] for pos in sorted(words))


def _from_item(item: dict) -> Paper:
    ids = mapping(item.get("ids"))
    access = mapping(item.get("open_access"))
    location = mapping(item.get("best_oa_location"))
    is_oa = access.get("is_oa") is True
    oa_url = public_link(access.get("oa_url")) if is_oa else ""
    pdf_url = ""
    if is_oa and location.get("is_oa") is True:
        pdf_url = public_link(location.get("pdf_url"))
        oa_url = oa_url or public_link(location.get("landing_page_url"))
    if oa_url and not pdf_url:
        # Some older API records only expose a direct PDF on open_access.oa_url.
        if urlsplit(oa_url).path.lower().endswith(".pdf"):
            pdf_url = oa_url
    identifier = doi(item.get("doi")) or doi(ids.get("doi"))
    preprint = arxiv_id(ids.get("arxiv"))
    if preprint and not oa_url:
        oa_url = f"https://arxiv.org/abs/{preprint}"
        pdf_url = f"https://arxiv.org/pdf/{preprint}"
    return Paper(
        title=string(item.get("title")) or string(item.get("display_name")),
        authors=[name for authorship in sequence(item.get("authorships"))
                 if (name := string(mapping(mapping(authorship).get("author")).get("display_name")))],
        year=number(item.get("publication_year")),
        source="OpenAlex",
        url=f"https://doi.org/{identifier}" if identifier else public_link(item.get("id")),
        doi=identifier,
        arxiv_id=preprint,
        citations=number(item.get("cited_by_count"), 0),
        abstract=_abstract(item.get("abstract_inverted_index")),
        oa_url=oa_url or pdf_url,
        pdf_url=pdf_url,
    )


class OpenAlexProvider:
    name = "openalex"

    def search_including_metadata(self, query: str, limit: int) -> list[Paper]:
        return self.search(query, limit, open_access_only=False)

    def search(self, query: str, limit: int = 5, *, open_access_only: bool = True) -> list[Paper]:
        if not query.strip() or limit <= 0:
            return []
        params = {"search": query, "per_page": limit, "select": _FIELDS}
        if open_access_only:
            params["filter"] = "is_oa:true"
        resp = requests.get(
            _API, params=params,
            headers=_headers(),
            timeout=TIMEOUT,
            allow_redirects=False,
        )
        resp.raise_for_status()
        return [paper for item in sequence(mapping(resp.json()).get("results"))
                if (paper := _from_item(mapping(item))).title
                and (not open_access_only or paper.has_open_access)][:limit]

    def can_resolve(self, ref: PaperRef) -> bool:
        return ref.kind in ("doi", "openalex")

    def resolve(self, ref: PaperRef) -> Paper | None:
        if ref.kind == "doi":
            ident = doi(ref.value)
            if not ident:
                return None
            path = "https://doi.org/" + quote(ident, safe="/")
        elif ref.kind == "openalex" and re.fullmatch(r"W\d+", ref.value, re.I):
            path = ref.value.upper()
        else:
            return None
        resp = requests.get(
            f"{_API}/{path}",
            params={"select": _FIELDS},
            headers=_headers(),
            timeout=TIMEOUT,
            allow_redirects=False,
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        item = mapping(resp.json())
        paper = _from_item(item)
        # OpenAlex can map a preprint DOI to its published version. Retain only
        # exact matches in this resolver to avoid summarizing a related paper.
        if ref.kind == "doi" and paper.doi.lower() != ref.value.lower():
            return None
        if ref.kind == "openalex" and string(item.get("id")).rstrip("/").split("/")[-1].upper() != path:
            return None
        # A DOI lookup should still try subsequent bibliographic providers if
        # OpenAlex couldn't identify any publicly readable version.
        if ref.kind == "doi" and not (paper.oa_url or paper.pdf_url):
            return None
        return paper if paper.title else None


register(OpenAlexProvider())
