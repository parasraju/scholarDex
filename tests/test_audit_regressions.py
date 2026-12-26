from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from typer.testing import CliRunner

from scholardex.app import ScholarDex
from scholardex.cli import app
from scholardex.models import Paper
from scholardex.providers import _dedupe


class AuditRegressions(unittest.TestCase):
    def test_metadata_opt_in_reaches_provider(self):
        cases = [
            ("openalex", {"results": [{"title": "Paywalled", "open_access": {"is_oa": False}}]}, "filter"),
            ("europe_pmc", {"resultList": {"result": [{"id": "42", "source": "MED", "title": "Paywalled", "isOpenAccess": "N"}]}}, "query"),
            ("semantic", {"data": [{"title": "Paywalled", "openAccessPdf": None}]}, "openAccessPdf"),
        ]
        for source, payload, field in cases:
            with self.subTest(source=source), patch("requests.get") as get:
                get.return_value.json.return_value = payload
                papers = ScholarDex().search("fixture", sources=[source], open_access_only=False)
                self.assertEqual([p.title for p in papers], ["Paywalled"])
                self.assertFalse(papers[0].has_open_access)
                params = get.call_args.kwargs["params"]
                if source == "europe_pmc":
                    self.assertNotIn("OPEN_ACCESS:Y", params[field])
                else:
                    self.assertNotIn(field, params)

    def test_unidentified_record_never_collapses_two_distinct_dois(self):
        papers = (Paper("Editorial", doi="10.1000/a"), Paper("Editorial", doi="10.1000/b"),
                  Paper("Editorial", abstract="Ambiguous evidence"))
        for order in permutations(papers):
            with self.subTest(order=order):
                found = _dedupe(list(order))
                self.assertEqual({p.doi for p in found if p.doi}, {"10.1000/a", "10.1000/b"})
                self.assertTrue(all(not p.abstract for p in found if p.doi))

    def test_browser_declines_open_returns_failure(self):
        with patch.object(ScholarDex, "load", return_value=Paper("Test", url="https://example.org/paper")), \
                patch("webbrowser.open", return_value=False):
            result = CliRunner().invoke(app, ["--no-banner", "open", "10.1000/example"])
        self.assertEqual(result.exit_code, 1)
        self.assertIn("https://example.org/paper", result.output)

    def test_library_title_brackets_are_literal(self):
        with patch.object(ScholarDex, "library", return_value=[{"title": "Algorithm [draft]", "source": "arXiv"}]):
            result = CliRunner().invoke(app, ["--no-banner", "library"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("[draft]", result.output)


    def test_local_pdf_opens_without_extracting_text(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "scanned paper.pdf"
            path.write_bytes(b"%PDF-1.7")  # open is not a parsing operation
            with patch.object(ScholarDex, "load", side_effect=AssertionError("parsed PDF")), \
                    patch("webbrowser.open", return_value=True) as launch:
                result = CliRunner().invoke(app, ["--no-banner", "open", str(path)])
            self.assertEqual(result.exit_code, 0, result.output)
            launch.assert_called_once_with(path.resolve().as_uri())
