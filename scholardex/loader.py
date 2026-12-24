"""Normalize references; retrieve full text only when summarization requests it."""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

import requests

from . import providers
from .errors import ResolutionError
from .models import Paper, PaperRef
from .providers._common import USER_AGENT, arxiv_id, doi, public_link, strip_markup

logger = logging.getLogger(__name__)
_MAX_PDF_PAGES = 100
_MAX_PDF_BYTES = 25 * 1024 * 1024
_MAX_XML_BYTES = 8 * 1024 * 1024
_MAX_HTML_BYTES = 2 * 1024 * 1024
_MAX_TEXT_CHARS = 1_000_000
_DOWNLOAD_DEADLINE_SECONDS = 45
# An HTTPS proxy may resolve destinations remotely, even when local DNS is
# unavailable. Only these fixed, official provider hosts may use that fallback.
_PROXY_DNS_HOSTS = frozenset(("arxiv.org", "export.arxiv.org", "www.ebi.ac.uk"))


def parse_ref(identifier: str) -> PaperRef:
    """Classify a user-supplied identifier without lossy path splitting."""
    value = identifier.strip()
    if not value:
        raise ResolutionError("Empty identifier.")

    if not value.lower().startswith(("http://", "https://")):
        path = Path(value).expanduser()
        try:
            if path.is_file():
                return PaperRef(kind="file", value=str(path))
        except OSError:
            # For identifiers too long to be a local path, continue parsing.
            pass

    ref_doi = doi(value)
    identifier = arxiv_id(value)
    if ref_doi and ref_doi.lower().startswith("10.48550/arxiv."):
        identifier = arxiv_id(ref_doi[len("10.48550/arxiv."):])
    if identifier:
        return PaperRef(kind="arxiv", value=identifier)
    if ref_doi:
        return PaperRef(kind="doi", value=ref_doi)

    if re.fullmatch(r"PMC\d+", value, re.I):
        return PaperRef(kind="pmcid", value=value.upper())
    if match := re.fullmatch(r"PMID:?\s*(\d+)", value, re.I):
        return PaperRef(kind="pmid", value=match.group(1))
    if match := re.fullmatch(r"(?:openalex:)?(W\d+)", value, re.I):
        return PaperRef(kind="openalex", value=match.group(1).upper())

    url = public_link(value)
    if url:
        parts = urlsplit(url)
        host, path = parts.hostname, unquote(parts.path.strip("/"))
        if host in ("arxiv.org", "www.arxiv.org", "export.arxiv.org"):
            raise ResolutionError("Invalid arXiv URL or identifier.")
        if host in ("pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov", "europepmc.org", "www.europepmc.org"):
            if match := re.search(r"(?:^|/)(PMC\d+)(?:/|$)", path, re.I):
                return PaperRef(kind="pmcid", value=match.group(1).upper())
            if match := re.fullmatch(r"article/MED/(\d+)", path, re.I):
                return PaperRef(kind="pmid", value=match.group(1))
        if host == "pubmed.ncbi.nlm.nih.gov" and path.isdigit():
            return PaperRef(kind="pmid", value=path)
        if host in ("openalex.org", "www.openalex.org", "api.openalex.org"):
            if match := re.fullmatch(r"(?:works/)?(W\d+)", path, re.I):
                return PaperRef(kind="openalex", value=match.group(1).upper())
        if host in ("doi.org", "dx.doi.org"):
            raise ResolutionError("Invalid DOI URL.")
        # Publisher article links often embed the complete DOI after /doi/abs/.
        # Don't strip arbitrary suffixes off URLs, which may alter the DOI.
        if match := re.search(r"(?:^|/)doi/(?:abs/|full/|pdf/)?(10\.\d{4,9}/\S+)$", path, re.I):
            return PaperRef(kind="doi", value=match.group(1))
        return PaperRef(kind="url", value=url)

    raise ResolutionError("Expected a DOI, arXiv ID, PMC/PubMed ID, OpenAlex ID, paper URL, or existing PDF file.")


class Loader:
    def load(self, ref: PaperRef) -> Paper:
        if ref.kind == "file":
            return self._from_pdf(Path(ref.value))
        paper = providers.resolve(ref)
        if paper is None and ref.kind == "url":
            # Allow explicitly supplied public publisher pages and direct PDFs
            # without guessing a match from their generic HTML title.
            paper = self._from_url(ref.value)
        if paper is None:
            raise ResolutionError(f"Could not find a paper for '{ref.value}'. Try its DOI or a local PDF.")
        return paper

    def _from_url(self, url: str) -> Paper | None:
        if urlsplit(url).path.lower().endswith(".pdf"):
            return Paper(title=Path(unquote(urlsplit(url).path)).stem, source="PDF URL", url=url, pdf_url=url)
        try:
            data = _download(url, maximum=_MAX_HTML_BYTES, accept="text/html")
            meta = _CitationMetadata()
            meta.feed(data.decode("utf-8", errors="replace"))
        except (requests.RequestException, ResolutionError, ValueError):
            return None
        identifier = doi(meta.first("citation_doi"))
        if identifier and (paper := providers.resolve(PaperRef("doi", identifier))) is not None:
            return paper
        # Only bibliographic citation tags establish that this is a paper.
        # A publisher's citation_pdf_url alone is not proof of open access.
        title = meta.first("citation_title")
        if not title:
            return None
        return Paper(
            title=title,
            authors=meta.values.get("citation_author", []),
            source="Publisher metadata",
            url=url,
            doi=identifier,
            abstract=strip_markup(meta.first("citation_abstract")),
        )

    def enrich_full_text(self, paper: Paper) -> Paper:
        """Best-effort OA retrieval. Never label abstracts as full text."""
        if paper.full_text.strip():
            return paper
        # If a search yielded a bibliographic record, look for an OA copy by
        # exact identifier. Skip if an OA download is already known.
        if not (paper.pdf_url or paper.pmcid or paper.arxiv_id) and (identifier := doi(paper.doi)):
            resolved = providers.resolve(PaperRef("doi", identifier))
            if resolved is not None:
                for field in ("pdf_url", "oa_url", "pmcid", "arxiv_id", "abstract", "full_text"):
                    if not getattr(paper, field):
                        setattr(paper, field, getattr(resolved, field))
                if paper.full_text.strip():
                    return paper

        if re.fullmatch(r"PMC\d+", paper.pmcid):
            try:
                data = _download(
                    f"https://www.ebi.ac.uk/europepmc/webservices/rest/{paper.pmcid}/fullTextXML",
                    maximum=_MAX_XML_BYTES, accept="application/xml, text/xml",
                )
                if text := _extract_article_xml(data):
                    paper.full_text = text
                    return paper
            except (requests.RequestException, ResolutionError, ET.ParseError, ValueError) as exc:
                logger.debug("Open-access XML unavailable (%s)", type(exc).__name__)

        urls = []
        if paper.pdf_url:
            urls.append(paper.pdf_url)
        if ident := arxiv_id(paper.arxiv_id):
            url = f"https://arxiv.org/pdf/{ident}"
            if url not in urls:
                urls.append(url)
        for url in urls:
            try:
                data = _download(url, maximum=_MAX_PDF_BYTES, accept="application/pdf")
                if text := _extract_pdf_bytes(data):
                    paper.full_text = text
                    return paper
            except (requests.RequestException, ResolutionError, ValueError) as exc:
                logger.debug("Open-access PDF unavailable (%s)", type(exc).__name__)

        # No full text is not fatal when an abstract exists; the summarizer
        # explicitly labels that mode. With neither, it rejects the request.
        return paper

    def _from_pdf(self, path: Path) -> Paper:
        text = _extract_pdf(path)
        if not text.strip():
            raise ResolutionError(
                f"No extractable text in '{path.name}' (scanned PDFs are not supported)."
            )
        return Paper(title=path.stem, source=f"PDF ({path.name})", url=str(path), full_text=text)


class _CitationMetadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        attributes = dict(attrs)
        name = (attributes.get("name") or "").lower()
        content = (attributes.get("content") or "").strip()
        if name.startswith("citation_") and content:
            self.values.setdefault(name, []).append(content)

    def first(self, name: str) -> str:
        return (self.values.get(name) or [""])[0]


class _Anonymous(requests.auth.AuthBase):
    """Prevent requests from automatically attaching .netrc credentials."""

    def __call__(self, request):
        return request


def _public_https_url(url: str) -> bool:
    """Reject credentials, non-HTTPS scheme, local/private destinations & odd ports."""
    try:
        if not public_link(url):
            return False
        parts = urlsplit(url)
        if parts.scheme.lower() != "https" or parts.port not in (None, 443) or not parts.hostname:
            return False
        try:
            addresses = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
        except socket.gaierror:
            # Do not make this exception for arbitrary publisher/PDF hosts,
            # and never accept a known private DNS answer. HTTPS/TLS validation
            # and the same per-redirect checks still apply to fixed hosts.
            proxies = requests.utils.get_environ_proxies(url)
            return parts.hostname in _PROXY_DNS_HOSTS and bool(proxies.get("https") or proxies.get("all"))
        return bool(addresses) and all(ipaddress.ip_address(addr[4][0]).is_global for addr in addresses)
    except (ValueError, OSError):
        return False


def _download(url: str, maximum: int, accept: str) -> bytes:
    """Bounded public HTTPS fetch, no account credentials or paywall bypass."""
    deadline = time.monotonic() + _DOWNLOAD_DEADLINE_SECONDS
    for _ in range(4):  # Manual redirects: validate every target; never send auth.
        if not _public_https_url(url):
            raise ResolutionError("Full-text downloads require a public HTTPS URL.")
        if time.monotonic() >= deadline:
            raise ResolutionError("Paper download timed out.")
        with requests.get(
            url, headers={"User-Agent": USER_AGENT, "Accept": accept},
            auth=_Anonymous(), stream=True, allow_redirects=False, timeout=(5, 10),
        ) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                if not location:
                    raise ResolutionError("Paper download redirect has no target.")
                url = urljoin(url, location)
                continue
            response.raise_for_status()
            try:
                declared = int(response.headers.get("Content-Length", "0"))
            except ValueError:
                declared = 0
            if declared > maximum:
                raise ResolutionError("Paper download exceeds the file-size limit.")
            data = bytearray()
            for part in response.iter_content(64 * 1024):
                data.extend(part)
                if len(data) > maximum:
                    raise ResolutionError("Paper download exceeds the file-size limit.")
                if time.monotonic() >= deadline:
                    raise ResolutionError("Paper download timed out.")
            return bytes(data)
    raise ResolutionError("Too many paper download redirects.")


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        try:
            import fitz  # Older supported PyMuPDF releases.
            return fitz
        except ImportError as exc:
            raise ResolutionError("PyMuPDF is not installed. Run `pip install PyMuPDF`.") from exc


def _extract_pdf(path: Path) -> str:
    try:
        with _pymupdf().open(str(path)) as doc:
            return _pdf_document_text(doc)
    except ResolutionError:
        raise
    except Exception as exc:
        raise ResolutionError(f"Could not read PDF: {exc}") from exc


def _extract_pdf_bytes(data: bytes) -> str:
    if b"%PDF-" not in data[:1024]:
        raise ResolutionError("The download was not a PDF.")
    try:
        with _pymupdf().open(stream=data, filetype="pdf") as doc:
            return _pdf_document_text(doc)
    except ResolutionError:
        raise
    except Exception as exc:
        raise ResolutionError("Could not extract text from downloaded PDF.") from exc


def _pdf_document_text(doc) -> str:
    if doc.page_count > _MAX_PDF_PAGES:
        raise ResolutionError(
            f"PDF has {doc.page_count} pages; refusing to read more than {_MAX_PDF_PAGES}."
        )
    chunks: list[str] = []
    total = 0
    for page in doc:
        if text := page.get_text("text").strip():
            total += len(text) + 1
            if total > _MAX_TEXT_CHARS:
                raise ResolutionError("PDF contains too much text to summarize.")
            chunks.append(text)
    return "\n".join(chunks)


def _extract_article_xml(data: bytes) -> str:
    # Only the body proves availability of full article content, not metadata
    # abstracts or back-matter. Europe PMC supplies standard JATS XML.
    root = ET.fromstring(data)
    body = root.find(".//{*}body")
    if body is None and root.tag.rsplit("}", 1)[-1] == "body":
        body = root
    if body is None:
        return ""
    chunks: list[str] = []
    for element in body.iter():
        if element.tag.rsplit("}", 1)[-1] in ("title", "p"):
            text = " ".join("".join(element.itertext()).split())
            if text:
                chunks.append(text)
    if not chunks:
        return ""
    text = "\n\n".join(chunks)
    if len(text) > _MAX_TEXT_CHARS:
        raise ResolutionError("Article contains too much text to summarize.")
    return text
