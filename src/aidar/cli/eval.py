from __future__ import annotations

import csv
import json
import re
import statistics
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import click
import yaml

from aidar.cli.main import aidar
from aidar.core.analyzer import Analyzer
from aidar.core.fetcher import read_file
from aidar.core.scorer import compute_aggregate
from aidar.models.config import AppConfig

_SLUG_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}-")


@dataclass
class DocScore:
    """One scored document with the per-pattern detail the eval report needs."""

    path: str
    label: str  # corpus label from the manifest / frontmatter
    word_count: int
    score: int  # aggregate 0-100
    aidar_label: str  # LIKELY HUMAN / UNCERTAIN / LIKELY AI
    categories: dict[str, float]  # category -> score
    normalized: dict[str, float]  # pattern id -> normalized score
    raw: dict[str, float]  # pattern id -> raw value
    pattern_category: dict[str, str]  # pattern id -> category


def auc(pos: list[float], neg: list[float]) -> float | None:
    """Mann-Whitney AUC = P[a positive score beats a negative score]; ties count half."""
    if not pos or not neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def _r(value: float | None, ndigits: int = 4) -> float | None:
    return None if value is None else round(float(value), ndigits)


def _mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def _fire_rate(values: list[float]) -> float | None:
    """Share of docs where a pattern fired (normalized score > 0)."""
    if not values:
        return None
    return sum(v > 0 for v in values) / len(values)


def _fmt(value: float | None, spec: str = ".2f") -> str:
    return "n/a" if value is None else format(value, spec)


def parse_manifest(path: Path) -> list[dict[str, str]]:
    """Read a CSV or JSONL manifest with 'path' and 'label' columns."""
    raw = path.read_text(encoding="utf-8-sig")
    rows: list[dict[str, str]] = []

    suffix = path.suffix.lower()
    if suffix == ".jsonl" or (suffix != ".csv" and raw.lstrip().startswith("{")):
        for lineno, line in enumerate(raw.splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                raise click.BadParameter(f"{path}:{lineno}: invalid JSONL ({e})") from e
            if not isinstance(obj, dict) or "path" not in obj or "label" not in obj:
                raise click.BadParameter(f"{path}:{lineno}: JSONL rows need 'path' and 'label'")
            rows.append({"path": str(obj["path"]).strip(), "label": str(obj["label"]).strip()})
    else:
        reader = csv.DictReader(raw.splitlines())
        if not reader.fieldnames or not {"path", "label"} <= set(reader.fieldnames):
            raise click.BadParameter(f"{path}: manifest needs 'path' and 'label' columns")
        rows = [
            {"path": (row.get("path") or "").strip(), "label": (row.get("label") or "").strip()}
            for row in reader
            if (row.get("path") or "").strip() or (row.get("label") or "").strip()
        ]

    bad = [row for row in rows if not row["path"] or not row["label"]]
    if bad:
        raise click.BadParameter(f"{path}: {len(bad)} row(s) missing path or label")
    return rows


def write_manifest_csv(rows: list[dict[str, str]], out: Path) -> None:
    """Persist a resolved manifest as path,label CSV (sorted, for stable diffs)."""
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["path", "label"])
        writer.writeheader()
        for row in sorted(rows, key=lambda r: (r["path"], r["label"])):
            writer.writerow(row)


def frontmatter_value(text: str, field_name: str) -> str | None:
    """Read one field from a markdown file's frontmatter (YAML block, then regex)."""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            fm_block = text[3:end]
            try:
                data = yaml.safe_load(fm_block)
            except yaml.YAMLError:
                data = None
            if isinstance(data, dict):
                value = data.get(field_name)
                if value is not None and str(value).strip():
                    return str(value).strip()
                return None
            m = re.search(rf"^{re.escape(field_name)}:\s*(\S+)", fm_block, re.MULTILINE)
            return m.group(1) if m else None
    m = re.search(rf"^{re.escape(field_name)}:\s*(\S+)", text, re.MULTILINE)
    return m.group(1) if m else None


class _CanonicalLinkParser(HTMLParser):
    """Extract the href from the first <link rel="canonical"> in <head>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.href: str | None = None
        self.in_body = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "body":
            self.in_body = True
            return
        if lower == "link" and self.href is None:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            rels = attr_map.get("rel", "").lower().split()
            if "canonical" in rels:
                href = attr_map.get("href", "").strip()
                if href:
                    self.href = href


def _extract_canonical_href(html_path: Path) -> str | None:
    parser = _CanonicalLinkParser()
    try:
        with html_path.open("r", encoding="utf-8", errors="replace") as fh:
            for chunk in iter(lambda: fh.read(4096), ""):
                parser.feed(chunk)
                if parser.href is not None or parser.in_body:
                    break
    except OSError:
        return None
    return parser.href


def _normalize_url_path(url_or_path: str) -> str:
    path = urlparse(url_or_path.strip()).path
    stripped = path.strip("/")
    if stripped == "index.html":
        stripped = ""
    elif stripped.endswith("/index.html"):
        stripped = stripped[: -len("/index.html")]
    return "/" if not stripped else f"/{stripped}"


def _resolve_url_to_html(target: str, html_root: Path) -> Path:
    path = urlparse(target.strip()).path
    rel = path.lstrip("/").removeprefix("./").rstrip("/")
    if not rel:
        return html_root / "index.html"
    if rel.endswith((".html", ".htm")):
        return html_root / rel
    dir_index = html_root / rel / "index.html"
    if dir_index.exists():
        return dir_index
    flat_html = html_root / f"{rel}.html"
    if flat_html.exists():
        return flat_html
    return dir_index


def _build_canonical_index(
    html_root: Path,
) -> tuple[dict[str, Path], dict[str, list[Path]]]:
    by_path: dict[str, Path] = {}
    by_leaf: dict[str, list[Path]] = {}
    for html_file in sorted(html_root.rglob("*.html")):
        href = _extract_canonical_href(html_file)
        if not href:
            continue
        norm = _normalize_url_path(href)
        by_path.setdefault(norm, html_file)
        leaf = norm.rstrip("/").rsplit("/", 1)[-1]
        for suffix in (".html", ".htm"):
            if leaf.endswith(suffix):
                leaf = leaf[: -len(suffix)]
                break
        if not leaf:
            continue
        for key in dict.fromkeys((leaf, _SLUG_DATE_PREFIX.sub("", leaf))):
            if key:
                bucket = by_leaf.setdefault(key, [])
                if html_file not in bucket:
                    bucket.append(html_file)
    return by_path, by_leaf


def load_page_map(path: Path, content_dir: Path | None = None) -> dict[str, str | None]:
    """Load an inputPath -> outputPath JSON sidecar mapping for --from-frontmatter."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as e:
        raise click.BadParameter(f"{path}: invalid JSON page map ({e})") from e
    if not isinstance(raw, dict):
        raise click.BadParameter(f"{path}: page map must be a JSON object of inputPath -> outputPath")

    normalized: dict[str, str | None] = {}
    search_bases = [Path.cwd(), path.parent]
    if content_dir is not None:
        search_bases.extend([content_dir, content_dir.parent])

    for k, v in raw.items():
        if not isinstance(k, str) or not k.strip():
            raise click.BadParameter(f"{path}: page map keys must be non-empty strings")
        if v is None or v is False:
            val: str | None = None
        elif isinstance(v, str):
            stripped = v.strip()
            val = None if stripped.lower() in {"", "false"} else stripped
        else:
            raise click.BadParameter(
                f"{path}: page map value for {k!r} must be a string, false, or null"
            )

        raw_key = k.strip().replace("\\", "/")
        rel_key = raw_key.removeprefix("./")
        normalized[rel_key] = val
        normalized.setdefault(raw_key, val)
        key_path = Path(k.strip())
        if key_path.is_absolute():
            normalized.setdefault(str(key_path.resolve()), val)
        else:
            for base in search_bases:
                candidate = base / key_path
                if candidate.exists():
                    normalized.setdefault(str(candidate.resolve()), val)
                    break
    return normalized


def _lookup_page_map(
    md: Path,
    content_dir: Path,
    page_map: dict[str, str | None],
) -> tuple[bool, str | None]:
    rel_posix = md.relative_to(content_dir).as_posix()
    candidates = [
        str(md.resolve()),
        rel_posix,
        f"{content_dir.name}/{rel_posix}",
        md.as_posix().removeprefix("./"),
    ]
    for key in candidates:
        if key in page_map:
            return True, page_map[key]
    return False, None


def _resolve_page_map_target(target: str, html_root: Path) -> Path:
    resolved_root = str(html_root.resolve())
    raw_root = str(html_root)
    if target.startswith((resolved_root + "/", raw_root + "/")):
        return Path(target)
    candidate = Path(target)
    if candidate.is_absolute() and candidate.is_file():
        return candidate
    rel = target.removeprefix("./")
    rel = rel.removeprefix(f"{html_root.name}/")
    return _resolve_url_to_html(rel, html_root)


def _match_canonical(
    md: Path,
    text: str,
    content_dir: Path,
    by_path: dict[str, Path],
    by_leaf: dict[str, list[Path]],
) -> Path | None:
    rel_dir = md.relative_to(content_dir).parts[:-1]
    prefixes: list[tuple[str, ...]] = []
    if rel_dir and rel_dir[0] == "posts":
        prefixes.extend([("blog", *rel_dir[1:]), rel_dir])
    elif rel_dir:
        prefixes.extend([rel_dir, ("blog", *rel_dir)])
    else:
        prefixes.append(("blog",))

    fm_slug = frontmatter_value(text, "slug")
    slug = _SLUG_DATE_PREFIX.sub("", md.stem)
    leaves = [x for x in dict.fromkeys((fm_slug, slug, md.stem)) if x]

    for prefix in prefixes:
        joined = "/".join(prefix)
        for leaf in leaves:
            for cand in (f"/{joined}/{leaf}", f"/{joined}/{leaf}.html"):
                if cand in by_path:
                    return by_path[cand]

    for leaf in leaves:
        hits = by_leaf.get(leaf, [])
        if len(hits) == 1:
            return hits[0]
    return None


def build_manifest_from_frontmatter(
    content_dir: Path,
    html_root: Path,
    label_field: str,
    page_map: dict[str, str | None] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Map a markdown tree to built pages and return (manifest rows, skipped-with-reason).

    Resolution order per labelled non-template file:
    1. Explicit literal ``permalink`` frontmatter (``false`` skips; templates fall through).
    2. Optional ``page_map`` sidecar (inputPath -> outputPath/URL).
    3. Legacy date-slug convention (``<html_root>/blog|notes/<slug>/index.html``).
    4. Built pages' ``<link rel="canonical">`` URL path under ``html_root``.
    """
    rows: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    canonical_index: tuple[dict[str, Path], dict[str, list[Path]]] | None = None

    def get_canonical_index() -> tuple[dict[str, Path], dict[str, list[Path]]]:
        nonlocal canonical_index
        if canonical_index is None:
            canonical_index = _build_canonical_index(html_root)
        return canonical_index

    for md in sorted(content_dir.rglob("*.md")):
        if any("template" in part.lower() for part in md.parts):
            skipped.append({"path": str(md), "reason": "template path"})
            continue
        text = md.read_text(encoding="utf-8", errors="replace")
        value = frontmatter_value(text, label_field)
        if not value:
            skipped.append({"path": str(md), "reason": f"no {label_field} frontmatter"})
            continue

        permalink = frontmatter_value(text, "permalink")
        if permalink and "{{" not in permalink and "{%" not in permalink:
            if permalink.lower() == "false":
                skipped.append({"path": str(md), "reason": "permalink is false"})
                continue
            html = _resolve_url_to_html(permalink, html_root)
            if not html.exists():
                by_path, _ = get_canonical_index()
                html = by_path.get(_normalize_url_path(permalink), html)
            if not html.exists():
                skipped.append({"path": str(md), "reason": f"no built page at {html} (from permalink)"})
                continue
            rows.append({"path": str(html.resolve()), "label": value})
            continue

        if page_map is not None:
            found_in_map, mapped_target = _lookup_page_map(md, content_dir, page_map)
            if found_in_map:
                if mapped_target is None:
                    skipped.append({"path": str(md), "reason": "unbuilt in page-map"})
                    continue
                html = _resolve_page_map_target(mapped_target, html_root)
                if not html.exists():
                    skipped.append(
                        {"path": str(md), "reason": f"no built page at {html} (from page-map)"}
                    )
                    continue
                rows.append({"path": str(html.resolve()), "label": value})
                continue

        slug = _SLUG_DATE_PREFIX.sub("", md.stem)
        kind = "notes" if "notes" in md.parts else "blog"
        html = html_root / kind / slug / "index.html"
        if html.exists():
            rows.append({"path": str(html.resolve()), "label": value})
            continue

        by_path, by_leaf = get_canonical_index()
        canonical_html = _match_canonical(md, text, content_dir, by_path, by_leaf)
        if canonical_html is not None and canonical_html.exists():
            rows.append({"path": str(canonical_html.resolve()), "label": value})
            continue

        skipped.append({"path": str(md), "reason": f"no built page at {html}"})

    return rows, skipped


def score_rows(
    rows: list[dict[str, str]],
    analyzer: Analyzer,
    config: AppConfig,
) -> tuple[list[DocScore], list[dict[str, str]]]:
    """Score every manifest row; one bad file becomes a skip, not a crash."""
    docs: list[DocScore] = []
    skipped: list[dict[str, str]] = []

    for row in rows:
        try:
            fetch = read_file(Path(row["path"]))
            score_vector = analyzer.run(fetch.text, fetch.word_count, raw_html=fetch.raw_html)
            aggregate = compute_aggregate(
                score_vector,
                config,
                file_path=row["path"],
                word_count=fetch.word_count,
                excluded_quote_words=fetch.excluded_quote_words,
            )
        except Exception as e:  # noqa: BLE001 - a bad corpus entry must not kill the eval
            skipped.append({"path": row["path"], "reason": str(e)})
            continue

        docs.append(
            DocScore(
                path=row["path"],
                label=row["label"],
                word_count=fetch.word_count,
                score=aggregate.aggregate_score,
                aidar_label=aggregate.label,
                categories=score_vector.as_dict(),
                normalized={r.pattern_id: r.normalized_score for r in score_vector.pattern_results},
                raw={r.pattern_id: r.raw_value for r in score_vector.pattern_results},
                pattern_category={r.pattern_id: r.category for r in score_vector.pattern_results},
            )
        )

    return docs, skipped


def evaluate(docs: list[DocScore], positive: set[str], negative: set[str]) -> dict:
    """Build the eval report: label distributions, aggregate/category/per-pattern AUC.

    Positive/negative are sets of corpus labels pooled into the two comparison
    groups; corpus labels outside both groups are reported but excluded from AUC."""
    labels = sorted({d.label for d in docs})
    pos = [d for d in docs if d.label in positive]
    neg = [d for d in docs if d.label in negative]
    categories = sorted({c for d in docs for c in d.categories})

    label_stats: dict[str, dict] = {}
    for label in labels:
        group = [d for d in docs if d.label == label]
        scores = [d.score for d in group]
        label_stats[label] = {
            "count": len(group),
            "median_score": statistics.median(scores),
            "min_score": min(scores),
            "max_score": max(scores),
            "aidar_labels": dict(sorted(Counter(d.aidar_label for d in group).items())),
        }

    pattern_rows: list[dict[str, Any]] = []
    for pid in sorted({pid for d in docs for pid in d.normalized}):
        have = [d for d in docs if pid in d.normalized]
        have_pos = [d for d in have if d.label in positive]
        have_neg = [d for d in have if d.label in negative]
        norm_pos = [d.normalized[pid] for d in have_pos]
        norm_neg = [d.normalized[pid] for d in have_neg]

        pattern_rows.append({
            "pattern_id": pid,
            "category": next(
                (d.pattern_category[pid] for d in have if pid in d.pattern_category), None
            ),
            "auc": _r(auc([d.raw[pid] for d in have_pos], [d.raw[pid] for d in have_neg])),
            "mean_normalized": {
                label: _r(_mean([d.normalized[pid] for d in have if d.label == label]))
                for label in labels
            },
            "fire_rate": {
                label: _r(_fire_rate([d.normalized[pid] for d in have if d.label == label]))
                for label in labels
            },
            "mean_normalized_group": {
                "positive": _r(_mean(norm_pos)),
                "negative": _r(_mean(norm_neg)),
            },
            "fire_rate_group": {
                "positive": _r(_fire_rate(norm_pos)),
                "negative": _r(_fire_rate(norm_neg)),
            },
        })
    pattern_rows.sort(key=lambda row: (row["auc"] is None, -(row["auc"] or 0.0)))

    return {
        "corpus": {
            "groups": {"positive": sorted(positive), "negative": sorted(negative)},
            "label_counts": {label: label_stats[label]["count"] for label in labels},
            "scored": len(docs),
        },
        "labels": label_stats,
        "aggregate_auc": _r(auc([d.score for d in pos], [d.score for d in neg])),
        "category_auc": {
            c: _r(auc([d.categories[c] for d in pos], [d.categories[c] for d in neg]))
            for c in categories
        },
        "patterns": pattern_rows,
    }


def render_terminal(report: dict) -> None:
    corpus = report["corpus"]
    skipped = corpus.get("skipped_details") or []
    click.echo(
        f"aidar eval — scored {corpus['scored']} docs, skipped {len(skipped)}"
        f" ({corpus.get('source', 'manifest')})"
    )
    click.echo(
        "groups: positive=[" + ",".join(corpus["groups"]["positive"])
        + "]  negative=[" + ",".join(corpus["groups"]["negative"]) + "]"
    )
    click.echo("")
    click.echo("per-label aggregate score distribution:")
    for label, stats in report["labels"].items():
        aidar_counts = " ".join(f"{k}={v}" for k, v in stats["aidar_labels"].items())
        click.echo(
            f"  {label:14} n={stats['count']:<3} median {stats['median_score']:>5.1f}"
            f"  range {stats['min_score']}-{stats['max_score']}  {aidar_counts}"
        )
    click.echo("")
    click.echo(f"aggregate AUC (P[positive > negative]): {_fmt(report['aggregate_auc'])}")
    click.echo(
        "category AUC: "
        + " ".join(f"{c}={_fmt(v)}" for c, v in report["category_auc"].items())
    )
    click.echo("")
    click.echo("per-pattern: AUC | fire rate per label")
    for row in report["patterns"]:
        fires = " ".join(
            f"{label}={_fmt(rate, '.0%')}"
            for label, rate in row["fire_rate"].items()
            if rate is not None
        )
        click.echo(f"  {row['pattern_id']:32} {_fmt(row['auc'])} | {fires}")


@aidar.command(name="eval")
@click.option(
    "--manifest", "manifest_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="CSV or JSONL manifest with 'path' and 'label' columns; paths resolve relative to cwd.",
)
@click.option(
    "--from-frontmatter", "frontmatter_dir",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Build the manifest from a markdown tree instead: read --label-field from each *.md "
    "and score its built page under --html-root.",
)
@click.option(
    "--label-field", default="authored_by", show_default=True,
    help="Frontmatter field that carries the corpus label (with --from-frontmatter).",
)
@click.option(
    "--html-root",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="Root of built pages (e.g. _site). Required with --from-frontmatter.",
)
@click.option(
    "--page-map", "page_map_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Optional JSON sidecar mapping inputPath -> outputPath/URL for --from-frontmatter "
    "(checked after explicit permalink frontmatter and before date-slug / canonical fallbacks).",
)
@click.option(
    "--positive", default="ai-assisted,ai-generated", show_default=True,
    help="Comma-separated corpus labels pooled as the positive (AI) group.",
)
@click.option(
    "--negative", default="human", show_default=True,
    help="Comma-separated corpus labels pooled as the negative (human) group.",
)
@click.option(
    "--write-manifest", type=click.Path(dir_okay=False, path_type=Path), default=None,
    help="Save the resolved manifest as path,label CSV before scoring.",
)
@click.option(
    "--assert-max-score", type=click.IntRange(0, 100), default=None, metavar="N",
    help="Regression gate: exit 1 if any negative-group doc scores above N "
    "(guard a known-human corpus in CI).",
)
@click.option(
    "--output", "output_override", type=click.Choice(["terminal", "json"]), default=None,
    help="Output format (overrides the global --output).",
)
@click.pass_context
def eval_command(
    ctx: click.Context,
    manifest_path: Path | None,
    frontmatter_dir: Path | None,
    label_field: str,
    html_root: Path | None,
    page_map_path: Path | None,
    positive: str,
    negative: str,
    write_manifest: Path | None,
    assert_max_score: int | None,
    output_override: str | None,
) -> None:
    """Score a labelled corpus and report how well each pattern separates labels.

    Documents come from --manifest (CSV/JSONL with path,label) or, via
    --from-frontmatter DIR, from a markdown tree whose built pages live under
    --html-root (resolved via: explicit permalink frontmatter, optional
    --page-map JSON, date-slug <html-root>/blog|notes/<slug>/index.html, then
    <link rel="canonical"> fallback). Reports per-label score distributions,
    aggregate AUC, per-category AUC, and per-pattern AUC plus fire rate per
    label between the --positive and --negative groups.
    """
    output_format = output_override or ctx.obj["output"]
    analyzer = ctx.obj["analyzer"]
    config = ctx.obj["config"]

    positive_set = {part.strip() for part in positive.split(",") if part.strip()}
    negative_set = {part.strip() for part in negative.split(",") if part.strip()}
    if not positive_set or not negative_set:
        raise click.BadParameter("--positive and --negative each need at least one label")
    overlap = positive_set & negative_set
    if overlap:
        raise click.BadParameter(f"labels cannot be both positive and negative: {sorted(overlap)}")

    if (manifest_path is None) == (frontmatter_dir is None):
        raise click.UsageError("pass exactly one of --manifest FILE or --from-frontmatter DIR")
    if frontmatter_dir is not None and html_root is None:
        raise click.UsageError("--from-frontmatter needs --html-root DIR (root of built pages)")
    if page_map_path is not None and frontmatter_dir is None:
        raise click.UsageError("--page-map requires --from-frontmatter")

    build_skipped: list[dict[str, str]] = []
    if manifest_path is not None:
        rows = parse_manifest(manifest_path)
        source = str(manifest_path)
    else:
        assert frontmatter_dir is not None and html_root is not None
        page_map = load_page_map(page_map_path, frontmatter_dir) if page_map_path else None
        rows, build_skipped = build_manifest_from_frontmatter(
            frontmatter_dir, html_root, label_field, page_map=page_map
        )
        source = f"frontmatter:{frontmatter_dir}"

    if write_manifest is not None:
        write_manifest_csv(rows, write_manifest)

    docs, score_skipped = score_rows(rows, analyzer, config)
    skipped = build_skipped + score_skipped

    if not docs:
        click.echo("aidar eval: no documents scored — nothing to report", err=True)
        raise SystemExit(1)

    report = evaluate(docs, positive_set, negative_set)
    report["corpus"]["source"] = source
    report["corpus"]["skipped"] = len(skipped)
    report["corpus"]["skipped_details"] = skipped

    violations: list[DocScore] = []
    if assert_max_score is not None:
        violations = [d for d in docs if d.label in negative_set and d.score > assert_max_score]
        report["regression"] = {
            "assert_max_score": assert_max_score,
            "negative_labels": sorted(negative_set),
            "passed": not violations,
            "violations": [
                {"path": d.path, "label": d.label, "score": d.score} for d in violations
            ],
        }

    if output_format == "json":
        click.echo(json.dumps(report, indent=2))
    else:
        render_terminal(report)

    if assert_max_score is not None:
        if violations:
            click.echo(
                f"regression FAILED: {len(violations)} negative-group doc(s) above {assert_max_score}",
                err=True,
            )
            for v in violations:
                click.echo(f"  {v.path}  label={v.label}  score={v.score}", err=True)
            raise SystemExit(1)
        worst = max(d.score for d in docs if d.label in negative_set)
        click.echo(f"regression PASSED: worst negative-group score {worst} <= {assert_max_score}", err=True)
