from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from aidar.core.fetcher import FetchResult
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
        lambda base_url: (["https://example.com/post"], "sitemap"),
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
    from fastapi.testclient import TestClient

    monkeypatch.setattr(web_main, "DB_PATH", str(tmp_path / "empty.db"))
    client = TestClient(web_main.app)
    for path in ["/", "/patterns", "/patterns/em_dash_overuse", "/sources", "/about"]:
        response = client.get(path)
        assert response.status_code == 200, path
    assert client.get("/domain/never-read.example").status_code == 404
    assert client.get("/patterns/no_such_pattern").status_code == 404
    empty = client.post("/submit", data={"domain": "  "})
    assert empty.status_code == 400
    assert "Enter a domain" in empty.text
