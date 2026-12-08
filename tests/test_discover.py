from __future__ import annotations

import gzip
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from click.testing import CliRunner

from aidar.cli.discover import (
    DEFAULT_DISCOVERY_TIMEOUT,
    _parse_target,
    discover_urls,
)
from aidar.cli.main import aidar


def _build_urlset(urls: list[str]) -> str:
    items = "\n".join(f"  <url><loc>{u}</loc></url>" for u in urls)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{items}\n"
        "</urlset>\n"
    )


def _build_sitemapindex(sitemap_urls: list[str]) -> str:
    items = "\n".join(f"  <sitemap><loc>{u}</loc></sitemap>" for u in sitemap_urls)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{items}\n"
        "</sitemapindex>\n"
    )


def test_parse_target_preserves_subpath() -> None:
    assert _parse_target("example.com") == ("https://example.com", "")
    assert _parse_target("https://example.com/") == ("https://example.com", "")
    assert _parse_target("zapier.com/blog") == ("https://zapier.com", "/blog")
    assert _parse_target("https://zapier.com/blog/") == ("https://zapier.com", "/blog")
    assert _parse_target("http://localhost:8000/news/ai/") == (
        "http://localhost:8000",
        "/news/ai",
    )


def test_nested_large_sitemap_index_stops_early() -> None:
    """5 nested sub-indexes x 10 child sitemaps x 1000 URLs = 50,000 URLs.

    With limit=40, discovery must stop after fetching root -> subindex-0 -> leaf-0-0
    instead of downloading all 50 leaf sitemaps.
    """
    requested: list[str] = []
    sub_indexes = [f"https://example.com/sub-index-{i}.xml" for i in range(5)]
    leaf_cache: dict[str, str] = {}

    for i in range(5):
        for j in range(10):
            leaf_url = f"https://example.com/leaf-{i}-{j}.xml"
            page_urls = [
                f"https://example.com/posts/item-{i}-{j}-{k}" for k in range(1000)
            ]
            leaf_cache[leaf_url] = _build_urlset(page_urls)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == "https://example.com/robots.txt":
            return httpx.Response(404)
        if url == "https://example.com/sitemap.xml":
            return httpx.Response(200, text=_build_sitemapindex(sub_indexes))
        if url.startswith("https://example.com/sub-index-"):
            idx = int(url.rsplit("-", 1)[1].split(".")[0])
            children = [f"https://example.com/leaf-{idx}-{j}.xml" for j in range(10)]
            return httpx.Response(200, text=_build_sitemapindex(children))
        if url in leaf_cache:
            return httpx.Response(200, text=leaf_cache[url])
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        result = discover_urls("example.com", limit=40, client=client)

    assert len(result.urls) == 40
    assert result.source == "sitemap"
    assert result.urls[0] == "https://example.com/posts/item-0-0-0"
    assert result.urls[-1] == "https://example.com/posts/item-0-0-39"
    leaf_fetches = [u for u in requested if "/leaf-" in u]
    assert leaf_fetches == ["https://example.com/leaf-0-0.xml"]
    sub_fetches = [u for u in requested if "/sub-index-" in u]
    assert sub_fetches == ["https://example.com/sub-index-0.xml"]


def test_path_scope_filters_sitemap_and_rss() -> None:
    """zapier.com/blog only collects URLs under /blog across sitemap and RSS."""
    sitemap_xml = _build_urlset(
        [
            "https://zapier.com/",
            "https://zapier.com/pricing",
            "https://zapier.com/apps/slack",
            "https://zapier.com/blog-news/not-blog-scope",
            "https://zapier.com/blog/ai-workflows",
            "https://zapier.com/blog/automation-tips/",
            "https://other.com/blog/external-post",
        ]
    )
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Zapier</title>
    <item><link>https://zapier.com/pricing</link></item>
    <item><link>https://zapier.com/blog-news/should-not-match</link></item>
    <item><link>https://zapier.com/blog/rss-post-1</link></item>
    <item><link>https://zapier.com/blog/rss-post-2</link></item>
    <item><link>https://external.example/blog/foreign</link></item>
  </channel>
</rss>
"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://zapier.com/sitemap.xml":
            return httpx.Response(200, text=sitemap_xml)
        if url == "https://zapier.com/blog":
            return httpx.Response(
                200,
                text='<html><head><link rel="alternate" type="application/rss+xml" href="/blog/feed.xml"></head></html>',
            )
        if url == "https://zapier.com/blog/feed.xml":
            return httpx.Response(200, text=rss_xml)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        sitemap_res = discover_urls("zapier.com/blog", source_type="sitemap", client=client)
        rss_res = discover_urls("zapier.com/blog", source_type="rss", client=client)

    assert sitemap_res.urls == [
        "https://zapier.com/blog/ai-workflows",
        "https://zapier.com/blog/automation-tips/",
    ]
    assert rss_res.urls == [
        "https://zapier.com/blog/rss-post-1",
        "https://zapier.com/blog/rss-post-2",
    ]


def test_path_scope_prioritizes_blog_sitemap_in_robots_txt() -> None:
    """When robots.txt lists huge non-blog sitemaps before blog sitemap, blog sitemap goes first."""
    requested: list[str] = []
    robots = (
        "Sitemap: https://zapier.com/apps-sitemap.xml\n"
        "Sitemap: https://zapier.com/templates-sitemap.xml\n"
        "Sitemap: https://zapier.com/blog/sitemap.xml\n"
    )
    blog_urls = [f"https://zapier.com/blog/post-{i}" for i in range(50)]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested.append(url)
        if url == "https://zapier.com/blog/sitemap.xml":
            return httpx.Response(200, text=_build_urlset(blog_urls))
        if url == "https://zapier.com/robots.txt":
            return httpx.Response(200, text=robots)
        if url in ("https://zapier.com/apps-sitemap.xml", "https://zapier.com/templates-sitemap.xml"):
            raise AssertionError(f"Unrelated sitemap should not be fetched: {url}")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        res = discover_urls("zapier.com/blog", limit=40, client=client)

    assert len(res.urls) == 40
    assert "https://zapier.com/apps-sitemap.xml" not in requested


def test_sitemap_timeout_falls_back_to_rss_in_auto_mode() -> None:
    """In auto mode, sitemap timeout falls back to RSS and records summary."""
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Example Blog</title>
  <entry><link rel="alternate" href="https://example.com/blog/atom-1"/></entry>
  <entry><link rel="alternate" href="https://example.com/blog/atom-2"/></entry>
  <entry><link rel="alternate" href="https://example.com/about"/></entry>
</feed>
"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith(("robots.txt", "sitemap.xml", "sitemap_index.xml")):
            raise httpx.ReadTimeout("simulated timeout", request=request)
        if url == "https://example.com/blog":
            return httpx.Response(
                200,
                text='<html><head><link rel="alternate" type="application/atom+xml" href="/blog/atom.xml"></head></html>',
            )
        if url == "https://example.com/blog/atom.xml":
            return httpx.Response(200, text=rss_xml)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        auto_res = discover_urls("example.com/blog", source_type="auto", timeout=1, client=client)
        sitemap_only = discover_urls(
            "example.com/blog", source_type="sitemap", timeout=1, client=client
        )

    assert auto_res.sitemap_timed_out is True
    assert auto_res.source == "rss"
    assert auto_res.rss_fallback_count == 2
    assert auto_res.urls == [
        "https://example.com/blog/atom-1",
        "https://example.com/blog/atom-2",
    ]
    assert auto_res.summary == "sitemap timed out after 1s; fell back to RSS: 2 URLs"

    assert sitemap_only.sitemap_timed_out is True
    assert sitemap_only.urls == []
    assert sitemap_only.source is None


def test_empty_sitemap_falls_back_to_rss_in_auto_mode() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item><link>https://example.com/post-one</link></item>
</channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://example.com/feed.xml":
            return httpx.Response(200, text=rss_xml)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        res = discover_urls("example.com", source_type="auto", client=client)

    assert res.sitemap_timed_out is False
    assert res.source == "rss"
    assert res.urls == ["https://example.com/post-one"]
    assert res.summary == "sitemap returned 0 URLs; fell back to RSS: 1 URLs"


def test_hard_bounded_timeout_aborts_slow_sitemap_walk() -> None:
    """A slow sitemap index cannot run past the discovery timeout budget."""
    children = [f"https://example.com/child-{i}.xml" for i in range(50)]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://example.com/sitemap.xml":
            return httpx.Response(200, text=_build_sitemapindex(children))
        if "/child-" in url:
            time.sleep(0.05)
            return httpx.Response(
                200, text=_build_urlset([f"https://example.com/p-{url.split('-')[-1]}"])
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    started = time.monotonic()
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        res = discover_urls("example.com", source_type="sitemap", timeout=0.08, client=client)
    elapsed = time.monotonic() - started

    assert res.sitemap_timed_out is True
    assert elapsed < 0.5


def test_relative_locs_and_gzipped_sitemap() -> None:
    xml = _build_urlset(["/blog/rel-1", "/blog/rel-2", "/other"])
    gz_bytes = gzip.compress(xml.encode("utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://example.com/sitemap.xml":
            return httpx.Response(
                200, text=_build_sitemapindex(["/sitemap-posts.xml.gz"])
            )
        if url == "https://example.com/sitemap-posts.xml.gz":
            return httpx.Response(200, content=gz_bytes)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        res = discover_urls("example.com/blog", client=client)

    assert res.urls == [
        "https://example.com/blog/rel-1",
        "https://example.com/blog/rel-2",
    ]


def test_cli_help_shows_discovery_timeout_default() -> None:
    runner = CliRunner()
    for cmd in ("discover", "track", "worker"):
        result = runner.invoke(aidar, [cmd, "--help"])
        assert result.exit_code == 0, result.output
        assert "--discovery-timeout" in result.output
        assert str(DEFAULT_DISCOVERY_TIMEOUT) in result.output


def test_cli_track_timeout_rss_fallback_and_path_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """aidar track zapier.com/blog --limit 5 --discovery-timeout 1 falls back to RSS and scans /blog only."""
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item><link>https://zapier.com/pricing</link></item>
  <item><link>https://zapier.com/blog/post-1</link></item>
  <item><link>https://zapier.com/blog/post-2</link></item>
</channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith(("robots.txt", "sitemap.xml", "sitemap_index.xml")):
            raise httpx.ReadTimeout("timed out", request=request)
        if url == "https://zapier.com/blog":
            return httpx.Response(
                200,
                text='<html><head><link rel="alternate" type="application/rss+xml" href="/blog/feed.xml"></head></html>',
            )
        if url == "https://zapier.com/blog/feed.xml":
            return httpx.Response(200, text=rss_xml)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, follow_redirects=True),
    )

    scanned_urls: list[str] = []

    async def fake_scan_one(url, analyzer, config, client, semaphore, delay, progress, task):
        scanned_urls.append(url)
        progress.advance(task)

    monkeypatch.setattr("aidar.cli.track._scan_one", fake_scan_one)

    db_file = tmp_path / "test.db"
    runner = CliRunner()
    result = runner.invoke(
        aidar,
        [
            "track",
            "zapier.com/blog",
            "--limit",
            "5",
            "--discovery-timeout",
            "1",
            "--db",
            str(db_file),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "sitemap timed out after 1s; fell back to RSS: 2 URLs" in result.output
    assert scanned_urls == [
        "https://zapier.com/blog/post-1",
        "https://zapier.com/blog/post-2",
    ]


def test_cli_discover_with_limit_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    sitemap_xml = _build_urlset(
        [
            "https://example.com/blog/a/",
            "https://example.com/blog/b/",
            "https://example.com/blog/c/",
            "https://example.com/docs/x/",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://example.com/sitemap.xml":
            return httpx.Response(200, text=sitemap_xml)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=transport, follow_redirects=True),
    )

    runner = CliRunner()
    result = runner.invoke(
        aidar,
        ["discover", "example.com/blog", "--limit", "2", "--discovery-timeout", "30"],
    )
    assert result.exit_code == 0, result.output
    lines = [line.strip() for line in result.output.splitlines() if line.startswith("https://")]
    assert lines == [
        "https://example.com/blog/a/",
        "https://example.com/blog/b/",
    ]


def test_web_run_domain_scan_uses_shared_discovery(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    import asyncio

    from aidar.cli.discover import DiscoveryResult
    from web import main as web_main

    with (
        patch.object(
            web_main,
            "get_conn",
            return_value=patch("aidar.db.database.get_connection").start(),
        ),
        patch("aidar.cli.discover.discover_urls") as mock_discover,
        patch("aidar.db.queries.url_already_scanned", return_value=False),
    ):
        mock_discover.return_value = DiscoveryResult(
            target="example.com/blog",
            base_url="https://example.com",
            path_prefix="/blog",
            urls=[],
            source=None,
        )
        asyncio.run(web_main._run_domain_scan("example.com/blog", limit=40))
        mock_discover.assert_called_once_with(
            "example.com/blog",
            limit=40,
            timeout=DEFAULT_DISCOVERY_TIMEOUT,
            skip_patterns=("/tag/", "/page/", "/author/", "/category/"),
        )
        assert web_main._scan_status["example.com/blog"] == "error:no_urls"
