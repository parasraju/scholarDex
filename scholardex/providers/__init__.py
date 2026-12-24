"""Concurrent provider registry with predictable identity merging and ranking."""

from __future__ import annotations

import logging
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Protocol
from urllib.parse import unquote

from ..models import Paper, PaperRef
from ..errors import ResolutionError

logger = logging.getLogger(__name__)


class SearchProvider(Protocol):
    name: str
    def search(self, query: str, limit: int) -> list[Paper]: ...
    def can_resolve(self, ref: PaperRef) -> bool: ...
    def resolve(self, ref: PaperRef) -> Paper | None: ...


_REGISTRY: dict[str, SearchProvider] = {}


def register(provider: SearchProvider) -> SearchProvider:
    _REGISTRY[provider.name] = provider
    return provider


def providers() -> list[SearchProvider]:
    return list(_REGISTRY.values())


def search_all(query: str, limit: int = 5, *, sources: list[str] | None = None) -> list[Paper]:
    if limit < 1:
        return []
    if sources:
        selected = {name.lower().replace("-", "_") for name in sources}
        unknown = selected - set(_REGISTRY)
        if unknown:
            raise ResolutionError("Unknown research source. Available: " + ", ".join(_REGISTRY))
        prov_list = [provider for provider in providers() if provider.name in selected]
    else:
        prov_list = providers()
    if not prov_list:
        return []

    def _search_one(provider: SearchProvider) -> list[Paper]:
        try:
            return provider.search(query, limit) or []
        except Exception as exc:
            # No request URLs/headers in logs (they may contain provider credentials).
            logger.warning("Research source %s unavailable (%s).", provider.name, type(exc).__name__)
            return []

    # executor.map collects concurrently but preserves registry order, so the
    # ranking is independent of network response time.
    with ThreadPoolExecutor(max_workers=len(prov_list)) as executor:
        papers = [p for result in executor.map(_search_one, prov_list) for p in result]
    return _rank(_dedupe(papers))


def _rank(papers: list[Paper]) -> list[Paper]:
    return sorted(papers, key=lambda p: (-(p.citations or 0), -(p.year or 0), _title_key(p.title), p.doi or p.url or ""))


def resolve(ref: PaperRef) -> Paper | None:
    """Resolve using capable providers; enrich matching records where useful."""
    found: Paper | None = None
    for provider in providers():
        try:
            if not provider.can_resolve(ref):
                continue
            paper = provider.resolve(ref)
            if not paper or not paper.title:
                continue
        except Exception as exc:
            logger.warning("Research source %s could not resolve paper (%s).", provider.name, type(exc).__name__)
            continue
        if found is None:
            found = paper
        elif _same_paper(found, paper):
            found = _merge(found, paper)
        # Already got a credible result with both content and a free-access link.
        if found and found.abstract and (found.pdf_url or found.pmcid or found.full_text):
            break
    return found


def _title_key(title: str | None) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", title or "").casefold() if ch.isalnum())


def _doi_key(value: str) -> str:
    value = unquote(value or "").strip().casefold()
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value)


def _arxiv_key(value: str) -> str:
    return re.sub(r"v\d+$", "", (value or "").strip().lower())


def _same_paper(a: Paper, b: Paper) -> bool:
    a_ids = (_doi_key(a.doi), _arxiv_key(a.arxiv_id), (a.pmcid or "").upper())
    b_ids = (_doi_key(b.doi), _arxiv_key(b.arxiv_id), (b.pmcid or "").upper())
    if any(x and x == y for x, y in zip(a_ids, b_ids)):
        return True
    if any(x and y and x != y for x, y in zip(a_ids, b_ids)):
        return False
    # Same normalized title is only a fallback; distinguish known different
    # papers rather than collapsing every generic title such as "Editorial".
    if not _title_key(a.title) or _title_key(a.title) != _title_key(b.title):
        return False
    if a.year and b.year and abs(a.year - b.year) > 1:
        return False
    if a.authors and b.authors:
        # Last-name comparison tolerates a provider abbreviating given names.
        def names(authors):
            if isinstance(authors, str):
                authors = [authors]
            return {x.split()[-1].casefold() for x in authors if x and x.strip()}
        if not names(a.authors) & names(b.authors):
            return False
    return True


def _merge(a: Paper, b: Paper) -> Paper:
    # Prefer the better-cited record for display, then fill missing fields.
    # Keep the longest available abstract/full text and any open-access links.
    primary, other = (b, a) if (b.citations or 0) > (a.citations or 0) else (a, b)
    if len(other.authors or []) > len(primary.authors or []):
        authors = other.authors
    else:
        authors = primary.authors or other.authors
    return replace(primary,
                   authors=authors,
                   year=primary.year or other.year,
                   url=primary.url or other.url,
                   doi=primary.doi or other.doi,
                   arxiv_id=primary.arxiv_id or other.arxiv_id,
                   citations=max(a.citations or 0, b.citations or 0),
                   abstract=max((a.abstract or "", b.abstract or ""), key=len),
                   full_text=max((a.full_text or "", b.full_text or ""), key=len),
                   oa_url=primary.oa_url or other.oa_url,
                   pdf_url=primary.pdf_url or other.pdf_url,
                   pmcid=primary.pmcid or other.pmcid)


def _dedupe(papers: list[Paper]) -> list[Paper]:
    result: list[Paper] = []
    for paper in papers:
        if not _title_key(paper.title):
            continue
        # A record may bridge two aliases that arrived separately.
        indices = [i for i, old in enumerate(result) if _same_paper(old, paper)]
        if not indices:
            result.append(paper)
            continue
        for i in reversed(indices):
            paper = _merge(result.pop(i), paper)
        result.insert(indices[0], paper)
    return result


# Providers register on import.
from . import arxiv, huggingface, europe_pmc, openalex, semantic, crossref  # noqa: E402
