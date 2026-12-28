# Changelog

## 1.1.1

- Report malformed JSON provider result envelopes as unavailable rather than as empty search results; valid empty result lists remain supported and healthy providers continue independently.

## 1.1.0

- Add native `scholardex citations` for incoming citations and outgoing references, with numbered links and copyable paper IDs in search results, Semantic Scholar coverage and OpenAlex fallback on rate limits.
- Cache successful, nonempty native search results per provider for six hours. Use `--refresh` or `--no-cache` to control caching.
- Fix metadata-inclusive search filters in Europe PMC, OpenAlex and Semantic Scholar across Node and Python.
- Prevent ambiguous paper titles from merging incompatible identifiers and mixing evidence.
- Distinguish provider outages from empty search results, correct CLI help and argument handling, and preserve numbered links.
- Open local PDFs without extracting text, return an error if the browser cannot open, and preserve bracketed library titles.

## 1.0.0

The first public npm release of ScholarDex.

- Fast native Node search across six academic research sources: arXiv, Hugging Face Papers, Europe PMC, OpenAlex, Semantic Scholar, and Crossref.
- Open-access-first results, deterministic deduplication and citation/year ranking, with matching numbered URLs beneath the search table.
- Run with `npx scholardex search quantum computing` or install globally with npm. No Python setup is required for ordinary searches, help, or version.
- Advanced commands use an isolated, cached Python research engine, provisioned only when needed.
- Configurable Gemini, OpenAI-compatible, Anthropic, and custom Python SDK AI backends.
- Bounded public PDF/XML retrieval, explicit abstract-only summaries and no AI requests without available evidence.
- Local research library, safe summary storage, and separate Markdown, JSON, and BibTeX exports with authors and unique citation keys.
- Support modern and legacy arXiv IDs, DOI, publisher URLs, Hugging Face Papers, PubMed/PMC and OpenAlex IDs, and local PDFs.
