# Changelog

## 1.2.0

- Show numbered paper links in search; open or print a selected result directly with `--open N` or `--link N`.

- Replace Google Scholar scraping and its incompatible transitive dependencies with open-access research indexes, adding Hugging Face Papers, Europe PMC, and OpenAlex, and retaining arXiv, Crossref and Semantic Scholar.
- Search returns known free-access results by default; `--include-all` includes metadata-only records.
- Resolve modern and legacy arXiv identifiers; retrieve open-access paper text before summarization when available.
- Support Gemini, OpenAI-compatible APIs (including custom endpoints), Anthropic and injected SDK backends; migrate the retired Gemini default.
- Reject empty evidence and empty or blocked AI responses; identify abstract-only summaries.
- Merge duplicate paper metadata deterministically, preserve citations and free-access links.
- Store authors, generate unique BibTeX keys and recover author headers from existing library records.
- Export separately from original summaries; prevent existing files from being overwritten and write the library index atomically with locking.
- Fix broken test fixtures and add regression coverage.
