<div align="center">

  <pre>
  _____      __          __          ____
  / ___/_____/ /_  ____  / /___ ______/ __ \___  _  __
  \__ \/ ___/ __ \/ __ \/ / __ `/ ___/ / / / _ \| |/_/
 ___/ / /__/ / / / /_/ / / /_/ / /  / /_/ /  __/>  <
/____/\___/_/ /_/\____/_/\__,_/_/  /_____/\___/_/|_|
  </pre>

  **AI-powered research paper search & summarization for your terminal**

  Find research across open-access indexes, choose your own AI API and model,
  and save evidence-based summaries to a local library.

  [![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
  [![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
  [![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)]()

</div>

## What it does

- **Search:** arXiv, Hugging Face Papers, Europe PMC, OpenAlex, Crossref and Semantic Scholar.
  Search results default to records with a known free-access link; pass
  `--include-all` to include metadata and abstracts without a free copy.
- **Read:** open a discovered open-access link in your browser. Availability
  depends on the publisher or repository; not every paper has a free copy.
- **Summarize:** retrieves available open-access paper text where possible, or
  uses a clearly labeled abstract-only summary. No model request is made when
  no paper evidence is available. Local PDFs are supported.
- **Bring your own AI:** native Gemini, OpenAI-compatible APIs, Anthropic,
  and custom Python SDK backends. Model identifiers and base URLs are configurable.
- **Library:** saves summaries locally and exports to separate Markdown, JSON
  and BibTeX files without overwriting saved papers.

## Install

```bash
pip install -e .
scholardex --help
```

Searching, opening papers, and browsing the library need no AI API key.
Some research services limit anonymous traffic; OpenAlex basic access may
be enhanced with an optional `OPENALEX_API_KEY`.

## Configure your AI

The default is Gemini using `gemini-3.5-flash-lite`. You can change it to
any model supported by your selected API. For a masked key prompt:

```bash
scholardex config --set-provider gemini --set-model gemini-3.5-flash-lite --prompt-key
scholardex config --show
```

OpenAI and other Chat Completions-compatible providers (e.g. OpenRouter, Groq,
or a local Ollama instance) work with a custom model and API base URL:

```bash
scholardex config --set-provider openai --set-base-url https://api.openai.com/v1 --set-model YOUR_MODEL --prompt-key
scholardex config --set-provider openai-compatible --set-base-url https://openrouter.ai/api/v1 --set-model YOUR_MODEL --prompt-key
scholardex config --set-provider openai-compatible --set-base-url http://localhost:11434/v1 --set-model YOUR_LOCAL_MODEL --clear-key
scholardex config --set-provider anthropic --set-model YOUR_CLAUDE_MODEL --prompt-key
```

Use a model ID from your actual provider account. `--prompt-key` is recommended
over `--set-key KEY`, which can leave a key in shell history. Keys are stored
locally (with private file permissions on POSIX), never shown by
`config --show`; switching providers/endpoints clears the old saved key.
Clear it with `scholardex config --clear-key`.

You can avoid saving credentials at all using environment variables:

- `SCHOLARDEX_AI_PROVIDER`, `SCHOLARDEX_AI_MODEL`, `SCHOLARDEX_AI_BASE_URL`
- `SCHOLARDEX_AI_API_KEY` (explicit key for the selected endpoint)
- `GEMINI_API_KEY` / `GOOGLE_API_KEY`, `OPENAI_API_KEY`, or
  `ANTHROPIC_API_KEY` for the matching official endpoint only.

Old Gemini configurations are recognized, and the retired default model is
automatically migrated. AI requests send paper text to your selected API; only
summarize files you are comfortable sharing with that provider. Costs, model
availability and rate limits depend on it.

## Usage

```bash
# Known free-access results (default)
scholardex search graph neural networks --count 8
scholardex search Ironic process theory --include-all
scholardex search attention mechanism --source huggingface
# Print numbered links or open a result directly
scholardex search quantum computing --count 10 --open 20
scholardex search quantum computing --link 1

# Summarize one result with your configured model
scholardex search graph neural networks --summarize 3 --no-save

# Resolve a URL, DOI, arXiv ID, or local PDF
scholardex summarize https://arxiv.org/abs/2005.11401
scholardex summarize 10.48550/arXiv.2005.11401
scholardex summarize paper.pdf

# Read and export
scholardex get 10.48550/arXiv.2005.11401
scholardex open https://arxiv.org/abs/2005.11401
scholardex library
scholardex export --format all
```

Provider failures degrade to the remaining available sources. Search and get
do not download entire papers. During summarization, retrieval is bounded and
falls back to an abstract if the full text is not available. Scanned PDFs with
no extractable text require OCR before summarization. Free copies aren't
guaranteed for paywalled research, and ScholarDex does not bypass paywalls.

Summaries live in `~/.scholardex/library/`, exports in
`~/.scholardex/library/exports/`. Older saved papers remain in place.

## Python SDK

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

To include metadata-only records, use `sdk.search(query, open_access_only=False)`.
To integrate an API with another protocol, implement the public
`GenerationBackend` contract: a `model_name` property and
`generate(prompt: str) -> Generation`. Inject it via
`ScholarDex(backend=my_backend)`. Custom backends should return a `Generation`
with text and the actual model identifier.

## Tests

```bash
python -m unittest discover -s tests -v
```

Network and AI behavior in regression tests uses mocks; no paid model calls
or API keys are required.

## License

[MIT](LICENSE)
