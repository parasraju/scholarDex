"""Local summary library, with exclusive paper writes and an atomic index."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from filelock import FileLock, Timeout

from . import config
from .errors import StorageError
from .models import Paper, SummaryResult, format_authors

LIBRARY_DIR = config.CONFIG_DIR / "library"
_INDEX_PATH = LIBRARY_DIR / "index.json"
_RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def _slug(title: str, year: int | None = None) -> str:
    normalized = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")[:80].rstrip("-") or "untitled"
    if year:
        slug = f"{year}-{slug}"
    if slug in _RESERVED_NAMES:
        slug = f"paper-{slug}"
    return slug


def _ensure_dirs() -> None:
    try:
        LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageError("Could not create the library directory.") from exc


def _load_index() -> dict:
    if _INDEX_PATH.exists():
        try:
            index = json.loads(_INDEX_PATH.read_text(encoding="utf-8"))
            if not isinstance(index, dict) or any(not isinstance(v, dict) for v in index.values()):
                raise ValueError("Invalid library index")
            return index
        except (ValueError, OSError) as exc:
            raise StorageError(f"Could not read library index: {exc}") from exc
    return {}


def atomic_write(path: Path, text: str | Iterable[str]) -> None:
    """Replace a generated file atomically, leaving the old file on failure."""
    temp_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}-", delete=False) as temp:
            temp_path = Path(temp.name)
            if isinstance(text, str):
                temp.write(text)
            else:
                temp.writelines(text)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_path, path)
    except OSError as exc:
        raise StorageError(f"Could not write {path.name}: {exc}") from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _save_index(index: dict) -> None:
    atomic_write(_INDEX_PATH, json.dumps(index, indent=2, ensure_ascii=False, default=str))


def _lock() -> FileLock:
    _ensure_dirs()
    return FileLock(str(LIBRARY_DIR / ".index.lock"), timeout=10)


def paper_path(slug: str) -> Path:
    """Resolve a library-owned filename, independently of historical absolute paths."""
    if not re.fullmatch(r"[a-zA-Z0-9-]+", slug):
        raise StorageError("Invalid paper identifier in library index.")
    path = LIBRARY_DIR / f"{slug}.md"
    if path.is_symlink():
        raise StorageError("Refusing a linked library paper.")
    return path


def _summary_markdown(paper: Paper, result: SummaryResult, date: str) -> str:
    return "\n".join([
        f"# {paper.title}", "",
        f"- **Authors:** {format_authors(paper.authors)}",
        f"- **Year:** {paper.year or 'Unknown'}",
        f"- **Source:** {paper.source or 'Unknown'}",
        f"- **URL:** {paper.url or 'N/A'}",
        f"- **Open access:** {paper.oa_url or paper.pdf_url or 'N/A'}",
        f"- **DOI:** {paper.doi or 'N/A'}",
        f"- **Added:** {date}",
        f"- **Model:** {result.model}", "", "---", "", result.summary, "",
    ])


def save_paper(paper: Paper, result: SummaryResult) -> Path:
    """Persist a paper without overwriting any existing summary (even unindexed)."""
    base_slug = _slug(paper.title, paper.year)
    date = datetime.now().strftime("%Y-%m-%d %H:%M")
    md = _summary_markdown(paper, result, date)
    try:
        with _lock():
            index = _load_index()
            i = 0
            while True:
                slug = f"{base_slug}-{i}" if i else base_slug
                i += 1
                if slug in index:
                    continue
                # Use exclusive creation as well as the index lock. A legacy/orphan
                # paper or old export can never be overwritten.
                md_path = LIBRARY_DIR / f"{slug}.md"
                try:
                    with md_path.open("x", encoding="utf-8") as handle:
                        handle.write(md)
                    break
                except FileExistsError:
                    continue
            authors = [paper.authors] if isinstance(paper.authors, str) else list(paper.authors or [])
            index[slug] = {
                "title": paper.title, "authors": authors, "year": paper.year,
                "source": paper.source, "url": paper.url, "doi": paper.doi,
                "arxiv_id": paper.arxiv_id, "oa_url": paper.oa_url,
                "pdf_url": paper.pdf_url, "pmcid": paper.pmcid,
                "citations": paper.citations, "added": date, "model": result.model,
                "file": str(md_path),
            }
            try:
                _save_index(index)
            except StorageError:
                # Preserve the newly written summary as an orphan if index update
                # failed. Future saves cannot overwrite it.
                raise StorageError(f"Summary saved at {md_path}, but the index could not be updated.")
            return md_path
    except (OSError, Timeout) as exc:
        raise StorageError(f"Could not save paper: {exc}") from exc


def _with_legacy_authors(slug: str, meta: dict) -> dict:
    """Recover author metadata from a legacy Markdown header when available."""
    result = dict(meta)
    if "authors" not in result:
        try:
            path = paper_path(slug)
            if path.is_file():
                # Only consult the metadata header, not generated summary prose.
                with path.open(encoding="utf-8") as handle:
                    for line in handle:
                        if line.strip() == "---":
                            break
                        if line.startswith("- **Authors:** "):
                            value = line.removeprefix("- **Authors:** ").strip()
                            result["authors"] = value.split(", ") if value and value != "Unknown" else []
                            break
        except (OSError, UnicodeError, StorageError):
            pass
    result.setdefault("authors", [])
    return result


def library_snapshot() -> dict[str, dict]:
    return {slug: _with_legacy_authors(slug, meta) for slug, meta in _load_index().items()}


def newest_first(index: dict[str, dict]) -> list[str]:
    # JSON preserves insertion order, including for legacy minute-only timestamps.
    return sorted(reversed(index), key=lambda slug: index[slug].get("added", ""), reverse=True)


def list_papers() -> list[dict]:
    """Return saved papers, newest added first."""
    index = library_snapshot()
    return [index[slug] for slug in newest_first(index)]


def delete_paper(slug: str) -> bool:
    """Delete a library-owned paper by its slug."""
    try:
        with _lock():
            index = _load_index()
            if slug not in index:
                return False
            path = paper_path(slug)
            path.unlink(missing_ok=True)
            del index[slug]
            _save_index(index)
            return True
    except (OSError, Timeout) as exc:
        raise StorageError(f"Could not delete paper: {exc}") from exc


def index_path() -> Path:
    return _INDEX_PATH
