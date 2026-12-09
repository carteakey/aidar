from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, TypedDict
from urllib.parse import urlparse

import click

from aidar.cli.main import aidar
from aidar.core.analyzer import Analyzer
from aidar.core.discovery import DEFAULT_DISCOVERY_TIMEOUT, _parse_target, discover_urls
from aidar.core.ingestion import ScanSummary, filter_prose_urls, scan_urls
from aidar.models.config import AppConfig
from aidar.output.renderer import console
from aidar.patterns.registry import PatternRegistry


class TrackSummary(TypedDict):
    status: str
    discovered: int
    queued: int
    saved: int
    filtered: int
    attempted: int
    failed: int
    reasons: dict[str, int]


@aidar.command()
@click.argument("domain")
@click.option(
    "--limit",
    default=100,
    show_default=True,
    help="Max pages to scan per run",
)
@click.option(
    "--concurrency",
    default=10,
    show_default=True,
    help="Concurrent HTTP requests",
)
@click.option(
    "--db",
    "db_path",
    default="aidar.db",
    show_default=True,
    help="SQLite database path",
)
@click.option(
    "--skip-existing/--no-skip-existing",
    default=True,
    show_default=True,
    help="Skip URLs already in the database",
)
@click.option(
    "--source",
    type=click.Choice(["auto", "sitemap", "rss"]),
    default="auto",
    show_default=True,
)
@click.option(
    "--rescan-stale/--no-rescan-stale",
    default=True,
    show_default=True,
    help="Automatically re-scan URLs when pattern revisions/fingerprints changed",
)
@click.option(
    "--skip-pattern",
    "skip_patterns",
    multiple=True,
    default=(),
    help="Skip URLs containing this substring (e.g. /tag/, /page/). Repeatable.",
)
@click.option(
    "--discovery-timeout",
    default=DEFAULT_DISCOVERY_TIMEOUT,
    show_default=True,
    type=float,
    help="Max seconds for sitemap discovery before timing out",
)
@click.pass_context
def track(
    ctx: click.Context,
    domain: str,
    limit: int,
    concurrency: int,
    db_path: str,
    skip_existing: bool,
    source: str,
    rescan_stale: bool,
    skip_patterns: tuple[str, ...],
    discovery_timeout: float,
) -> None:
    """Discover and scan all pages for a domain, save results to DB.

    Designed to be run periodically (e.g. cron) to track stylistic drift.

    \b
    Examples:
      aidar track carteakey.dev
      aidar track medium.com --limit 200 --concurrency 20
      aidar track gwern.net --skip-pattern /doc/ --skip-pattern /doc
      aidar track ainewsinternational.com --skip-pattern /tag/ --skip-pattern /page/
    """
    run_track_domain(
        analyzer=ctx.obj["analyzer"],
        config=ctx.obj["config"],
        registry=ctx.obj["registry"],
        domain=domain,
        limit=limit,
        concurrency=concurrency,
        db_path=db_path,
        skip_existing=skip_existing,
        source=source,
        rescan_stale=rescan_stale,
        skip_patterns=skip_patterns,
        discovery_timeout=discovery_timeout,
    )


def run_track_domain(
    *,
    analyzer: Analyzer,
    config: AppConfig,
    registry: PatternRegistry,
    domain: str,
    limit: int = 100,
    concurrency: int = 10,
    db_path: str = "aidar.db",
    skip_existing: bool = True,
    source: str = "auto",
    rescan_stale: bool = True,
    skip_patterns: tuple[str, ...] = (),
    discovery_timeout: float = DEFAULT_DISCOVERY_TIMEOUT,
) -> dict[str, Any]:
    """
    Shared track execution for CLI and background worker.
    Returns summary counters for observability.
    """
    from aidar.db.database import get_connection
    from aidar.db.queries import store_result, url_already_scanned

    base_url, path_prefix = _parse_target(domain)
    domain_name = urlparse(base_url).netloc
    scope_label = f"{domain_name}{path_prefix}" if path_prefix else domain_name

    console.print(f"\n[bold]Tracking:[/bold] {scope_label}")
    console.print("[dim]Discovering URLs...[/dim]")

    conn = get_connection(db_path)

    discovery = discover_urls(
        domain,
        limit=limit,
        source_type=source,
        timeout=discovery_timeout,
        skip_patterns=skip_patterns,
        exclude=(lambda u: url_already_scanned(conn, u)) if skip_existing else None,
    )

    urls = discovery.urls
    discovered_count = len(urls) + discovery.excluded_count
    summary = ScanSummary(discovered=discovered_count)
    if skip_existing and discovery.excluded_count:
        summary.filtered += discovery.excluded_count
        summary.reasons["already_scanned"] += discovery.excluded_count
    if discovery.summary:
        style = "yellow" if (discovery.sitemap_timed_out or discovery.source == "rss") else "dim"
        console.print(f"[{style}]{discovery.summary}[/{style}]")
    if discovered_count > 0:
        console.print(f"[dim]Discovered {discovered_count} URLs.[/dim]")
        if skip_existing and discovery.excluded_count:
            console.print(f"[dim]Skipping {discovery.excluded_count} already-scanned URLs.[/dim]")
    else:
        console.print(f"[yellow]Could not discover any URLs for {scope_label} via {source}.[/yellow]")

    filtered_urls = filter_prose_urls(urls, base_url=base_url, skip_patterns=skip_patterns)
    urls = filtered_urls.kept
    summary.record_rejections(filtered_urls.rejected)

    if rescan_stale:
        from aidar.db.queries import get_stale_urls

        current_signatures = {p.id: (p.version, p.fingerprint()) for p in registry.all_patterns()}
        stale = set(get_stale_urls(conn, current_signatures, domain=domain_name))
        if stale:
            console.print(
                f"[yellow]{len(stale)} URLs stale (pattern changed) — forcing rescan.[/yellow]"
            )
            urls = list(stale | set(u for u in urls if not url_already_scanned(conn, u)))
        else:
            console.print("[dim]No stale URLs found.[/dim]")
            if skip_existing:
                before = len(urls)
                urls = [u for u in urls if not url_already_scanned(conn, u)]
                skipped = before - len(urls)
                summary.filtered += skipped
                summary.reasons["already_scanned"] += skipped
    elif skip_existing:
        before = len(urls)
        urls = [u for u in urls if not url_already_scanned(conn, u)]
        skipped = before - len(urls)
        if skipped:
            console.print(f"[dim]Skipping {skipped} already-scanned URLs.[/dim]")
            summary.filtered += skipped
            summary.reasons["already_scanned"] += skipped

    final_filter = filter_prose_urls(urls, base_url=base_url, skip_patterns=skip_patterns)
    urls = final_filter.kept
    summary.record_rejections(final_filter.rejected)

    if not urls:
        if discovered_count == 0:
            status = "no_discovery"
        else:
            console.print("[green]All URLs already up to date.[/green]")
            status = "all_existing"
        _print_domain_summary(conn, domain_name)
        console.print(
            "[bold]Run summary:[/bold] "
            f"discovered={summary.discovered} filtered={summary.filtered} "
            "attempted=0 saved=0 failed=0"
        )
        return {
            "status": status,
            "discovered": discovered_count,
            "queued": 0,
            "saved": 0,
            "filtered": summary.filtered,
            "attempted": 0,
            "failed": 0,
            "reasons": dict(summary.reasons),
            "discovery_summary": discovery.summary,
            "sitemap_timed_out": discovery.sitemap_timed_out,
        }

    if len(urls) > limit:
        deferred = len(urls) - limit
        summary.filtered += deferred
        summary.reasons["limit"] += deferred
        urls = urls[:limit]
    console.print(f"[bold]Scanning {len(urls)} URLs (concurrency={concurrency})...[/bold]\n")

    outcomes = asyncio.run(scan_urls(urls, analyzer, config, concurrency=concurrency))
    summary.record_outcomes(outcomes)
    results = [outcome.result for outcome in outcomes if outcome.result is not None]
    for result in results:
        store_result(conn, result)

    console.print(f"\n[green]Saved {len(results)} results to {db_path}[/green]")
    console.print(
        "[bold]Run summary:[/bold] "
        f"discovered={summary.discovered} filtered={summary.filtered} "
        f"attempted={summary.attempted} saved={summary.saved} failed={summary.failed}"
    )
    if summary.reasons:
        reasons = ", ".join(f"{key}={value}" for key, value in sorted(summary.reasons.items()))
        console.print(f"[dim]Ingestion reasons: {reasons}[/dim]")
    _print_domain_summary(conn, domain_name)
    return {
        "status": "scanned",
        "discovered": discovered_count,
        "queued": len(urls),
        "saved": len(results),
        "filtered": summary.filtered,
        "attempted": summary.attempted,
        "failed": summary.failed,
        "reasons": dict(sorted(summary.reasons.items())),
        "discovery_summary": discovery.summary,
        "sitemap_timed_out": discovery.sitemap_timed_out,
    }


def _print_domain_summary(conn: sqlite3.Connection, domain: str) -> None:
    from aidar.db.queries import get_domain_stats

    stats = get_domain_stats(conn, domain)
    if stats.get("scans", 0) == 0:
        return

    console.print(f"\n[bold]Domain summary:[/bold] {domain}")
    console.print(f"  Pages scanned : {stats['scans']}")
    console.print(f"  Avg index     : {stats['avg_score']}/100")
    console.print(f"  Range         : {stats['min_score']} – {stats['max_score']}")
    if stats.get("excluded_quote_words"):
        console.print(f"  Quoted words  : {stats['excluded_quote_words']:,} excluded")
    labels = stats.get("label_counts", {})
    console.print(
        f"  Labels        : "
        f"[red]{labels.get('LIKELY AI', 0)} AI[/red]  "
        f"[yellow]{labels.get('UNCERTAIN', 0)} uncertain[/yellow]  "
        f"[green]{labels.get('LIKELY HUMAN', 0)} human[/green]"
    )
