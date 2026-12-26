"""Installed CLI workflows with fake credentials and mocked sources."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from typer.testing import CliRunner

from scholardex import config
from scholardex.cli import app
from scholardex.models import Paper


class TestCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "config.toml"
        p = patch.object(config, "CONFIG_PATH", path)
        p.start()
        self.addCleanup(p.stop)
        self.runner = CliRunner()

    def invoke(self, args, **kwargs):
        return self.runner.invoke(app, ["--no-banner", *args], **kwargs)

    def test_config_provider_model_custom_url_and_masked_key(self):
        result = self.invoke(["config", "--set-provider", "openai-compatible",
            "--set-model", "custom-model", "--set-base-url", "https://api.example.org/v1",
            "--prompt-key"], input="synthetic-key\n")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertNotIn("synthetic-key", result.output)
        result = self.invoke(["config", "--show"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("custom-model", result.output)
        self.assertIn("openai", result.output)
        self.assertNotIn("synthetic-key", result.output)

    def test_search_open_access_default_and_opt_out(self):
        items = [Paper("Metadata only"), Paper("Free paper", oa_url="https://example.org/free")]
        with patch("scholardex.app.search_all", return_value=items):
            result = self.invoke(["search", "fixture"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertIn("Free paper", result.output)
            self.assertNotIn("Metadata only", result.output)
            result = self.invoke(["search", "fixture", "--include-all"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertIn("Metadata only", result.output)

    def test_local_pdf_summarize_with_custom_model_and_no_save(self):
        from unittest.mock import Mock
        import pymupdf
        from scholardex import storage

        pdf = Path(self.tmp.name) / "fixture.pdf"
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 72), "Research evidence in a fixture paper.")
            doc.save(pdf)
        config.update_ai_config(provider="openai", model="custom-model",
                                base_url="https://api.example.org/v1", api_key="synthetic-key")
        response = Mock(status_code=200)
        response.json.return_value = {
            "choices": [{"finish_reason": "stop", "message": {"content": "Fixture summary"}}],
            "model": "actual-model",
        }
        library = Path(self.tmp.name) / "library"
        with patch("scholardex.summarizer.requests.post", return_value=response) as request, \
                patch.object(storage, "LIBRARY_DIR", library), \
                patch.object(storage, "_INDEX_PATH", library / "index.json"):
            result = self.invoke(["summarize", str(pdf), "--no-save"])
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertIn("Fixture summary", result.output)
            self.assertIn("actual-model", result.output)
            self.assertFalse(library.exists())
            self.assertIn("Research evidence", request.call_args.kwargs["json"]["messages"][0]["content"])

    def test_plain_search_lists_numbered_links_after_table(self):
        items = [
            Paper("First result", oa_url="https://example.org/free"),
            Paper("Second result", pdf_url="https://example.org/paper.pdf"),
            Paper("Third result", doi="10.1000/example"),
            Paper("Fourth result"),
        ]
        with patch("scholardex.app.search_all", return_value=items):
            result = self.invoke(["search", "fixture", "--include-all"])
        self.assertEqual(result.exit_code, 0, result.output)
        table_end = result.output.index("Paper links")
        for number, url in enumerate(("https://example.org/free", "https://example.org/paper.pdf",
                                      "https://doi.org/10.1000/example", "No link available"), 1):
            self.assertIn(f"{number}. {url}", result.output[table_end:])
        self.assertNotIn("https://example.org/free", result.output[:table_end])
        self.assertIn("Paper ID", result.output[:table_end])
        self.assertIn("Paper ID: 10.1000/example", result.output[table_end:])
        self.assertIn("First result", result.output[:table_end])
        self.assertIn("Second result", result.output[:table_end])
