"""Tests for library storage functions (sorting, slug collisions, deletion)."""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scholardex.models import Paper, SummaryResult
from scholardex import storage, exporters


class TestStorageLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = TemporaryDirectory()
        self.lib_dir = Path(self.tmp_dir.name) / "library"
        self.index_path = self.lib_dir / "index.json"
        
        # Patch LIBRARY_DIR and _INDEX_PATH
        self.patcher1 = patch("scholardex.storage.LIBRARY_DIR", self.lib_dir)
        self.patcher2 = patch("scholardex.storage._INDEX_PATH", self.index_path)
        self.patcher1.start()
        self.patcher2.start()

    def tearDown(self):
        self.patcher1.stop()
        self.patcher2.stop()
        self.tmp_dir.cleanup()

    def test_slug_collision_handling(self):
        p1 = Paper(title="Same Title", year=2023)
        p2 = Paper(title="Same Title", year=2023)
        res = SummaryResult(title="Test paper", summary="Summary text", model="test-model")

        path1 = storage.save_paper(p1, res)
        path2 = storage.save_paper(p2, res)

        self.assertEqual(path1.stem, "2023-same-title")
        self.assertEqual(path2.stem, "2023-same-title-1")
        
        index = storage._load_index()
        self.assertIn("2023-same-title", index)
        self.assertIn("2023-same-title-1", index)

    def test_list_papers_sorting_by_added_desc(self):
        p1 = Paper(title="Paper A", year=2020)
        p2 = Paper(title="Paper B", year=2021)
        res = SummaryResult(title="Test paper", summary="Summary", model="test-model")

        # Mock datetime to control added timestamps
        with patch("scholardex.storage.datetime") as mock_dt:
            mock_dt.now().strftime.return_value = "2026-01-01 10:00"
            storage.save_paper(p1, res)

            mock_dt.now().strftime.return_value = "2026-01-02 12:00"
            storage.save_paper(p2, res)

        papers = storage.list_papers()
        self.assertEqual(len(papers), 2)
        # Newest added ("2026-01-02 12:00") should be first
        self.assertEqual(papers[0]["title"], "Paper B")
        self.assertEqual(papers[1]["title"], "Paper A")

    def test_delete_paper(self):
        p1 = Paper(title="To Be Deleted", year=2022)
        res = SummaryResult(title="Test paper", summary="Summary", model="test-model")
        path1 = storage.save_paper(p1, res)

        self.assertTrue(path1.exists())
        index = storage._load_index()
        slug = "2022-to-be-deleted"
        self.assertIn(slug, index)

        # Delete non-existent
        self.assertFalse(storage.delete_paper("non-existent"))

        # Delete existent
        self.assertTrue(storage.delete_paper(slug))
        self.assertFalse(path1.exists())
        self.assertNotIn(slug, storage._load_index())

    def test_export_never_overwrites_paper(self):
        p = Paper(title="library", authors=["Jane Doe"])
        result = SummaryResult(p.title, "Original summary", "test")
        path = storage.save_paper(p, result)
        original = path.read_bytes()
        exported = exporters.export("md")
        first = exported.read_bytes()
        self.assertNotEqual(exported, path)
        self.assertEqual(exported.parent, self.lib_dir / "exports")
        self.assertIn(b"Original summary", first)
        self.assertEqual(exporters.export("md").read_bytes(), first)
        self.assertEqual(path.read_bytes(), original)

    def test_unindexed_file_is_not_overwritten(self):
        self.lib_dir.mkdir()
        old = self.lib_dir / "library.md"
        old.write_text("prior contents", encoding="utf-8")
        saved = storage.save_paper(Paper("library"), SummaryResult("library", "new", "test"))
        self.assertEqual(saved.name, "library-1.md")
        self.assertEqual(old.read_text(encoding="utf-8"), "prior contents")

    def test_bibtex_authors_and_unique_keys(self):
        first = Paper("A very long research paper title alpha", authors=["Jane Doe", "José García"], year=2026)
        second = Paper("A very long research paper title beta", authors=["Laura Lee"], year=2026)
        for paper in (first, second, first):
            storage.save_paper(paper, SummaryResult(paper.title, "Summary", "test"))
        import re
        bib = exporters.export("bib").read_text(encoding="utf-8")
        keys = re.findall(r"@article\{([^,]+),", bib)
        self.assertEqual(len(keys), 3)
        self.assertEqual(len(set(keys)), 3)
        self.assertIn("author={Jane Doe and José García}", bib)

    def test_legacy_authors_are_recovered(self):
        p = Paper("Legacy", authors=["Alice Example", "Bob Sample"])
        path = storage.save_paper(p, SummaryResult(p.title, "Summary", "test"))
        index = storage._load_index()
        del index[path.stem]["authors"]
        storage._save_index(index)
        self.assertIn("Alice Example and Bob Sample", exporters.export("bib").read_text(encoding="utf-8"))

    def test_concurrent_writes_preserve_both_papers(self):
        from concurrent.futures import ThreadPoolExecutor
        p = Paper("Equal titles", year=2024)
        with ThreadPoolExecutor(max_workers=5) as executor:
            result = SummaryResult(p.title, "Summary", "test")
            paths = list(executor.map(lambda _: storage.save_paper(p, result), range(5)))
        self.assertEqual(len(set(paths)), 5)
        self.assertEqual(len(storage._load_index()), 5)

    def test_index_failure_does_not_destroy_paper(self):
        from scholardex.errors import StorageError
        with patch.object(storage, "_save_index", side_effect=StorageError("fixture")):
            with self.assertRaises(StorageError):
                storage.save_paper(Paper("Test"), SummaryResult("Test", "Original", "test"))
        original = self.lib_dir / "test.md"
        self.assertIn("Original", original.read_text(encoding="utf-8"))
        next_path = storage.save_paper(Paper("Test"), SummaryResult("Test", "New", "test"))
        self.assertNotEqual(next_path, original)


if __name__ == "__main__":
    unittest.main()
