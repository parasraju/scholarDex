import unittest
from unittest.mock import Mock, patch

from scholardex.models import PaperRef
from scholardex.providers.huggingface import HuggingFaceProvider


class TestHuggingFace(unittest.TestCase):
    def test_search_uses_original_abstract_and_arxiv_pdf(self):
        data = {"id": "1706.03762", "title": "Fixture", "summary": "Original abstract",
                "ai_summary": "AI generated", "publishedAt": "2017-06-12T17:57:34Z",
                "authors": [{"name": "Example Author"}], "upvotes": 1000}
        response = Mock()
        response.json.return_value = [{"paper": data}]
        with patch("scholardex.providers.huggingface.requests.get", return_value=response) as request:
            paper = HuggingFaceProvider().search("attention", 2)[0]
            self.assertEqual(request.call_args.kwargs["params"], {"q": "attention", "limit": 2})
            self.assertEqual(paper.abstract, "Original abstract")
            self.assertEqual(paper.authors, ["Example Author"])
            self.assertEqual(paper.citations, 0)
            self.assertEqual(paper.pdf_url, "https://arxiv.org/pdf/1706.03762")
            self.assertTrue(paper.has_open_access)
            self.assertEqual(paper.year, 2017)

    def test_huggingface_url_resolves_exact_paper(self):
        data = {"id": "1706.03762", "title": "Fixture"}
        response = Mock(status_code=200)
        response.json.return_value = data
        with patch("scholardex.providers.huggingface.requests.get", return_value=response):
            provider = HuggingFaceProvider()
            ref = PaperRef("url", "https://huggingface.co/papers/1706.03762")
            self.assertTrue(provider.can_resolve(ref))
            self.assertEqual(provider.resolve(ref).title, "Fixture")
            self.assertIsNone(provider.resolve(PaperRef("url", "https://hf.co/papers/1801.12345")))
            self.assertFalse(provider.can_resolve(PaperRef("url", "https://example.org/papers/1706.03762")))
