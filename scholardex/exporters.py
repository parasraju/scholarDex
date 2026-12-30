"""Export the local library to a separate directory, never over a saved paper."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from pathlib import Path

from . import storage
from .errors import StorageError


def export(format_name: str) -> Path:
    """Export to Markdown, JSON, BibTeX, or all three."""
    format_name = format_name.lower()
    if format_name not in {"json", "bib", "bibtex", "md", "all"}:
        raise StorageError(f"Unknown export format: {format_name}")
    index = storage.library_snapshot()
    if not index:
        raise StorageError("No summaries in the library yet.")
    if format_name == "json":
        return _export_json(index)
    if format_name in {"bib", "bibtex"}:
        return _export_bibtex(index)
    if format_name == "all":
        _export_json(index)
        _export_bibtex(index)
    return _output("library.md", _markdown_chunks(index))


def _output(name: str, content: str | Iterable[str]) -> Path:
    path = storage.LIBRARY_DIR / "exports" / name
    if path.parent.is_symlink():
        raise StorageError("Refusing to export into a linked directory.")
    storage.atomic_write(path, content)
    return path


def _markdown_chunks(index: dict) -> Iterator[str]:
    yield "# scholarDex Library\n"
    try:
        for slug in storage.newest_first(index):
            path = storage.paper_path(slug)
            if not path.is_file():
                raise StorageError(f"Saved summary missing: {slug}.md")
            yield "\n"
            with path.open(encoding="utf-8") as source:
                while chunk := source.read(64 * 1024):
                    yield chunk
            yield "\n\n---\n"
    except (OSError, UnicodeError) as exc:
        raise StorageError(f"Could not read saved summary: {exc}") from exc


def _export_json(index: dict) -> Path:
    return _output("library.json", json.dumps(index, indent=2, ensure_ascii=False, default=str))


def _bib_escape(value: object) -> str:
    # Escape characters that can disrupt BibTeX braced values or TeX output.
    replacements = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%",
                    "&": r"\&", "#": r"\#", "_": r"\_", "$": r"\$",
                    "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(replacements.get(c, c) for c in str(value)).replace("\n", " ")


def _export_bibtex(index: dict) -> Path:
    entries = []
    keys = set()
    for slug, meta in sorted(index.items()):
        # Preserve the full slug including its unique collision suffix.
        base = "ref_" + (re.sub(r"[^A-Za-z0-9_-]", "_", slug) or "paper")
        key = base
        i = 2
        while key.casefold() in keys:
            key = f"{base}_{i}"
            i += 1
        keys.add(key.casefold())
        authors = meta.get("authors") or []
        if isinstance(authors, list):
            authors = " and ".join(str(a) for a in authors)
        fields = [("title", meta.get("title") or "Untitled"),
                  ("author", authors), ("year", meta.get("year")),
                  ("doi", meta.get("doi")), ("url", meta.get("url")),
                  ("note", f"Source: {meta['source']}" if meta.get("source") else "")]
        rendered = [f"  {name}={{{_bib_escape(value)}}}" for name, value in fields if value]
        entries.append(f"@article{{{key},\n" + ",\n".join(rendered) + "\n}")
    return _output("library.bib", "\n\n".join(entries) + "\n")
