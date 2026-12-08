from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

from aidar.core.analyzer import Analyzer
from aidar.core.fetcher import _extract, strip_quote_elements
from aidar.core.scorer import compute_aggregate
from aidar.db.database import get_connection
from aidar.db.queries import get_domain_scans, get_domain_stats, store_result
from aidar.models.config import AppConfig
from aidar.models.result import AggregateResult, PatternResult, ScoreVector
from aidar.patterns.loader import load_patterns, load_weight_config
from aidar.patterns.registry import PatternRegistry

PATTERNS_DIR = Path(__file__).resolve().parents[1] / "patterns"

BASE_ARTICLE_HTML = """<html><body><article>
<h1>Field Notes on Local Builds</h1>
<p>Building small tools by hand takes patience, and most of the work happens in plain scripts
that stay easy to inspect later. We ran three benchmarks on Tuesday morning and recorded every
latency spike in a notebook.</p>
<h2>Measurement Setup</h2>
<p>Each script ran ten times against a cold cache. When something broke, we read the trace and
fixed the offending loop instead of rewriting the whole harness from scratch.</p>
<ul>
  <li>Cold start took 140ms on average.</li>
  <li>Warm runs dropped below 22ms across every test case.</li>
</ul>
<pre><code>def bench():
    return "code stays untouched"
</code></pre>
<p>After reviewing the logs, we read <cite>Systems Performance</cite> and deleted four hundred
lines of dead code before lunch.</p>
</article></body></html>"""

QUOTED_ARTICLE_HTML = """<html><body><article>
<h1>Field Notes on Local Builds</h1>
<p>Building small tools by hand takes patience, and most of the work happens in plain scripts
that stay easy to inspect later. We ran three benchmarks on Tuesday morning and recorded every
latency spike in a notebook.</p>
<blockquote>
  <h3>Key Takeaways</h3>
  <p>In today's rapidly evolving landscape — a true testament to innovation — it is crucial to
  delve into the intricate tapestry of holistic synergy. Moreover, furthermore, let's explore
  why this matters! <cite>Model Output</cite></p>
  <ul>
    <li><strong>Seamless Integration:</strong> Leverage cutting-edge paradigms to unlock
    transformative outcomes.</li>
    <li><strong>Robust Scalability:</strong> Foster comprehensive alignment across multifaceted
    ecosystems.</li>
  </ul>
  <p>In conclusion, this game-changing paradigm shift underscores the importance of meticulous
  orchestration — not merely an upgrade, but a revolution.</p>
</blockquote>
<h2>Measurement Setup</h2>
<p>Each script ran ten times against a cold cache. When something broke, we read the trace and
fixed the offending loop instead of rewriting the whole harness from scratch.</p>
<ul>
  <li>Cold start took 140ms on average.</li>
  <li>Warm runs dropped below 22ms across every test case.</li>
</ul>
<pre><code>def bench():
    return "code stays untouched"
</code></pre>
<p>After reviewing the logs, we read <cite>Systems Performance</cite> and deleted four hundred
lines of dead code before lunch.</p>
</article></body></html>"""


def test_strip_quote_elements_counts_and_cleans() -> None:
    html = (
        "<html><body><article>"
        "<p>Intro <q>two words</q> middle.</p>"
        "<blockquote><p>Three quoted words</p>"
        "<blockquote><p>nested two</p></blockquote></blockquote>"
        "<p>Word<q>adjacent quote</q>next</p>"
        "</article></body></html>"
    )
    cleaned, excluded = strip_quote_elements(html)
    # 2 ("two words") + 3 ("Three quoted words") + 2 ("nested two") + 2 ("adjacent quote")
    assert excluded == 9
    assert "two words" not in cleaned
    assert "Three quoted words" not in cleaned
    assert "nested two" not in cleaned
    assert "adjacent quote" not in cleaned
    assert "Word next" in cleaned


def test_strip_quote_elements_keeps_cite_and_pre_outside_quotes() -> None:
    html = (
        "<article>"
        "<p>Read <cite>Real Book</cite> today.</p>"
        "<pre><code>x = 1  # keep code</code></pre>"
        "<blockquote><p>Drop this <cite>Quote Attribution</cite></p></blockquote>"
        "</article>"
    )
    cleaned, excluded = strip_quote_elements(html)
    assert excluded == 4
    assert "<cite>Real Book</cite>" in cleaned
    assert "<pre><code>x = 1  # keep code</code></pre>" in cleaned
    assert "Quote Attribution" not in cleaned


def test_strip_quote_elements_ignores_script_and_template() -> None:
    html = (
        "<html><body>"
        '<script>const x = "<blockquote>ignored</blockquote>";</script>'
        "<template><blockquote>also ignored</blockquote></template>"
        "<p>Plain body text.</p>"
        "</body></html>"
    )
    cleaned, excluded = strip_quote_elements(html)
    assert excluded == 0
    assert cleaned == html


def test_fixture_with_llm_blockquote_scores_identically() -> None:
    patterns = load_patterns(PATTERNS_DIR)
    weights = load_weight_config(PATTERNS_DIR)
    registry = PatternRegistry(patterns)
    analyzer = Analyzer(registry)
    config = AppConfig(patterns_dir=str(PATTERNS_DIR), weights=weights)

    base_fetch = _extract(BASE_ARTICLE_HTML)
    quoted_fetch = _extract(QUOTED_ARTICLE_HTML)
    assert base_fetch is not None and quoted_fetch is not None

    assert base_fetch.excluded_quote_words == 0
    assert quoted_fetch.excluded_quote_words > 40
    assert quoted_fetch.text == base_fetch.text
    assert quoted_fetch.word_count == base_fetch.word_count

    base_sv = analyzer.run(base_fetch.text, base_fetch.word_count, raw_html=base_fetch.raw_html)
    quoted_sv = analyzer.run(
        quoted_fetch.text, quoted_fetch.word_count, raw_html=quoted_fetch.raw_html
    )

    base_agg = compute_aggregate(
        base_sv,
        config,
        word_count=base_fetch.word_count,
        excluded_quote_words=base_fetch.excluded_quote_words,
    )
    quoted_agg = compute_aggregate(
        quoted_sv,
        config,
        word_count=quoted_fetch.word_count,
        excluded_quote_words=quoted_fetch.excluded_quote_words,
    )

    assert quoted_agg.aggregate_score == base_agg.aggregate_score
    assert quoted_agg.score_vector.as_dict() == base_agg.score_vector.as_dict()
    assert [
        (r.pattern_id, r.raw_value, r.normalized_score)
        for r in quoted_agg.score_vector.pattern_results
    ] == [
        (r.pattern_id, r.raw_value, r.normalized_score)
        for r in base_agg.score_vector.pattern_results
    ]


def test_html_regex_detector_strips_quotes_on_direct_call() -> None:
    registry = PatternRegistry(load_patterns(PATTERNS_DIR))
    headers_det = registry.get_detector("ai_section_headers")
    bullets_det = registry.get_detector("bold_first_bullets")

    html = (
        "<article>"
        "<h2>Plain Setup</h2>"
        "<p>Simple prose here.</p>"
        "<blockquote>"
        "<h3>Key Takeaways</h3>"
        "<ul><li><strong>First:</strong> inside quote</li></ul>"
        "</blockquote>"
        "</article>"
    )
    assert headers_det.detect("Plain Setup\nSimple prose here.", 5, raw_html=html).raw_value == 0.0
    assert bullets_det.detect("Plain Setup\nSimple prose here.", 5, raw_html=html).raw_value == 0.0


def test_migration_adds_excluded_quote_words_and_preserves_old_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    raw_conn = sqlite3.connect(db_path)
    raw_conn.executescript(
        """
        CREATE TABLE scans (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            url             TEXT,
            domain          TEXT,
            file_path       TEXT,
            word_count      INTEGER,
            score           INTEGER,
            label           TEXT,
            score_json      TEXT,
            scanned_at      TEXT,
            published_date  TEXT,
            title           TEXT,
            UNIQUE(url)
        );
        CREATE TABLE pattern_scores (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_id         INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
            pattern_id      TEXT NOT NULL,
            category        TEXT NOT NULL,
            raw_value       REAL,
            norm_score      REAL,
            pattern_version INTEGER NOT NULL DEFAULT 1,
            pattern_hash    TEXT
        );
        INSERT INTO scans (url, domain, word_count, score, label, score_json, scanned_at)
        VALUES (
            'https://example.com/old', 'example.com', 300, 12,
            'LIKELY HUMAN', '{}', '2026-01-01T00:00:00'
        );
        """
    )
    raw_conn.commit()
    raw_conn.close()

    conn = get_connection(db_path)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(scans)").fetchall()}
    assert "excluded_quote_words" in cols

    stats_before = get_domain_stats(conn, "example.com")
    assert stats_before["scans"] == 1
    assert stats_before["excluded_quote_words"] == 0

    new_result = AggregateResult(
        url="https://example.com/new",
        file_path=None,
        word_count=250,
        score_vector=ScoreVector(
            pattern_results=[
                PatternResult(
                    pattern_id="em_dash_overuse",
                    category="punctuation",
                    raw_value=0.0,
                    normalized_score=0.0,
                    weight=0.7,
                    label="0.0 per 1000 words",
                )
            ]
        ),
        aggregate_score=8,
        label="LIKELY HUMAN",
        excluded_quote_words=42,
    )
    store_result(conn, new_result)

    stats_after = get_domain_stats(conn, "example.com")
    assert stats_after["scans"] == 2
    assert stats_after["excluded_quote_words"] == 42

    scans = {s["url"]: s for s in get_domain_scans(conn, "example.com")}
    assert scans["https://example.com/old"]["excluded_quote_words"] is None
    assert scans["https://example.com/new"]["excluded_quote_words"] == 42


def test_web_domain_view_shows_excluded_quote_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        monkeypatch.syspath_prepend(repo_root)

    import web.main as web_main

    db_path = tmp_path / "web.db"
    conn = get_connection(db_path)
    store_result(
        conn,
        AggregateResult(
            url="https://quotes.example/post-1",
            file_path=None,
            word_count=400,
            score_vector=ScoreVector(),
            aggregate_score=10,
            label="LIKELY HUMAN",
            excluded_quote_words=57,
        ),
    )
    store_result(
        conn,
        AggregateResult(
            url="https://quotes.example/post-2",
            file_path=None,
            word_count=320,
            score_vector=ScoreVector(),
            aggregate_score=14,
            label="LIKELY HUMAN",
            excluded_quote_words=13,
        ),
    )
    conn.close()

    monkeypatch.setattr(web_main, "DB_PATH", str(db_path))
    client = TestClient(web_main.app)

    resp = client.get("/domain/quotes.example")
    assert resp.status_code == 200
    assert "quoted excluded" in resp.text
    assert ">70<" in resp.text  # summed on domain view
    assert ">57<" in resp.text  # shown on page row
    assert ">13<" in resp.text

    api_resp = client.get("/api/domain/quotes.example")
    assert api_resp.status_code == 200
    payload = api_resp.json()
    assert payload["stats"]["excluded_quote_words"] == 70
    assert {s["url"]: s["excluded_quote_words"] for s in payload["scans"]} == {
        "https://quotes.example/post-1": 57,
        "https://quotes.example/post-2": 13,
    }
