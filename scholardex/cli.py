"""scholarDex CLI — thin typer commands over the ScholarDex facade.

No provider, AI, storage, or config imports here. All workflows live
behind `ScholarDex`. Errors are caught once, at the edge.
"""

from __future__ import annotations

from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.markup import escape

from . import config as config_mod
from .app import ScholarDex
from .errors import ScholarDexError
from .models import Paper, format_authors

BANNER = r"""
  _____      __          __          ____            
  / ___/_____/ /_  ____  / /___ ______/ __ \___  _  __
  \__ \/ ___/ __ \/ __ \/ / __ `/ ___/ / / / _ \| |/_/
 ___/ / /__/ / / / /_/ / / /_/ / /  / /_/ /  __/>  <  
/____/\___/_/ /_/\____/_/\__,_/_/  /_____/\___/_/|_|  
"""

app = typer.Typer(help="AI-powered research paper search and summarization.", add_completion=False)
console = Console()
err_console = Console(stderr=True)


@app.callback(invoke_without_command=True)
def _main(no_banner: bool = typer.Option(False, "--no-banner", help="Skip the banner")) -> None:
    if not no_banner:
        console.print(f"[cyan]{BANNER}[/cyan]")


@app.command()
def search(
    query: list[str] = typer.Argument(help="Search query (multiple words OK, no quotes needed)"),
    count: int = typer.Option(5, "--count", "-n", min=1, max=15, help="Results per source"),
    summarize_result: Optional[int] = typer.Option(
        None, "--summarize", "-s", min=1, help="Summarize result #N after listing"
    ),
    open_result: Optional[int] = typer.Option(None, "--open", "-open", "-o", min=1, help="Open result #N in your browser"),
    link_result: Optional[int] = typer.Option(None, "--link", "-l", min=1, help="Print the link for result #N"),
    save: bool = typer.Option(True, "--save/--no-save", help="Save the summary to the library"),
    open_access_only: bool = typer.Option(True, "--open-access-only/--include-all", help="Filter to known free-access records (or include metadata-only papers)"),
    source: Optional[list[str]] = typer.Option(None, "--source", help="Limit to selected sources: arxiv, huggingface, europe_pmc, openalex, semantic, crossref (repeatable)"),
) -> None:
    """Search papers; show links, open or summarize a numbered result."""
    _run(lambda sdk: _do_search(sdk, " ".join(query), count, summarize_result, save, open_access_only, source, open_result, link_result))


@app.command()
def get(identifier: str) -> None:
    """Resolve a URL, DOI, arXiv ID, or local PDF and show its metadata."""
    _run(lambda sdk: _do_get(sdk, identifier))


@app.command()
def open(identifier: str) -> None:
    """Open a paper's page in your default browser to read it."""
    _run(lambda sdk: _do_open(sdk, identifier))


@app.command()
def summarize(
    identifier: str,
    save: bool = typer.Option(True, "--save/--no-save", help="Save the summary to the library"),
) -> None:
    """Resolve a paper (URL, DOI, arXiv ID, or PDF) and summarize it."""
    _run(lambda sdk: _do_summarize(sdk, identifier, save))


@app.command("library")
def library() -> None:
    """List all saved summaries."""
    _run(_do_library)


@app.command()
def export(
    format: str = typer.Option("md", "--format", "-f", help="Export format: md, json, bib, or all"),
) -> None:
    """Export the library to Markdown, JSON, or BibTeX."""
    _run(lambda sdk: _do_export(sdk, format))


@app.command()
def config(
    set_key: Optional[str] = typer.Option(None, "--set-key", "-k", help="Set an AI API key (prefer --prompt-key or environment variable)"),
    prompt_key: bool = typer.Option(False, "--prompt-key", help="Enter an AI API key without echoing it"),
    clear_key: bool = typer.Option(False, "--clear-key", help="Remove the saved AI API key"),
    set_provider: Optional[str] = typer.Option(None, "--set-provider", "--provider", "-p", help="gemini, openai-compatible, or anthropic"),
    set_model: Optional[str] = typer.Option(None, "--set-model", "-m", help="Set any model identifier supported by your API"),
    set_base_url: Optional[str] = typer.Option(None, "--set-base-url", "--base-url", help="Set API base URL (e.g. https://openrouter.ai/api/v1)"),
    show: bool = typer.Option(False, "--show", help="Show current AI settings (no key is printed)"),
) -> None:
    """View or update provider-neutral AI configuration."""
    if sum([set_key is not None, prompt_key, clear_key]) > 1:
        raise typer.BadParameter("Use only one of --set-key, --prompt-key, or --clear-key.")
    if prompt_key:
        set_key = typer.prompt("API key", hide_input=True)
    if clear_key:
        set_key = ""
    _run(lambda _sdk: _do_config(set_key, set_provider, set_model, set_base_url, show))


# ---------------------------------------------------------------------------
# Command bodies
# ---------------------------------------------------------------------------
def _run(fn) -> None:
    try:
        sdk = ScholarDex()
        fn(sdk)
    except ScholarDexError as e:
        err_console.print(f"[red]{escape(str(e))}[/red]")
        raise typer.Exit(1) from e


def _do_search(sdk: ScholarDex, query: str, count: int, pick: Optional[int], save: bool, open_access_only: bool = True, sources: list[str] | None = None, open_result: Optional[int] = None, link_result: Optional[int] = None) -> None:
    with console.status(f"Searching for '{escape(query)}'..."):
        papers = sdk.search(query, limit=count, open_access_only=open_access_only, sources=sources)

    if not papers:
        err_console.print("[red]No known open-access results. Try --include-all for metadata-only matches.[/red]" if open_access_only else "[red]No results found. Check provider warnings or try another query.[/red]")
        raise typer.Exit(1)

    table = Table(title=f'Results for "{escape(query)}"')
    table.add_column("#", justify="right", style="cyan")
    table.add_column("Title", style="bold")
    table.add_column("Year", justify="right")
    table.add_column("Citations", justify="right")
    table.add_column("Source")
    table.add_column("Access")
    for i, p in enumerate(papers, 1):
        citations_str = str(p.citations) if (p.citations is not None and p.citations > 0) else "-"
        table.add_row(
            str(i),
            escape(p.title[:100]),
            str(p.year or "?"),
            citations_str,
            escape(p.source or "unknown"),
            "Free link" if p.has_open_access else ("Abstract" if p.abstract else "Metadata"),
        )
    console.print(table)
    console.print("[bold]Paper links (free access where available):[/bold]")
    for i, paper in enumerate(papers, 1):
        url = _paper_link(paper)
        if url:
            label = "free" if paper.oa_url or paper.pdf_url else "metadata"
            console.print(f"{i}. [{label}] {url}", markup=False, highlight=False)
        else:
            console.print(f"{i}. No URL available", markup=False)

    if open_result is not None or link_result is not None:
        for index in (open_result, link_result):
            if index is not None and not 1 <= index <= len(papers):
                err_console.print(f"[red]No result #{index}. Pick 1-{len(papers)} or increase --count.[/red]")
                raise typer.Exit(1)
        if link_result is not None:
            url = _paper_link(papers[link_result - 1])
            if not url:
                err_console.print("[red]No URL available for this paper.[/red]")
                raise typer.Exit(1)
            console.print(f"Result #{link_result}: {url}", markup=False)
        if open_result is not None:
            _open_paper(papers[open_result - 1])

    if pick is not None:
        if pick < 1 or pick > len(papers):
            err_console.print(f"[red]No result #{pick}. Pick 1-{len(papers)}.[/red]")
            raise typer.Exit(1)
        paper = papers[pick - 1]
        console.print(f"[dim]Summarizing result #{pick}...[/dim]")
        _print_paper(paper)
        result = _summarize(sdk, paper)
        console.print(Panel(escape(result.summary), title=f"Summary ({escape(result.model)})", border_style="green"))
        if save:
            path = sdk.save(paper, result)
            console.print(f"[green]Saved to {path}[/green]")
        else:
            console.print("[dim]Not saved (--no-save).[/dim]")


def _do_get(sdk: ScholarDex, identifier: str) -> None:
    with console.status("Resolving paper..."):
        paper = sdk.load(identifier)
    _print_paper(paper)


def _do_open(sdk: ScholarDex, identifier: str) -> None:
    with console.status("Resolving paper..."):
        paper = sdk.load(identifier)
    _open_paper(paper)


def _paper_link(paper: Paper) -> str:
    return paper.oa_url or paper.pdf_url or paper.url or (f"https://doi.org/{paper.doi}" if paper.doi else "")


def _open_paper(paper: Paper) -> None:
    import webbrowser

    url = _paper_link(paper)
    if not url:
        err_console.print("[red]No URL available for this paper.[/red]")
        raise typer.Exit(1)
    console.print(f"Opening {url}", markup=False, highlight=False)
    if not webbrowser.open(url):
        err_console.print("[yellow]Browser could not be opened. Copy the link above.[/yellow]")
        raise typer.Exit(1)


def _do_summarize(sdk: ScholarDex, identifier: str, save: bool) -> None:
    with console.status("Resolving paper..."):
        paper = sdk.load(identifier)
    _print_paper(paper)

    result = _summarize(sdk, paper)
    console.print(Panel(escape(result.summary), title=f"Summary ({escape(result.model)})", border_style="green"))

    if save:
        path = sdk.save(paper, result)
        console.print(f"[green]Saved to {path}[/green]")
    else:
        console.print("[dim]Not saved (--no-save).[/dim]")


def _do_library(sdk: ScholarDex) -> None:
    papers = sdk.library()
    if not papers:
        console.print("Library is empty. Run `scholardex summarize` to add a paper.")
        return
    table = Table(title="scholarDex Library")
    table.add_column("Title", style="bold")
    table.add_column("Year", justify="right")
    table.add_column("Citations", justify="right")
    table.add_column("Source")
    for meta in papers:
        citations = meta.get("citations")
        citations_str = str(citations) if (citations is not None and citations > 0) else "-"
        table.add_row(
            meta["title"][:80],
            str(meta.get("year") or "?"),
            citations_str,
            meta.get("source", ""),
        )
    console.print(table)


def _do_export(sdk: ScholarDex, format: str) -> None:
    path = sdk.export(format)
    console.print(f"[green]Exported[/green] {path}")


def _do_config(set_key, set_provider, set_model, set_base_url, show) -> None:
    if any(v is not None for v in (set_key, set_provider, set_model, set_base_url)):
        config_mod.update_ai_config(provider=set_provider, api_key=set_key, model=set_model, base_url=set_base_url)
        console.print("[green]AI configuration saved.[/green]")
    if show or all(v is None for v in (set_key, set_provider, set_model, set_base_url)):
        cfg = config_mod.ai_settings()
        console.print(Panel(
            f"Provider: {escape(cfg['provider'])}\n"
            f"Model:    {escape(cfg['model'] or '(not set)')}\n"
            f"Base URL: {escape(cfg['base_url'])}\n"
            f"API key:  {'[green]set[/green]' if cfg['api_key'] else '[dim]not set[/dim]'}",
            title="scholarDex AI config",
        ))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _print_paper(paper: Paper) -> None:
    lines = [
        f"[bold]{escape(paper.title)}[/bold]",
        f"Authors: {escape(format_authors(paper.authors))}",
        f"Year: {paper.year or 'Unknown'} | Source: {escape(paper.source or 'Unknown')} | Citations: {paper.citations or '-'}",
        f"URL: {escape(paper.url or 'N/A')}",
    ]
    if paper.doi:
        lines.append(f"DOI: {escape(paper.doi)}")
    if paper.oa_url or paper.pdf_url:
        lines.append(f"Free access: {escape(paper.oa_url or paper.pdf_url)}")
    else:
        lines.append("Access: " + ("Available text" if paper.full_text else "Abstract only" if paper.abstract else "Metadata only"))
    console.print(Panel("\n".join(lines), title="Paper"))


def _summarize(sdk: ScholarDex, paper: Paper):
    with console.status("Retrieving available paper text and summarizing..."):
        return sdk.summarize(paper)


def main() -> None:
    app()


if __name__ == "__main__":
    app()
