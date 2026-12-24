"""Provider configuration, API contract and evidence safeguards (no network)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from scholardex import config
from scholardex.errors import ConfigError, SummaryError
from scholardex.models import Paper
from scholardex.summarizer import Generation, RESTBackend, Summarizer, chunk_text


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "config.toml"
        patches = (
            patch.object(config, "CONFIG_PATH", self.path),
            patch.dict(os.environ, {}, clear=True),
        )
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_legacy_model_and_key_migration(self):
        self.path.write_text('[gemini]\napi_key="dummy-old"\nmodel="gemini-2.5-flash"\n')
        settings = config.ai_settings(require_key=True)
        self.assertEqual(settings["provider"], "gemini")
        self.assertEqual(settings["model"], config.DEFAULT_MODEL)
        self.assertEqual(settings["api_key"], "dummy-old")
        config.update_ai_config(model="custom-gemini-model")
        self.assertNotIn("[gemini]", self.path.read_text())
        if os.name != "nt":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_explicit_old_model_is_respected(self):
        config.update_ai_config(model="gemini-2.5-flash")
        self.assertEqual(config.model(), "gemini-2.5-flash")

    def test_switch_clears_key_and_model_and_alias_normalized(self):
        config.update_ai_config(api_key="dummy-gemini")
        result = config.update_ai_config(provider="openai-compatible", model="custom")
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["model"], "custom")
        self.assertEqual(result["api_key"], "")

    def test_switch_endpoint_clears_stored_and_native_environment_key(self):
        config.update_ai_config(provider="openai", api_key="dummy-openai", model="custom")
        os.environ["OPENAI_API_KEY"] = "other-dummy"
        config.update_ai_config(base_url="https://custom.example/v1")
        self.assertEqual(config.ai_settings()["api_key"], "")
        with self.assertRaises(ConfigError):
            config.ai_settings(require_key=True)
        os.environ["SCHOLARDEX_AI_API_KEY"] = "dummy-custom"
        self.assertEqual(config.ai_settings(require_key=True)["api_key"], "dummy-custom")

    def test_env_provider_switch_resets_stored_credentials(self):
        config.update_ai_config(api_key="dummy-gemini")
        os.environ.update(
            SCHOLARDEX_AI_PROVIDER="anthropic",
            SCHOLARDEX_AI_MODEL="custom-model",
            ANTHROPIC_API_KEY="dummy-anthropic",
        )
        effective = config.ai_settings(require_key=True)
        self.assertEqual(effective["provider"], "anthropic")
        self.assertEqual(effective["api_key"], "dummy-anthropic")
        self.assertEqual(effective["model"], "custom-model")
        self.assertEqual(config.load_config()["ai"]["api_key"], "dummy-gemini")

    def test_local_compatible_endpoint_no_key(self):
        config.update_ai_config(provider="openai", base_url="http://localhost:11434/v1", model="local")
        self.assertEqual(config.ai_settings(require_key=True)["api_key"], "")

    def test_unsafe_endpoint_rejected(self):
        for url in (
            "http://remote.example/v1", "https://username:password@example.com/v1",
            "https://example.com/v1?secret=dummy", "file:///tmp/not-http", "not-a-url",
        ):
            with self.subTest(url=url), self.assertRaises(ConfigError):
                config.update_ai_config(base_url=url)


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.mock_post = patch("scholardex.summarizer.requests.post")
        self.post = self.mock_post.start()
        self.addCleanup(self.mock_post.stop)

    def backend(self, provider, model="selected-model"):
        return RESTBackend(dict(provider=provider, base_url="https://example.com/v1", model=model, api_key="dummy-key"))

    def respond(self, payload, status=200):
        self.post.return_value = Mock(status_code=status, **{"json.return_value": payload})

    def test_openai_compatible_custom_model_and_actual_model(self):
        self.respond({"model": "actual", "choices": [{"message": {"content": "evidence"}, "finish_reason": "stop"}]})
        result = self.backend("openai", "owner/model").generate("prompt")
        self.assertEqual(result, Generation("evidence", "actual"))
        self.assertEqual(self.post.call_args.args[0], "https://example.com/v1/chat/completions")
        kwargs = self.post.call_args.kwargs
        self.assertEqual(kwargs["json"]["model"], "owner/model")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer dummy-key")
        self.assertFalse(kwargs["allow_redirects"])

    def test_gemini_native_ignores_thought_and_reports_model_version(self):
        self.respond({"modelVersion": "actual-gemini", "candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": "internal thought", "thought": True}, {"text": "summary"}
        ]}}]})
        self.assertEqual(self.backend("gemini").generate("prompt"), Generation("summary", "actual-gemini"))
        self.assertEqual(self.post.call_args.args[0], "https://example.com/v1/models/selected-model:generateContent")
        self.assertEqual(self.post.call_args.kwargs["headers"]["x-goog-api-key"], "dummy-key")

    def test_anthropic_native_text_and_model(self):
        self.respond({"model": "actual-claude", "stop_reason": "end_turn", "content": [{"type": "text", "text": "summary"}]})
        self.assertEqual(self.backend("anthropic").generate("prompt"), Generation("summary", "actual-claude"))
        self.assertEqual(self.post.call_args.args[0], "https://example.com/v1/messages")
        self.assertEqual(self.post.call_args.kwargs["headers"]["x-api-key"], "dummy-key")

    def test_failed_http_does_not_leak_secrets(self):
        self.respond({"error": "dummy-key"}, 401)
        with self.assertRaisesRegex(SummaryError, "HTTP 401") as ctx:
            self.backend("openai").generate("prompt")
        self.assertNotIn("dummy-key", str(ctx.exception))
        self.post.side_effect = requests.RequestException("dummy-key")
        with self.assertRaises(SummaryError) as ctx:
            self.backend("openai").generate("prompt")
        self.assertNotIn("dummy-key", str(ctx.exception))

    def test_missing_empty_malformed_or_truncated_response(self):
        for payload in ({}, {"choices": []}, {"choices": [{"message": {"content": None}}]}, {
            "choices": [{"message": {"content": "partial"}, "finish_reason": "length"}]
        }):
            with self.subTest(payload=payload):
                self.respond(payload)
                with self.assertRaises(SummaryError):
                    self.backend("openai").generate("prompt")


class SummarizerTests(unittest.TestCase):
    def test_missing_content_never_reads_config_or_calls_model(self):
        with patch.object(config, "ai_settings") as settings:
            with self.assertRaisesRegex(SummaryError, "No abstract or full text"):
                Summarizer().summarize(Paper(title="Metadata only", abstract="  ", full_text="\n"))
            settings.assert_not_called()

    def test_abstract_summary_labeled_and_scope_sent(self):
        backend = Mock(model_name="requested")
        backend.generate.return_value = Generation("Methods: Not reported in the supplied text.", "actual")
        result = Summarizer(backend).summarize(Paper(title="Title", abstract="Abstract evidence"))
        self.assertTrue(result.summary.startswith("**Evidence: abstract only"))
        self.assertEqual(result.model, "actual")
        prompt = backend.generate.call_args.args[0]
        self.assertIn("Evidence scope: abstract only", prompt)
        self.assertIn("do not", prompt.lower())

    def test_equal_full_text_and_abstract_is_also_labeled(self):
        backend = Mock(model_name="test")
        backend.generate.return_value = Generation("summary", "test")
        result = Summarizer(backend).summarize(Paper(title="Title", abstract="same", full_text="same"))
        self.assertIn("abstract only", result.summary)

    def test_full_text_chunk_merge(self):
        backend = Mock(model_name="requested")
        backend.generate.side_effect = [Generation("part one", "actual"), Generation("part two", "actual"), Generation("merged", "merged-model")]
        result = Summarizer(backend).summarize(Paper(title="Title", full_text="A" * 8100))
        self.assertEqual(result.summary, "merged")
        self.assertEqual(result.model, "merged-model")
        self.assertEqual(backend.generate.call_count, 3)
        self.assertIn("part one", backend.generate.call_args.args[0])

    def test_chunk_limits(self):
        chunks = chunk_text("abcd\n\nefghi\n\nj", 4)
        self.assertEqual(chunks, ["abcd", "efgh", "i\n\nj"])
        self.assertTrue(all(0 < len(chunk) <= 4 for chunk in chunks))


if __name__ == "__main__":
    unittest.main()
