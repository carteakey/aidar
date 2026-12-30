from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from aidar.core.discovery import DiscoveryResult
from aidar.core.fetcher import FetchResult
from aidar.db.database import get_connection
from aidar.models.config import AppConfig, WeightConfig
from web import main as web_main


def test_domain_share_link_uses_public_site_url() -> None:
    template = Path("web/templates/domain.html").read_text()

    assert "https%3A%2F%2Faidar.lol%2Fdomain%2F" in template
    assert "airdar.lol" not in template


def test_normalize_submitted_domain_keeps_host_intact() -> None:
    assert web_main._normalize_submitted_domain("https://theverge.com") == "theverge.com"
    assert web_main._normalize_submitted_domain("http://huggingface.co") == "huggingface.co"
    assert web_main._normalize_submitted_domain("example.com/path") == "example.com"


def test_web_background_scan_passes_raw_html(monkeypatch, tmp_path) -> None:
    seen: dict[str, str | None] = {}

    class FakeAnalyzer:
        def run(self, text: str, word_count: int, raw_html: str | None = None):
            seen["raw_html"] = raw_html
            from aidar.models.result import ScoreVector

            return ScoreVector()

    config = AppConfig(patterns_dir=str(tmp_path), weights=WeightConfig())
    monkeypatch.setattr(web_main, "_get_analyzer", lambda: (FakeAnalyzer(), config))
    monkeypatch.setattr(web_main, "get_conn", lambda: object())
    monkeypatch.setattr("aidar.db.queries.url_already_scanned", lambda conn, url: False)
    monkeypatch.setattr("aidar.db.queries.store_result", lambda conn, result: None)

    async def fake_fetch_url_async(url: str, client: object) -> FetchResult:
        return FetchResult(
            text="hello world " * 150,
            word_count=300,
            raw_html="<html><strong>Example</strong></html>",
        )

    monkeypatch.setattr("aidar.core.fetcher.fetch_url_async", fake_fetch_url_async)
    monkeypatch.setattr(
        "aidar.core.discovery.discover_urls",
        lambda *args, **kwargs: DiscoveryResult(
            target="example.com",
            base_url="https://example.com",
            path_prefix="",
            urls=["https://example.com/post"],
            source="sitemap",
        ),
    )

    web_main._scan_status.clear()
    web_main._scan_summaries.clear()
    asyncio.run(web_main._run_domain_scan("example.com", limit=1))

    assert seen["raw_html"] == "<html><strong>Example</strong></html>"
    assert web_main._scan_summaries["example.com"]["saved"] == 1


def test_read_only_mode_rejects_mutations(monkeypatch) -> None:
    monkeypatch.setenv("AIDAR_READ_ONLY", "true")
    assert web_main._read_only() is True

    async def run() -> None:
        with pytest.raises(web_main.HTTPException) as exc:
            await web_main.submit_site(object(), object())
        assert exc.value.status_code == 403
        with pytest.raises(web_main.HTTPException) as delete_exc:
            await web_main.admin_delete_domain(object())
        assert delete_exc.value.status_code == 403

    asyncio.run(run())


def test_score_band_matches_label_thresholds() -> None:
    # Colour bands must agree with the scorer's labels (0-15 human, 30+ AI).
    assert web_main.score_band(0) == "human"
    assert web_main.score_band(15) == "human"
    assert web_main.score_band(16) == "mixed"
    assert web_main.score_band(29) == "mixed"
    assert web_main.score_band(30) == "ai"
    assert web_main.score_band(None) == "human"
    assert web_main.norm_band(0.2) == "human"
    assert web_main.norm_band(0.5) == "mixed"
    assert web_main.norm_band(0.9) == "ai"


def test_trend_chart_geometry_and_drift() -> None:
    trend = [
        {"published_date": f"2026-0{m}-01", "score": s, "url": f"https://x.test/{m}", "title": "t"}
        for m, s in zip(range(1, 9), [5, 6, 5, 7, 20, 22, 25, 24], strict=True)
    ]
    chart = web_main._trend_chart(trend)
    assert chart is not None
    assert chart["count"] == 8
    assert chart["first"] == "2026-01" and chart["last"] == "2026-08"
    assert chart["drift"] > 10  # newer half scores higher
    assert chart["ai_y"] < chart["human_y"]  # 30 sits above 15 on screen
    assert web_main._trend_chart(trend[:1]) is None


def test_sources_manifest_loads_and_links_patterns() -> None:
    sources = web_main.load_sources()
    ids = {s["id"] for s in sources}
    assert "wikipedia-signs-of-ai-writing" in ids
    assert any(s["id"] == "tropes-fyi" for s in web_main._pattern_sources("tricolon_abuse"))


def test_pages_render_on_empty_database(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(web_main, "DB_PATH", str(tmp_path / "empty.db"))
    client = TestClient(web_main.app)
    for path in ["/", "/patterns", "/patterns/em_dash_overuse", "/sources", "/about", "/healthz"]:
        response = client.get(path)
        assert response.status_code == 200, path
    assert client.get("/domain/never-read.example").status_code == 404
    assert client.get("/patterns/no_such_pattern").status_code == 404
    empty = client.post("/submit", data={"domain": "  "})
    assert empty.status_code == 400
    assert "Enter a domain" in empty.text


@pytest.fixture()
def populated_client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_aidar.db"
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO scans
            (url, domain, file_path, word_count, score, label, score_json,
             scanned_at, published_date, title, excluded_quote_words)
        VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "https://example.com/post-1",
            "example.com",
            450,
            42,
            "LIKELY AI",
            json.dumps(
                {
                    "phrases": 0.3,
                    "punctuation": 0.5,
                    "structure": 0.2,
                    "vocabulary": 0.4,
                    "tropes": 0.6,
                    "emoji": 0.0,
                }
            ),
            datetime(2026, 3, 13, 17, 0, 0, tzinfo=UTC).isoformat(),
            "2026-03-10",
            "Test Post",
            37,
        ),
    )
    scan_id = conn.execute("SELECT id FROM scans").fetchone()[0]
    conn.execute(
        """
        INSERT INTO pattern_scores
            (scan_id, pattern_id, category, raw_value, norm_score, pattern_version, pattern_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (scan_id, "em_dash_overuse", "punctuation", 5.0, 0.5, 1, "abc123"),
    )
    conn.commit()
    conn.close()

    web_main._scan_status.clear()
    web_main._scan_summaries.clear()
    web_main._scan_last_completed.clear()
    monkeypatch.setattr(web_main, "DB_PATH", str(db_path))
    return TestClient(web_main.app)


def test_populated_routes_render(populated_client):
    r_index = populated_client.get("/")
    assert r_index.status_code == 200
    assert "example.com" in r_index.text

    r_domain = populated_client.get("/domain/example.com")
    assert r_domain.status_code == 200
    assert "example.com" in r_domain.text
    assert "42" in r_domain.text
    assert "37" in r_domain.text

    assert populated_client.get("/patterns").status_code == 200
    assert populated_client.get("/patterns/em_dash_overuse").status_code == 200
    assert populated_client.get("/sources").status_code == 200
    assert populated_client.get("/about").status_code == 200
    assert populated_client.get("/api/leaderboard").status_code == 200
    assert populated_client.get("/api/domain/example.com").status_code == 200
    assert populated_client.get("/api/docs").status_code == 200
    assert populated_client.get("/feed.xml").status_code == 200
    assert populated_client.get("/badge/example.com").status_code == 200
    assert populated_client.get("/og/example.com").status_code == 200
    assert 'class="date quiet small hide-sm"' in r_domain.text
    assert 'class="date quiet small hide-sm"' in r_index.text
    assert "Re-read site" in r_domain.text
    assert 'command="--copy"' in r_domain.text
    assert '<meta name="color-scheme" content="light dark">' in r_index.text
    assert 'id="theme-toggle"' in r_index.text
    assert 'id="leaderboard-filter"' in r_index.text
    assert 'command="--sort"' in r_index.text
    assert 'data-type="text" aria-sort="ascending"' in r_index.text
    assert 'class="stamp band-' in r_domain.text


def test_paste_page_and_analyze_text_api(populated_client):
    assert populated_client.get("/paste").status_code == 200

    short = populated_client.post("/api/analyze-text", json={"text": "too short"})
    assert short.status_code == 400

    res = populated_client.post("/api/analyze-text", json={"text": web_main.SAMPLE_DRAFT})
    assert res.status_code == 200
    payload = res.json()
    assert payload["score"] > 0
    assert payload["word_count"] > 40
    assert payload["firing_patterns"]
    assert payload["highlights"]
    assert payload["highlights"][0]["num"] == 1


def test_compare_page_renders_pair_and_deltas(tmp_path, monkeypatch):
    db_path = tmp_path / "compare_test.db"
    conn = get_connection(db_path)
    now = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC).isoformat()
    for url, domain, score, label, vec in [
        ("https://alpha.example/1", "alpha.example", 8, "LIKELY HUMAN", {"tropes": 0.05, "phrases": 0.1}),
        ("https://beta.example/1", "beta.example", 34, "LIKELY AI", {"tropes": 0.65, "phrases": 0.4}),
    ]:
        conn.execute(
            """
            INSERT INTO scans
                (url, domain, file_path, word_count, score, label, score_json,
                 scanned_at, published_date, title, excluded_quote_words)
            VALUES (?, ?, NULL, 500, ?, ?, ?, ?, '2026-12-01', 'Post', 0)
            """,
            (url, domain, score, label, json.dumps(vec), now),
        )
    conn.commit()
    conn.close()

    monkeypatch.setattr(web_main, "DB_PATH", str(db_path))
    client = TestClient(web_main.app)

    assert client.get("/compare").status_code == 200
    r = client.get("/compare?a=alpha.example&b=beta.example")
    assert r.status_code == 200
    assert "alpha.example" in r.text
    assert "beta.example" in r.text
    assert "26 pts louder" in r.text
    assert "Signal family breakdown" in r.text


def test_www_domain_fallback_redirects_and_resolves_api(tmp_path, monkeypatch):
    db_path = tmp_path / "www_test.db"
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO scans
            (url, domain, file_path, word_count, score, label, score_json,
             scanned_at, published_date, title, excluded_quote_words)
        VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "https://www.example.org/article",
            "www.example.org",
            500,
            12,
            "LIKELY HUMAN",
            json.dumps({"phrases": 0.1}),
            datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC).isoformat(),
            "2026-12-01",
            "Article",
            0,
        ),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(web_main, "DB_PATH", str(db_path))
    client = TestClient(web_main.app, follow_redirects=False)

    r_html = client.get("/domain/example.org")
    assert r_html.status_code == 302
    assert r_html.headers["location"] == "/domain/www.example.org"

    r_api = client.get("/api/domain/example.org")
    assert r_api.status_code == 200
    assert r_api.json()["stats"]["domain"] == "www.example.org"


def test_web_scan_rescans_stale_urls(tmp_path, monkeypatch):
    db_path = tmp_path / "stale_test.db"
    conn = get_connection(db_path)
    conn.execute(
        """
        INSERT INTO scans
            (url, domain, file_path, word_count, score, label, score_json,
             scanned_at, published_date, title, excluded_quote_words)
        VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "https://stale.example/old-post",
            "stale.example",
            400,
            25,
            "UNCERTAIN",
            json.dumps({}),
            datetime(2026, 6, 1, 0, 0, 0, tzinfo=UTC).isoformat(),
            "2026-06-01",
            "Old Post",
            None,
        ),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(web_main, "DB_PATH", str(db_path))

    seen_urls: list[str] = []

    async def fake_fetch(url: str, client: object) -> FetchResult:
        seen_urls.append(url)
        return FetchResult(
            text="clean human prose " * 180,
            word_count=540,
            raw_html="<html><p>clean human prose</p></html>",
            excluded_quote_words=12,
        )

    monkeypatch.setattr("aidar.core.fetcher.fetch_url_async", fake_fetch)
    monkeypatch.setattr(
        "aidar.core.discovery.discover_urls",
        lambda *args, **kwargs: DiscoveryResult(
            target="stale.example",
            base_url="https://stale.example",
            path_prefix="",
            urls=[],
            excluded_count=1,
            source="sitemap",
        ),
    )

    web_main._scan_status.clear()
    web_main._scan_summaries.clear()
    web_main._scan_last_completed.clear()
    asyncio.run(web_main._run_domain_scan("stale.example", limit=10))

    assert seen_urls == ["https://stale.example/old-post"]
    assert web_main._scan_status["stale.example"] == "done"
    conn = get_connection(db_path)
    row = conn.execute(
        "SELECT excluded_quote_words FROM scans WHERE url = ?",
        ("https://stale.example/old-post",),
    ).fetchone()
    conn.close()
    assert row["excluded_quote_words"] == 12


def _seed(db_path, domain: str) -> None:
    from aidar.db.queries import store_result
    from aidar.models.result import AggregateResult, ScoreVector

    conn = get_connection(str(db_path))
    store_result(
        conn,
        AggregateResult(
            url=f"https://{domain}/post",
            file_path=None,
            word_count=500,
            score_vector=ScoreVector(),
            aggregate_score=40,
            label="LIKELY AI",
        ),
    )
    conn.close()


def test_excluded_domains_hidden_and_caveat_shown(monkeypatch, tmp_path) -> None:
    db = tmp_path / "t.db"
    for dom in ("keep.example", "gone.example", "blog.gone.example"):
        _seed(db, dom)
    exclude = tmp_path / "domain_exclude.txt"
    exclude.write_text("# opt-outs\ngone.example  # asked nicely\n")
    monkeypatch.setattr(web_main, "DB_PATH", str(db))
    monkeypatch.setenv("AIDAR_EXCLUDE_FILE", str(exclude))
    web_main._exclude_cache = None
    client = TestClient(web_main.app)

    home = client.get("/")
    assert "keep.example" in home.text
    assert "gone.example" not in home.text
    assert "Style signals, not proof of authorship" in home.text

    api = client.get("/api/leaderboard").json()
    assert [i["domain"] for i in api["items"]] == ["keep.example"]
    assert api["total"] == 1

    assert client.get("/domain/gone.example").status_code == 404
    assert client.get("/domain/blog.gone.example").status_code == 404
    assert client.get("/api/domain/gone.example").status_code == 404
    assert client.get("/domain/keep.example").status_code == 200
    assert "gone.example" not in client.get("/feed.xml").text
    web_main._exclude_cache = None


def test_about_documents_methodology_and_opt_out() -> None:
    client = TestClient(web_main.app)
    body = client.get("/about").text
    assert 'id="methodology"' in body
    assert "robots.txt" in body
    assert "template=opt-out.yml" in body
    assert "issues/4" in body
    assert client.get("/methodology", follow_redirects=False).status_code == 301


def test_exclusion_parsing_and_parent_match() -> None:
    from aidar.core.exclusions import is_excluded, parse_exclude_lines

    ex = parse_exclude_lines(["# c", "", "WWW.Foo.com  # why", "https://bar.org/x"])
    assert ex == {"foo.com", "bar.org"}
    assert is_excluded("blog.foo.com", ex)
    assert is_excluded("www.bar.org", ex)
    assert not is_excluded("notfoo.com", ex)


def test_submissions_are_recorded_for_visitors_only(populated_client, monkeypatch):
    async def no_scan(domain: str) -> None:
        pass

    monkeypatch.setattr(web_main, "_run_domain_scan", no_scan)
    monkeypatch.setattr(web_main, "ADMIN_KEY", "secret")
    monkeypatch.setattr(web_main, "_domain_excluded", lambda d: d == "optedout.example")

    def submit(domain: str, **headers: str) -> None:
        populated_client.post(
            "/submit", data={"domain": domain}, headers=headers, follow_redirects=False
        )

    submit("https://someone:hunter2@First.example/post")
    submit("example.com")
    submit("example.com")
    submit("optedout.example")
    submit("ours.example", **{"User-Agent": "aidar-refresh/1.0"})

    conn = get_connection(web_main.DB_PATH)
    rows = [row["domain"] for row in conn.execute("SELECT domain FROM submissions ORDER BY id")]
    assert rows == ["first.example", "example.com", "example.com"]

    page = populated_client.post("/admin/submissions", data={"admin_key": "secret"})
    assert page.status_code == 200
    assert page.text.index("example.com") < page.text.index("first.example")
    assert page.headers["cache-control"] == "no-store"


def test_submissions_page_needs_the_admin_key(populated_client, monkeypatch):
    form = populated_client.get("/admin/submissions")
    assert form.status_code == 200
    assert "admin_key" in form.text

    monkeypatch.setattr(web_main, "ADMIN_KEY", "")
    assert populated_client.post("/admin/submissions", data={"admin_key": ""}).status_code == 403
    monkeypatch.setattr(web_main, "ADMIN_KEY", "secret")
    assert populated_client.post("/admin/submissions", data={"admin_key": "no"}).status_code == 403


def test_search_engines_can_find_every_page(populated_client, monkeypatch):
    assert "Sitemap: https://aidar.lol/sitemap.xml" in populated_client.get("/robots.txt").text

    sitemap = populated_client.get("/sitemap.xml")
    root = ElementTree.fromstring(sitemap.content)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = {e.findtext("s:loc", None, ns): e.findtext("s:lastmod", None, ns) for e in root}
    assert urls["https://aidar.lol/domain/example.com"] == "2026-03-13"
    for url in urls:
        assert populated_client.get(url.removeprefix("https://aidar.lol")).status_code == 200, url

    monkeypatch.setattr(web_main, "_domain_excluded", lambda d: True)
    assert "example.com" not in populated_client.get("/sitemap.xml").text


def test_pages_name_their_main_address(populated_client):
    def canonical(path: str) -> str:
        return re.search(r'rel="canonical" href="([^"]+)"', populated_client.get(path).text)[1]

    assert canonical("/") == "https://aidar.lol/"
    assert canonical("/?q=x&page=2") == "https://aidar.lol/?page=2"
    assert canonical("/domain/example.com?sort=lowest") == "https://aidar.lol/domain/example.com"
    assert canonical("/patterns/em_dash_overuse") == "https://aidar.lol/patterns/em_dash_overuse"
    assert "example.com scores 42/100" in populated_client.get("/domain/example.com").text
    assert 'content="noindex"' in populated_client.get("/admin/submissions").text
    assert 'content="noindex"' not in populated_client.get("/domain/example.com").text
