# ScholarDex

**v1.1.1 · Citation tracking and smarter search**

**From a research question to a reading list, without leaving your terminal.**

ScholarDex is a command-line research paper search tool and AI paper summarizer. Search six academic indexes at once, find openly accessible papers, read the originals, summarize with an AI model you choose, and build a local library for your next literature review.

[![npm version](https://img.shields.io/npm/v/scholardex?logo=npm)](https://www.npmjs.com/package/scholardex)
[![npm downloads](https://img.shields.io/npm/dm/scholardex)](https://www.npmjs.com/package/scholardex)
[![Node.js 18.17+](https://img.shields.io/badge/Node.js-18.17%2B-339933?logo=node.js&logoColor=white)](https://nodejs.org/)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/parasraju/scholarDex/blob/main/LICENSE)

## Quick start

Try a paper search with one command:

```sh
npx scholardex search quantum computing
```

Or install the CLI globally:

```sh
npm install -g scholardex
scholardex search graph neural networks
```

**Requirements:** Node.js 18.17+ for paper search. Ordinary searches and CLI help run directly in Node, with concurrent provider requests and **no Python setup, API key, or paid AI calls**. For advanced commands (AI summaries, paper resolution, library and exports), install Python 3.10+. Their first use creates an isolated Python environment automatically; subsequent runs reuse the cache. No global Python changes. If Python is not on PATH, set `SCHOLARDEX_PYTHON` to its executable; `SCHOLARDEX_CACHE_DIR` chooses the runtime cache location.

No AI API key is needed to search, open papers, browse your library or export saved summaries.

## Why ScholarDex?

- **Find research:** concurrent searches across six academic sources, duplicate merging, citation/year ranking and a local search cache.
- **Trace citations:** follow both incoming citations and outgoing references from a known paper.
- **Read the original:** the table includes paper IDs, with known free-access links below the numbered results table, ready to copy or open.
- **Summarize the evidence:** retrieves available full paper text from open-access PDFs or Europe PMC XML; clearly labels abstract-only summaries when full text is unavailable. It won't request a summary based on metadata alone.
- **Bring your own AI:** configure Gemini, OpenAI-compatible APIs (including OpenRouter, Groq and local Ollama), Anthropic, or a custom Python backend.
- **Keep a research library:** save summaries locally and export Markdown, JSON or BibTeX for your research workflow.

### Research sources

| Source | Useful for | CLI source ID |
|---|---|---|
| [arXiv](https://arxiv.org/) | Preprints in computing, mathematics, physics and more | `arxiv` |
| [Hugging Face Papers](https://huggingface.co/papers) | AI and machine learning research | `huggingface` |
| [Europe PMC](https://europepmc.org/) | Biomedical and life-science literature | `europe_pmc` |
| [OpenAlex](https://openalex.org/) | Multidisciplinary scholarly discovery | `openalex` |
| [Semantic Scholar](https://www.semanticscholar.org/) | Scholarly search and public PDF links | `semantic` |
| [Crossref](https://www.crossref.org/) | DOI resolution and bibliographic metadata | `crossref` |

Search defaults to papers with known free-access links. Use `--include-all` to include abstract and metadata records without a known free copy. Availability depends on the source and publisher; an indexed link isn't a guarantee that the full text remains accessible.

Sources are queried independently, so temporary outages, malformed provider responses and rate limits don't stop the other providers from returning results. OpenAlex and Semantic Scholar support optional `OPENALEX_API_KEY` and `SEMANTIC_SCHOLAR_API_KEY` environment variables.

## Citation tracking and fast repeat searches

Copy the Paper ID from the search table to trace its citation network. Long identifiers are also printed in full beneath the table. DOI, arXiv, PMID, PMC, Semantic Scholar and OpenAlex identifiers are accepted:

```sh
scholardex citations 10.48550/arXiv.2005.11401
scholardex citations 2005.11401 --direction incoming --count 10
scholardex citations https://arxiv.org/abs/2005.11401 --direction outgoing
```

Citation tracking uses the Semantic Scholar Graph API, with a clearly labeled OpenAlex fallback for supported identifiers if Semantic Scholar rate-limits a request. Incoming citations are papers that cite the selected paper; outgoing references are papers it cites. The default is five results per direction, and `--count` accepts up to 100. Citation coverage varies by publication, and links are not guaranteed free full text. If anonymous requests are rate-limited, retry later or set `SEMANTIC_SCHOLAR_API_KEY`. The native npm CLI does not need Python for citations.

Repeat native searches reuse each provider’s successful, nonempty results for up to six hours. The local cache has 252 bounded entries of at most 128 KiB each. Failed requests and empty results are retried on the next search, so a partially cached search may still wait for a provider. No API keys, raw search query or complete PDFs are written by the search cache.

```sh
scholardex search quantum computing
scholardex search quantum computing --refresh
scholardex search quantum computing --no-cache
```

Use `--refresh` to fetch fresh results and replace successful cache entries, or `--no-cache` to bypass the cache entirely. Customize the cache location with `SCHOLARDEX_CACHE_DIR`.

## Search, read and summarize

After global installation, use `scholardex` directly. Without installation, prefix the commands below with `npx`.

```sh
# Open-access literature search (up to eight results per source)
scholardex search renewable energy storage --count 8

# Include metadata-only papers
scholardex search renewable energy storage --include-all

# Search selected research sources
scholardex search attention mechanism --source huggingface --source arxiv

# Inspect metadata or open a paper in your browser
scholardex get 10.48550/arXiv.2005.11401
scholardex open https://arxiv.org/abs/2005.11401
```

After configuring an AI model, summarize a numbered search result or give it a research paper URL, DOI, arXiv ID or local PDF:

```sh
scholardex search graph neural networks --summarize 3 --no-save
scholardex summarize 10.48550/arXiv.2005.11401
scholardex summarize https://arxiv.org/abs/2005.11401
scholardex summarize paper.pdf
```

Summaries are structured into an abstract, key contributions, methods, findings and limitations. Missing details are explicitly requested to be marked as not reported in the supplied text. AI-generated summaries can still contain errors: check important claims against the original paper.

Full text is fetched only when needed for summarization. If unavailable, ScholarDex can use the abstract instead; scanned PDFs without extractable text require OCR first.

## Configure your AI

Choose an API and a model available in your account. Keys can be entered using a masked prompt. Gemini with `gemini-3.5-flash-lite` is the default.

```sh
# Gemini
scholardex config --set-provider gemini --set-model gemini-3.5-flash-lite --prompt-key

# OpenAI
scholardex config --set-provider openai --set-base-url https://api.openai.com/v1 --set-model YOUR_MODEL --prompt-key

# OpenRouter (or another OpenAI Chat Completions-compatible endpoint)
scholardex config --set-provider openai-compatible --set-base-url https://openrouter.ai/api/v1 --set-model YOUR_MODEL --prompt-key

# Anthropic
scholardex config --set-provider anthropic --set-model YOUR_CLAUDE_MODEL --prompt-key

# Local Ollama (requires a running server and an installed model)
scholardex config --set-provider openai-compatible --set-base-url http://localhost:11434/v1 --set-model YOUR_LOCAL_MODEL --clear-key

# Inspect settings without displaying the key
scholardex config --show
```

Prefer `--prompt-key` over a command-line key, which may end up in shell history. You can also supply settings without saving credentials locally:

- `SCHOLARDEX_AI_PROVIDER`, `SCHOLARDEX_AI_MODEL`, `SCHOLARDEX_AI_BASE_URL`
- `SCHOLARDEX_AI_API_KEY`: an explicit key for the chosen endpoint.
- `GEMINI_API_KEY` / `GOOGLE_API_KEY`, `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` for the matching official endpoint.

Saved settings are kept in `~/.scholardex/config.toml` (with private file permissions on POSIX). Switching providers or endpoints clears the old saved key; remove it with `scholardex config --clear-key`. Legacy Gemini configurations are recognized and the previous default model is migrated.

When summarizing, paper content is sent to your configured AI endpoint. Only send documents you are comfortable sharing with that provider. AI availability, pricing and rate limits depend on the chosen service.

## Your literature review, saved locally

```sh
scholardex library
scholardex export --format md
scholardex export --format json
scholardex export --format bib
scholardex export --format all
```

Saved summaries live in `~/.scholardex/library/`; export files are written separately to `~/.scholardex/library/exports/`.

## Python installation and SDK

Prefer Python instead of npm? Install directly from this repository:

```sh
git clone https://github.com/parasraju/scholarDex.git
cd scholarDex
python -m pip install .
scholardex --help
```

The same engine is available as a Python SDK:

```python
from scholardex import ScholarDex

sdk = ScholarDex()
papers = sdk.search("graph neural networks")
if papers:
    paper = papers[0]
    summary = sdk.summarize(paper)
    sdk.save(paper, summary)
    print(paper.citation("APA"))
```

Use `sdk.search(query, open_access_only=False)` to include metadata-only records.

To integrate an API with another protocol, implement the public `GenerationBackend` contract: a `model_name` property and `generate(prompt: str) -> Generation`. Inject it using `ScholarDex(backend=my_backend)`. A custom backend returns a `Generation` containing the response text and actual model identifier.

The npm package is a CLI, not a JavaScript SDK. Its native Node search and the Python SDK share the same research sources and open-access-first workflow.

## Help & development

```sh
scholardex --version
scholardex --help
scholardex search --help
npm test
python -m unittest discover -s tests -v
```

Python regression tests mock AI and research-provider network requests; no paid model calls or API keys are required.

See the [source code](https://github.com/parasraju/scholarDex), [changelog](https://github.com/parasraju/scholarDex/blob/main/CHANGELOG.md), or [report an issue](https://github.com/parasraju/scholarDex/issues).

[MIT License](https://github.com/parasraju/scholarDex/blob/main/LICENSE).
