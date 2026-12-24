"""Regression tests for lawful open-access discovery and bounded full-text retrieval."""

from __future__ import annotations

import socket
import unittest
from unittest.mock import MagicMock, patch

from scholardex.errors import ResolutionError
from scholardex.loader import Loader, _download, _extract_article_xml, _public_https_url, _pymupdf, parse_ref
from scholardex.models import Paper, PaperRef
from scholardex.providers.arxiv import ArxivProvider
from scholardex.providers.crossref import CrossrefProvider
from scholardex.providers.europe_pmc import EuropePMCProvider
from scholardex.providers.openalex import OpenAlexProvider
from scholardex.providers.semantic import SemanticProvider


def _response(payload=None, *, content=b"", status=200):
    resp = MagicMock()
    resp.json.return_value = payload
    resp.content = content
    resp.status_code = status
    resp.headers = {}
    resp.__enter__.return_value = resp
    return resp


_ARXIV_FEED = b"""<feed xmlns="http://www.w3.org/2005/Atom"
    xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry><id>http://arxiv.org/abs/hep-th/9901001v2</id>
    <title>  Example title </title><published>1999-01-01T00:00:00Z</published>
    <summary> An abstract, not the full paper. </summary><author><name>Jane Doe</name></author>
    <arxiv:doi>10.1234/example</arxiv:doi></entry>
  <entry><id>http://arxiv.org/api/errors#bad</id><title>Error</title></entry>
</feed>"""

_PMC_ITEM = {
    "id": "1111", "source": "MED", "pmcid": "PMC2222", "isOpenAccess": "Y",
    "doi": "10.1234/example", "title": "A medicinal study",
    "pubYear": "2025", "citedByCount": 5, "abstractText": "<p>Abstract text</p>",
    "authorList": {"author": [{"fullName": "Jane Doe"}, {"firstName": "Alex", "lastName": "Kim"}, None]},
    "fullTextUrlList": {"fullTextUrl": [{"availabilityCode": "F", "documentStyle": "pdf",
                                        "url": "https://example.org/free.pdf"}]},
}

_OPENALEX_ITEM = {
    "id": "https://openalex.org/W12345", "title": "Broad research",
    "doi": "https://doi.org/10.1234/example", "publication_year": 2022,
    "authorships": [{"author": {"display_name": "Jane Doe"}}, None],
    "cited_by_count": 13, "abstract_inverted_index": {"world": [1], "hello": [0]},
    "open_access": {"is_oa": True, "oa_url": "https://example.org/open"},
    "best_oa_location": {"is_oa": True, "pdf_url": "https://example.org/open.pdf"},
}

_SEMANTIC_ITEM = {
    "title": "Open research", "authors": [{"name": "Jane Doe"}, None, {}], "year": None,
    "externalIds": {"DOI": "10.1234/example"}, "abstract": None, "citationCount": 7,
    "url": "https://www.semanticscholar.org/paper/example",
    "openAccessPdf": {"url": "https://example.org/free.pdf"},
}


class TestReferenceParsing(unittest.TestCase):
    def test_arxiv_exact_versions_and_legacy(self):
        for value, expected in (
            ("https://arxiv.org/pdf/hep-th/9901001v2.pdf?download=1#page=2", "hep-th/9901001v2"),
            ("arXiv:math.GT/0309136", "math.GT/0309136"),
            ("https://arxiv.org/abs/2401.12345v1", "2401.12345v1"),
            ("10.48550/arXiv.2401.12345", "2401.12345"),
            ("https://doi.org/10.48550/arXiv.hep-th/9901001", "hep-th/9901001"),
        ):
            with self.subTest(value=value):
                self.assertEqual(parse_ref(value), PaperRef("arxiv", expected))

    def test_unsupported_arxiv_url_not_misidentified(self):
        self.assertEqual(
            parse_ref("https://example.org/?url=arxiv.org/abs/2401.12345").kind, "url"
        )
        with self.assertRaises(ResolutionError):
            parse_ref("https://arxiv.org/invalid")

    def test_doi_pmc_pubmed_openalex(self):
        for value, expected in (
            ("https://doi.org/10.1234/a%2Fb?foo=1", PaperRef("doi", "10.1234/a/b")),
            ("https://pmc.ncbi.nlm.nih.gov/articles/PMC1234/", PaperRef("pmcid", "PMC1234")),
            ("https://pubmed.ncbi.nlm.nih.gov/9876/", PaperRef("pmid", "9876")),
            ("https://openalex.org/W12345", PaperRef("openalex", "W12345")),
        ):
            self.assertEqual(parse_ref(value), expected)
        with self.assertRaises(ResolutionError):
            parse_ref("missing-local-file.pdf")


class TestOpenSources(unittest.TestCase):
    @patch("scholardex.providers.arxiv.requests.get")
    def test_arxiv_search_and_resolve_never_marks_abstract_as_full_text(self, get):
        get.return_value = _response(content=_ARXIV_FEED)
        paper = ArxivProvider().search("graph neural networks", 3)[0]
        self.assertEqual(get.call_args.kwargs["params"]["search_query"],
                         'all:"graph" AND all:"neural" AND all:"networks"')
        self.assertEqual(paper.arxiv_id, "hep-th/9901001v2")
        self.assertEqual(paper.pdf_url, "https://arxiv.org/pdf/hep-th/9901001v2")
        self.assertEqual(paper.full_text, "")
        resolved = ArxivProvider().resolve(PaperRef("arxiv", "hep-th/9901001"))
        self.assertEqual(resolved.arxiv_id, "hep-th/9901001v2")
        self.assertEqual(resolved.full_text, "")
        self.assertIsNone(ArxivProvider().resolve(PaperRef("arxiv", "hep-th/9901001v1")))
        self.assertEqual(get.call_args.kwargs["params"]["id_list"], "hep-th/9901001v1")

    @patch("scholardex.providers.crossref.requests.get")
    def test_crossref_preserves_citation_count_authors_and_null_fields(self, get):
        item = {
            "title": ["A good paper"], "DOI": "10.1234/example", "is-referenced-by-count": 83,
            "author": [{"family": "Doe", "given": "Jane"}, {"name": "Research group"}, None],
            "issued": {"date-parts": [[2020]]}, "abstract": None,
        }
        get.return_value = _response({"message": {"items": [None, {}, item]}})
        papers = CrossrefProvider().search("research")
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0].citations, 83)
        self.assertEqual(papers[0].authors, ["Jane Doe", "Research group"])
        self.assertFalse(papers[0].oa_url)
        self.assertIn("is-referenced-by-count", get.call_args.kwargs["params"]["select"])

    @patch("scholardex.providers.europe_pmc.requests.get")
    def test_europe_pmc_only_asserts_open_access_from_explicit_flag(self, get):
        get.return_value = _response({"resultList": {"result": [
            None, {**_PMC_ITEM, "isOpenAccess": "N"}, _PMC_ITEM
        ]}})
        result = EuropePMCProvider().search("medicine")
        self.assertEqual(len(result), 1)
        paper = result[0]
        self.assertEqual(paper.pmcid, "PMC2222")
        self.assertEqual(paper.authors, ["Jane Doe", "Alex Kim"])
        self.assertEqual(paper.pdf_url, "https://example.org/free.pdf")
        self.assertEqual(paper.full_text, "")
        self.assertIn("OPEN_ACCESS:Y", get.call_args.kwargs["params"]["query"])

    @patch("scholardex.providers.europe_pmc.requests.get")
    def test_europe_pmc_resolves_exact_doi(self, get):
        get.return_value = _response({"resultList": {"result": [
            {**_PMC_ITEM, "doi": "10.1234/wrong"}, _PMC_ITEM
        ]}})
        self.assertEqual(EuropePMCProvider().resolve(PaperRef("doi", "10.1234/example")).doi,
                         "10.1234/example")

    @patch("scholardex.providers.openalex.requests.get")
    def test_openalex_reconstructs_abstract_and_checks_oa(self, get):
        get.return_value = _response({"results": [
            {**_OPENALEX_ITEM, "open_access": {"is_oa": False}}, _OPENALEX_ITEM, None
        ]})
        with patch.dict("os.environ", {"OPENALEX_API_KEY": ""}):
            paper, = OpenAlexProvider().search("history")
            self.assertNotIn("Authorization", get.call_args.kwargs["headers"])
        self.assertEqual(paper.abstract, "hello world")
        self.assertEqual(paper.doi, "10.1234/example")
        self.assertEqual(paper.pdf_url, "https://example.org/open.pdf")
        self.assertEqual(paper.authors, ["Jane Doe"])
        self.assertEqual(get.call_args.kwargs["params"]["filter"], "is_oa:true")

    @patch("scholardex.providers.semantic.requests.get")
    def test_semantic_search_only_explicit_public_pdf(self, get):
        get.return_value = _response({"data": [
            {**_SEMANTIC_ITEM, "openAccessPdf": None}, None, _SEMANTIC_ITEM
        ]})
        paper, = SemanticProvider().search("example")
        self.assertEqual(paper.abstract, "")
        self.assertEqual(paper.authors, ["Jane Doe"])
        self.assertEqual(paper.pdf_url, "https://example.org/free.pdf")
        self.assertIn("openAccessPdf", get.call_args.kwargs["params"])

    @patch("scholardex.providers.semantic.requests.get")
    def test_semantic_doi_resolver_uses_exact_id_not_title_match(self, get):
        get.return_value = _response(_SEMANTIC_ITEM)
        self.assertIsNone(SemanticProvider().resolve(PaperRef("doi", "10.1234/other")))
        self.assertEqual(SemanticProvider().resolve(PaperRef("doi", "10.1234/example")).doi,
                         "10.1234/example")
        self.assertIn("DOI:10.1234%2Fexample", get.call_args.args[0])


class TestFullText(unittest.TestCase):
    @patch("scholardex.loader._download")
    def test_open_pmc_body_not_abstract(self, download):
        download.return_value = b"""<article><front><abstract><p>Abstract only</p></abstract></front>
        <body><sec><title>Methods</title><p>Real body text.</p></sec></body></article>"""
        paper = Paper("Study", pmcid="PMC2222", abstract="Abstract only")
        self.assertEqual(Loader().enrich_full_text(paper).full_text, "Methods\n\nReal body text.")
        self.assertTrue(download.call_args.args[0].endswith("/PMC2222/fullTextXML"))
        self.assertEqual(_extract_article_xml(b"<article><abstract><p>Abstract</p></abstract></article>"), "")

    @patch("scholardex.loader._download")
    def test_actual_pdf_extraction_and_lazy_download(self, download):
        with _pymupdf().open() as doc:
            page = doc.new_page()
            page.insert_text((72, 80), "The research findings are here.")
            download.return_value = doc.tobytes()
        paper = Paper("Study", arxiv_id="2401.12345", abstract="Abstract")
        with patch("scholardex.loader.providers.resolve", return_value=paper):
            self.assertIs(Loader().load(PaperRef("arxiv", "2401.12345")), paper)
            self.assertFalse(download.called)
        Loader().enrich_full_text(paper)
        self.assertIn("The research findings", paper.full_text)
        self.assertEqual(download.call_args.args[0], "https://arxiv.org/pdf/2401.12345")

    @patch("scholardex.loader._download", return_value=b"<html>Login required</html>")
    def test_non_pdf_falls_back_without_pretending_full_text(self, download):
        paper = Paper("Study", pdf_url="https://example.org/file.pdf", abstract="Abstract")
        Loader().enrich_full_text(paper)
        self.assertFalse(paper.full_text)
        self.assertEqual(paper.abstract, "Abstract")

    @patch("scholardex.loader._download")
    def test_no_download_for_existing_full_text(self, download):
        paper = Paper("Study", full_text="Full content")
        Loader().enrich_full_text(paper)
        download.assert_not_called()

    @patch("scholardex.loader._download", return_value=b'<meta name="citation_title" content="A research paper"><meta name="citation_pdf_url" content="https://example.org/paywalled.pdf">')
    @patch("scholardex.loader.providers.resolve", return_value=None)
    def test_publisher_pdf_metadata_does_not_claim_open_access(self, resolve, download):
        paper = Loader().load(PaperRef("url", "https://example.org/article"))
        self.assertEqual(paper.title, "A research paper")
        self.assertFalse(paper.pdf_url)
        self.assertFalse(paper.oa_url)

    @patch("scholardex.loader.socket.getaddrinfo")
    def test_private_addresses_and_credentials_are_rejected(self, dns):
        dns.return_value = [(2, 1, 6, "", ("127.0.0.1", 443))]
        self.assertFalse(_public_https_url("https://example.org/test.pdf"))
        self.assertFalse(_public_https_url("https://example.org:123/test"))
        self.assertFalse(_public_https_url("https://user:pass@example.org/test"))

    @patch("scholardex.loader.requests.utils.get_environ_proxies", return_value={"https": "http://proxy.invalid"})
    @patch("scholardex.loader.socket.getaddrinfo", side_effect=socket.gaierror())
    def test_proxy_dns_fallback_is_restricted_to_fixed_provider_hosts(self, dns, proxy):
        self.assertTrue(_public_https_url("https://arxiv.org/pdf/2401.12345"))
        self.assertTrue(_public_https_url("https://www.ebi.ac.uk/europepmc/webservices/rest/PMC2222/fullTextXML"))
        self.assertFalse(_public_https_url("https://example.org/paper.pdf"))
        proxy.return_value = {}
        self.assertFalse(_public_https_url("https://arxiv.org/pdf/2401.12345"))

    @patch("scholardex.loader.requests.get")
    @patch("scholardex.loader._public_https_url", side_effect=[True, False])
    def test_download_revalidates_redirect_destinations(self, public, get):
        response = _response(status=302)
        response.headers = {"Location": "https://private.invalid/"}
        get.return_value = response
        with self.assertRaises(ResolutionError):
            _download("https://example.org/open.pdf", maximum=1024, accept="application/pdf")
        get.assert_called_once()

    @patch("scholardex.loader.requests.get")
    @patch("scholardex.loader._public_https_url", return_value=True)
    def test_stream_size_is_bounded(self, public, get):
        response = _response()
        response.iter_content.return_value = [b"1234", b"5678"]
        get.return_value = response
        with self.assertRaises(ResolutionError):
            _download("https://example.org/open.pdf", maximum=5, accept="application/pdf")
        self.assertTrue(get.call_args.kwargs["stream"])


if __name__ == "__main__":
    unittest.main()
