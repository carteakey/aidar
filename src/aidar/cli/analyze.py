from __future__ import annotations

from datetime import date
from pathlib import Path

import click

from aidar.cli.main import aidar
from aidar.core.fetcher import FetchError, FetchResult, count_words, fetch_url, read_file
from aidar.core.ingestion import MIN_WORDS
from aidar.core.scorer import compare_model_profile, compute_aggregate
from aidar.output.formatters import to_json
from aidar.output.renderer import render_error, render_result
from aidar.patterns.loader import PatternLoadError, load_model_profile


@aidar.command()
@click.argument("target", required=False, default=None)
@click.option(
    "--text",
    default=None,
    metavar="TEXT",
    help="Analyze raw text directly instead of a URL or file path.",
)
@click.option(
    "--compare-model",
    default=None,
    help="Compare against a model profile (e.g. claude, gpt4, gemini)",
)
@click.option(
    "--min-words",
    default=MIN_WORDS,
    show_default=True,
    help="Minimum word count; warn if below this",
)
@click.option(
    "--published-date",
    default=None,
    metavar="YYYY-MM-DD",
    help="Override a missing publication date (strict ISO calendar date).",
)
@click.option(
    "--verbose",
    "-v",
    is_flag=True,
    default=False,
    help="Show per-pattern breakdown",
)
@click.pass_context
def analyze(
    ctx: click.Context,
    target: str | None,
    text: str | None,
    compare_model: str | None,
    min_words: int,
    published_date: str | None,
    verbose: bool,
) -> None:
    """Analyze a URL, local file, or raw text for AI-generated stylistic signals."""
    analyzer = ctx.obj["analyzer"]
    config = ctx.obj["config"]
    output_format = ctx.obj["output"]
    patterns_dir = ctx.obj["patterns_dir"]

    if published_date is not None:
        try:
            parsed_date = date.fromisoformat(published_date)
        except ValueError as exc:
            raise click.BadParameter("must be a valid ISO date (YYYY-MM-DD)", param_hint="--published-date") from exc
        if parsed_date.isoformat() != published_date:
            raise click.BadParameter("must use YYYY-MM-DD with zero padding", param_hint="--published-date")

    # Fetch text
    try:
        if text is not None:
            wc = count_words(text)
            fetch = FetchResult(text=text, word_count=wc)
            url, file_path = None, None
        elif target is not None:
            if target.startswith(("http://", "https://")):
                fetch = fetch_url(target)
                url, file_path = target, None
            else:
                fetch = read_file(Path(target))
                url, file_path = None, target
        else:
            raise click.UsageError("Provide a TARGET (URL or file path) or use --text TEXT.")
    except FetchError as e:
        render_error(str(e))
        raise SystemExit(1) from e

    # Publisher metadata always wins.  The explicit value only fills a missing
    # date so historical imports cannot accidentally rewrite source dates.
    if published_date is not None and not fetch.published_date:
        fetch.published_date = published_date

    if fetch.word_count < min_words:
        click.echo(
            f"Warning: only {fetch.word_count} words extracted "
            f"(--min-words={min_words}). Results may be unreliable.",
            err=True,
        )

    # Run analysis
    score_vector = analyzer.run(fetch.text, fetch.word_count, raw_html=fetch.raw_html)
    result = compute_aggregate(
        score_vector,
        config,
        url=url,
        file_path=file_path,
        word_count=fetch.word_count,
        published_date=fetch.published_date,
        title=fetch.title,
        excluded_quote_words=fetch.excluded_quote_words,
    )

    # Model comparison
    if compare_model:
        try:
            profile = load_model_profile(patterns_dir, compare_model)
            result.model_match = compare_model_profile(score_vector, profile)
        except PatternLoadError as e:
            click.echo(f"Warning: {e}", err=True)

    # Output
    if output_format == "json":
        click.echo(to_json(result))
    else:
        render_result(result, show_patterns=verbose)
