from __future__ import annotations

from pathlib import Path

import click

from aidar.core.analyzer import Analyzer
from aidar.core.politeness import set_host_delay
from aidar.models.config import AppConfig
from aidar.patterns.loader import default_patterns_dir, load_patterns, load_weight_config
from aidar.patterns.registry import PatternRegistry


def _resolve_patterns_dir(override: str | None) -> Path:
    if override:
        p = Path(override)
        if not p.is_dir():
            raise click.BadParameter(f"Patterns directory does not exist: {p}")
        return p

    # Packaged data (installed wheel) or the repo checkout's patterns/ folder
    default = default_patterns_dir()
    if default is not None:
        return default

    raise click.UsageError(
        "Could not find the patterns/ directory. Use --patterns-dir to specify its location."
    )


@click.group()
@click.option(
    "--patterns-dir",
    default=None,
    envvar="AIDAR_PATTERNS_DIR",
    help="Path to patterns/ directory (default: auto-detected)",
)
@click.option(
    "--host-delay",
    type=float,
    default=None,
    envvar="AIDAR_HOST_DELAY",
    help="Minimum seconds between requests to the same host (default: 1.0)",
)
@click.option(
    "--output",
    type=click.Choice(["terminal", "json"]),
    default="terminal",
    show_default=True,
    help="Output format",
)
@click.pass_context
def aidar(
    ctx: click.Context, patterns_dir: str | None, host_delay: float | None, output: str
) -> None:
    """aidar — track stylistic patterns across the web to surface AI-era writing trends."""
    ctx.ensure_object(dict)
    set_host_delay(host_delay)

    resolved = _resolve_patterns_dir(patterns_dir)
    loaded_patterns = load_patterns(resolved)
    weights = load_weight_config(resolved)

    registry = PatternRegistry(loaded_patterns)
    analyzer = Analyzer(registry, aggregation=weights.aggregation, cluster=weights.cluster)

    ctx.obj["analyzer"] = analyzer
    ctx.obj["registry"] = registry
    ctx.obj["patterns_dir"] = resolved
    ctx.obj["output"] = output
    ctx.obj["config"] = AppConfig(
        patterns_dir=str(resolved),
        weights=weights,
    )


# Import subcommands so click can register them
from aidar.cli import (  # noqa: E402, F401
    analyze,
    audit,
    backfill,
    benchmark,
    compare,
    diff,
    discover,
    export,
    patterns,
    scan,
    track,
    worker,
)
from aidar.cli import eval as eval_cli  # noqa: E402, F401
