# Changelog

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
