"""Crawl politeness: one honest User-Agent, robots.txt checks, per-host rate limit."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from aidar import __version__

USER_AGENT = f"aidar/{__version__} (+https://aidar.lol/about)"
HEADERS = {"User-Agent": USER_AGENT}

DEFAULT_HOST_DELAY = 1.0
_ROBOTS_TTL = 3600.0

_host_delay: float | None = None
_next_slot: dict[str, float] = {}
_slot_lock = threading.Lock()
# origin -> (fetched_at, parser). A parser of None means "no usable robots.txt: allow all".
_robots_cache: dict[str, tuple[float, RobotFileParser | None]] = {}


def set_host_delay(seconds: float | None) -> None:
    """Override the minimum delay between requests to one host (None = env/default)."""
    global _host_delay
    _host_delay = seconds


def host_delay() -> float:
    if _host_delay is not None:
        return max(_host_delay, 0.0)
    raw = os.environ.get("AIDAR_HOST_DELAY", "")
    try:
        return max(float(raw), 0.0) if raw.strip() else DEFAULT_HOST_DELAY
    except ValueError:
        return DEFAULT_HOST_DELAY


def reset_state() -> None:
    """Clear robots cache and rate-limit slots (for tests)."""
    _robots_cache.clear()
    _next_slot.clear()


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.lower()}"


def _reserve_slot(origin: str) -> float:
    """Reserve the next request slot for a host; return seconds to wait."""
    delay = host_delay()
    with _slot_lock:
        now = time.monotonic()
        slot = max(now, _next_slot.get(origin, 0.0))
        _next_slot[origin] = slot + delay
    return slot - now


def wait_for_host(url: str) -> None:
    wait = _reserve_slot(_origin(url))
    if wait > 0:
        time.sleep(wait)


async def wait_for_host_async(url: str) -> None:
    wait = _reserve_slot(_origin(url))
    if wait > 0:
        await asyncio.sleep(wait)


def _parse_robots(status: int, text: str) -> RobotFileParser | None:
    parser = RobotFileParser()
    if status >= 500:
        # RFC 9309: server errors mean the crawler must assume complete disallow.
        parser.parse(["User-agent: *", "Disallow: /"])
        return parser
    if status != 200:
        return None  # 4xx: no robots.txt, everything allowed
    parser.parse(text.splitlines())
    return parser


def _cached(origin: str) -> tuple[bool, RobotFileParser | None]:
    entry = _robots_cache.get(origin)
    if entry and time.monotonic() - entry[0] < _ROBOTS_TTL:
        return True, entry[1]
    return False, None


def _store(origin: str, parser: RobotFileParser | None) -> None:
    _robots_cache[origin] = (time.monotonic(), parser)


def _allowed(parser: RobotFileParser | None, url: str) -> bool:
    return True if parser is None else parser.can_fetch(USER_AGENT, url)


def robots_allows(url: str, timeout: float = 15.0) -> bool:
    """Whether robots.txt on the URL's host permits fetching it (sync)."""
    origin = _origin(url)
    hit, parser = _cached(origin)
    if not hit:
        try:
            resp = httpx.get(
                f"{origin}/robots.txt", headers=HEADERS, timeout=timeout, follow_redirects=True
            )
            parser = _parse_robots(resp.status_code, resp.text)
        except httpx.HTTPError:
            parser = None  # unreachable robots.txt: do not block on transient errors
        _store(origin, parser)
    return _allowed(parser, url)


async def robots_allows_async(url: str, client: httpx.AsyncClient, timeout: float = 15.0) -> bool:
    """Whether robots.txt on the URL's host permits fetching it (async)."""
    origin = _origin(url)
    hit, parser = _cached(origin)
    if not hit:
        try:
            resp = await client.get(
                f"{origin}/robots.txt", headers=HEADERS, timeout=timeout, follow_redirects=True
            )
            parser = _parse_robots(resp.status_code, resp.text)
        except httpx.HTTPError:
            parser = None
        _store(origin, parser)
    return _allowed(parser, url)
