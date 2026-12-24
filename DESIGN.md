# ScholarDex architecture

ScholarDex is an npm-distributed, open-access-first research CLI with a Python SDK.

## Entry points

- `bin/scholardex.cjs` is the npm CLI entry point. It provides help and version without starting Python.
- `bin/search.cjs` performs ordinary searches directly in Node, using six research-provider APIs concurrently with bounded timeouts and response sizes.
- `scholardex.cli` and `ScholarDex` expose the Python CLI and SDK. Advanced npm commands lazily provision an isolated, versioned Python runtime using the bundled source. The launcher verifies the installed engine version and caches the ready runtime.

## Search flow

```text
Query -> six providers (concurrent) -> normalize metadata -> merge duplicates
      -> rank -> filter known free-access records -> numbered table + paper URLs
```

Provider errors and rate limits degrade to the remaining sources. Search only retrieves bibliographic data; it does not download complete papers or call AI APIs.

## Advanced commands

The Python facade resolves identifiers, retrieves publicly accessible PDF/XML text when available, and passes supplied paper evidence to the configured AI backend. Native Gemini, OpenAI-compatible, Anthropic and injected SDK backends are supported. Missing or blocked evidence is surfaced; abstract-only summaries are explicitly labeled.

Configuration and the summary library live under the user's `~/.scholardex/` directory. API keys are isolated by provider and endpoint; the CLI does not print them. Library records are written under exclusive names, indexes update atomically with locking, and exports are saved separately.

## Release and development

The npm package includes the Node CLI, Python engine, package metadata, documentation and license. It does not include local environment files, user credentials or saved papers.

```sh
npm install
npm test
python -m pip install .
python -m unittest discover -s tests -v
npm pack
```

See [README.md](README.md) for supported commands, setup, requirements and provider limitations.
