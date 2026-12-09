from __future__ import annotations

import asyncio
import re
import time

import httpx
import pytest

from aidar import __version__
from aidar.core import politeness
from aidar.core.fetcher import FetchError, fetch_url, fetch_url_async

PAGE = "<html><body><article><p>" + ("useful prose " * 80) + "</p></article></body></html>"


def _handler(robots: str | None, seen: list[httpx.Request], status: int = 200):
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/robots.txt":
            if robots is None:
                return httpx.Response(404, request=request)
            return httpx.Response(status, text=robots, request=request)
        return httpx.Response(
            200, text=PAGE, headers={"content-type": "text/html"}, request=request
        )

    return handle


def test_user_agent_is_honest_and_versioned() -> None:
    assert politeness.USER_AGENT == f"aidar/{__version__} (+https://aidar.lol/about)"
    assert "Mozilla" not in politeness.USER_AGENT
    assert re.fullmatch(r"aidar/\d+\.\d+\.\d+ \(\+https://aidar\.lol/about\)", politeness.USER_AGENT)


def test_async_fetch_blocked_by_robots_disallow() -> None:
    seen: list[httpx.Request] = []

    async def run() -> None:
        transport = httpx.MockTransport(_handler("User-agent: *\nDisallow: /private\n", seen))
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(FetchError) as exc:
                await fetch_url_async("https://example.com/private/post", client)
            assert exc.value.reason == "robots_disallowed"
            result = await fetch_url_async("https://example.com/public/post", client)
            assert result.word_count >= 80

    asyncio.run(run())
    page_requests = [r for r in seen if r.url.path != "/robots.txt"]
    assert [r.url.path for r in page_requests] == ["/public/post"]
    # robots.txt fetched once and cached per host
    assert sum(r.url.path == "/robots.txt" for r in seen) == 1
    assert all(r.headers["user-agent"] == politeness.USER_AGENT for r in seen)


def test_robots_rule_for_our_agent_name_applies() -> None:
    seen: list[httpx.Request] = []

    async def run() -> None:
        transport = httpx.MockTransport(_handler("User-agent: aidar\nDisallow: /\n", seen))
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(FetchError):
                await fetch_url_async("https://example.com/anything", client)

    asyncio.run(run())


def test_robots_5xx_assumes_disallow_and_4xx_allows() -> None:
    assert politeness._allowed(politeness._parse_robots(503, ""), "https://e.com/x") is False
    assert politeness._allowed(politeness._parse_robots(404, ""), "https://e.com/x") is True


def test_sync_fetch_blocked_by_robots(monkeypatch) -> None:
    seen: list[httpx.Request] = []
    transport = httpx.MockTransport(_handler("User-agent: *\nDisallow: /\n", seen))
    real_get = httpx.get

    def fake_get(url, **kwargs):
        with httpx.Client(transport=transport) as c:
            kwargs.pop("follow_redirects", None)
            return c.get(url, **kwargs)

    monkeypatch.setattr(httpx, "get", fake_get)
    with pytest.raises(FetchError) as exc:
        fetch_url("https://example.com/post")
    assert exc.value.reason == "robots_disallowed"
    assert real_get is not None
    assert [r.url.path for r in seen] == ["/robots.txt"]
    assert seen[0].headers["user-agent"] == politeness.USER_AGENT


def test_per_host_rate_limit_spaces_requests() -> None:
    politeness.set_host_delay(0.2)
    start = time.monotonic()
    for _ in range(3):
        politeness.wait_for_host("https://example.com/a")
    elapsed = time.monotonic() - start
    assert elapsed >= 0.38
    # different host is not delayed
    start = time.monotonic()
    politeness.wait_for_host("https://other.example/a")
    assert time.monotonic() - start < 0.1
