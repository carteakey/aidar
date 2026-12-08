from __future__ import annotations

import gzip
import json
import re
import time
from collections import deque
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import click
import httpx
from lxml import etree

from aidar.cli.main import aidar

DEFAULT_DISCOVERY_TIMEOUT = 90
_DEFAULT_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; aidar/0.1)"}
_MAX_SITEMAPS = 500
_SITEMAP_CHECK_INTERVAL = 256
_COMMON_FEED_PATHS = [
    "/feed.xml",
    "/feed",
    "/rss.xml",
    "/rss",
    "/atom.xml",
    "/feeds/posts/default",
    "/feeds/all.atom.xml",
    "/index.xml",
]
_FEED_MIME_TYPES = {
    "application/atom+xml",
    "application/feed+json",
    "application/json",
    "application/rdf+xml",
    "application/rss+xml",
    "application/xml",
    "text/atom+xml",
    "text/rss+xml",
    "text/xml",
}
_FEED_HREF_RE = re.compile(r"(?:\.(?:atom|rdf|rss|xml)|\b(?:atom|rss|feed)\b)", re.IGNORECASE)
_LOC_RE = re.compile(r"<loc>\s*([^<]+?)\s*</loc>", re.IGNORECASE)
_HTML_SNIFF_RE = re.compile(r"<!doctype\s+html|<html\b", re.IGNORECASE)
_SITEMAP_EXT_RE = re.compile(r"\.xml(?:\.gz)?$|\.gz$", re.IGNORECASE)


@dataclass
class DiscoveryResult:
    """Structured outcome from URL discovery."""

    target: str
    base_url: str
    path_prefix: str
    urls: list[str]
    source: str | None = None
    sitemap_timed_out: bool = False
    rss_fallback_count: int = 0
    summary: str = ""


def _parse_target(target: str) -> tuple[str, str]:
    """Accept 'example.com/blog' or 'https://example.com/blog/' -> (base_url, path_prefix)."""
    cleaned = target.strip()
    if not cleaned.startswith(("http://", "https://")):
        cleaned = "https://" + cleaned
    parsed = urlparse(cleaned)
    base_url = f"{parsed.scheme}://{parsed.netloc}"
    path_prefix = parsed.path.rstrip("/")
    return base_url, path_prefix


def _normalize_domain(domain: str) -> str:
    """Accept 'example.com' or 'https://example.com', return base URL."""
    base_url, _ = _parse_target(domain)
    return base_url


def _matches_path_scope(url: str, path_prefix: str) -> bool:
    """Return True when url lies under path_prefix (or no path_prefix is set)."""
    if not path_prefix:
        return True
    path = urlparse(url).path
    return path == path_prefix or path.startswith(path_prefix + "/")


def _same_host(url: str, base_url: str) -> bool:
    """Return True if url is on the same host (allowing www. or subdomains)."""
    h1 = urlparse(url).netloc.lower().removeprefix("www.")
    h2 = urlparse(base_url).netloc.lower().removeprefix("www.")
    if not h1 or not h2:
        return False
    return h1 == h2 or h1.endswith("." + h2) or h2.endswith("." + h1)


def _fmt_seconds(seconds: float) -> str:
    if seconds == int(seconds):
        return str(int(seconds))
    return f"{seconds:g}"


def _prioritize_sitemaps(urls: list[str], path_prefix: str) -> list[str]:
    """Place sitemap URLs mentioning path_prefix keywords ahead of others (stable)."""
    if not path_prefix:
        return urls
    keywords = [seg.lower() for seg in path_prefix.split("/") if seg]
    if not keywords:
        return urls
    preferred: list[str] = []
    other: list[str] = []
    for u in urls:
        lower = u.lower()
        if any(kw in lower for kw in keywords):
            preferred.append(u)
        else:
            other.append(u)
    return preferred + other


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _decode_response_bytes(raw: bytes, url: str, encoding: str | None) -> str:
    if url.lower().endswith(".gz") or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    return raw.decode(encoding or "utf-8", errors="replace")


def _parse_sitemap_content(text: str, sitemap_url: str) -> tuple[list[str], list[str]]:
    """Parse XML or plain-text sitemap into (child_sitemaps, page_urls)."""
    stripped = text.lstrip("\ufeff \t\r\n")
    if not stripped or _HTML_SNIFF_RE.match(stripped[:200]):
        return [], []

    child_sitemaps: list[str] = []
    page_urls: list[str] = []

    if stripped.startswith("<"):
        parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
        try:
            tree = etree.fromstring(stripped.encode("utf-8"), parser)
        except (etree.XMLSyntaxError, ValueError):
            tree = None

        if tree is not None:
            for elem in tree.iter():
                lname = _local_name(elem.tag)
                if lname not in ("sitemap", "url"):
                    continue
                loc_text: str | None = None
                for child in elem:
                    if _local_name(child.tag) == "loc" and child.text:
                        loc_text = child.text.strip()
                        break
                if not loc_text:
                    continue
                resolved = urljoin(sitemap_url, loc_text)
                if lname == "sitemap":
                    child_sitemaps.append(resolved)
                else:
                    page_urls.append(resolved)

        if not child_sitemaps and not page_urls:
            for raw_loc in _LOC_RE.findall(stripped):
                resolved = urljoin(sitemap_url, raw_loc.strip())
                path = urlparse(resolved).path
                if _SITEMAP_EXT_RE.search(path):
                    child_sitemaps.append(resolved)
                else:
                    page_urls.append(resolved)
        return child_sitemaps, page_urls

    # Plain-text sitemap (one URL per line)
    for line in stripped.splitlines():
        item = line.strip()
        if not item.startswith(("http://", "https://")):
            continue
        if _SITEMAP_EXT_RE.search(urlparse(item).path):
            child_sitemaps.append(item)
        else:
            page_urls.append(item)
    return child_sitemaps, page_urls


def _extract_robots_sitemaps(robots_text: str, base_url: str) -> list[str]:
    """Extract Sitemap directives from robots.txt."""
    sitemaps: list[str] = []
    seen: set[str] = set()
    for line in robots_text.splitlines():
        if "#" in line:
            line = line.split("#", 1)[0]
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key.strip().lower() != "sitemap":
            continue
        raw_loc = value.strip()
        if not raw_loc:
            continue
        resolved = urljoin(base_url, raw_loc)
        if resolved not in seen:
            seen.add(resolved)
            sitemaps.append(resolved)
    return sitemaps


def _fetch_text_bounded(
    client: httpx.Client,
    url: str,
    deadline: float,
) -> tuple[str | None, bool]:
    """Fetch URL with hard deadline enforcement across connect, read, and body chunks.

    Returns (decoded_text_or_none, timed_out).
    """
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None, True

    req_timeout = httpx.Timeout(
        min(remaining, 15.0),
        read=remaining,
        write=min(remaining, 10.0),
        pool=min(remaining, 10.0),
    )
    try:
        with client.stream("GET", url, timeout=req_timeout) as resp:
            if resp.status_code != 200:
                return None, time.monotonic() >= deadline
            chunks: list[bytes] = []
            for chunk in resp.iter_bytes(chunk_size=65536):
                if time.monotonic() >= deadline:
                    return None, True
                chunks.append(chunk)
            if time.monotonic() >= deadline:
                return None, True
            text = _decode_response_bytes(b"".join(chunks), str(resp.url), resp.encoding)
            return text, False
    except (httpx.TimeoutException, TimeoutError):
        return None, True
    except httpx.HTTPError:
        return None, time.monotonic() >= deadline


def _walk_sitemaps(
    base_url: str,
    *,
    timeout: float = DEFAULT_DISCOVERY_TIMEOUT,
    limit: int = 0,
    path_prefix: str = "",
    skip_patterns: tuple[str, ...] = (),
    client: httpx.Client | None = None,
) -> tuple[list[str], bool]:
    """Iteratively walk sitemaps and nested indexes with early-stop and hard timeout."""
    deadline = time.monotonic() + max(timeout, 0.0)
    urls: list[str] = []
    seen_urls: set[str] = set()
    visited_sitemaps: set[str] = set()
    timed_out = False

    def _collect_pages(page_urls: list[str]) -> bool:
        nonlocal timed_out
        for idx, page_url in enumerate(page_urls):
            if idx % _SITEMAP_CHECK_INTERVAL == 0 and time.monotonic() >= deadline:
                timed_out = True
                return True
            if not page_url.startswith(("http://", "https://")):
                continue
            if _SITEMAP_EXT_RE.search(urlparse(page_url).path):
                continue
            if not _same_host(page_url, base_url):
                continue
            if not _matches_path_scope(page_url, path_prefix):
                continue
            if skip_patterns and any(p in page_url for p in skip_patterns):
                continue
            if page_url in seen_urls:
                continue
            seen_urls.add(page_url)
            urls.append(page_url)
            if limit > 0 and len(urls) >= limit:
                return True
        return False

    def _walk_queue(http_client: httpx.Client, initial: list[str]) -> None:
        nonlocal timed_out
        queue: deque[str] = deque(initial)
        while queue and len(visited_sitemaps) < _MAX_SITEMAPS:
            if limit > 0 and len(urls) >= limit:
                return
            if time.monotonic() >= deadline:
                timed_out = True
                return
            sitemap_url = queue.popleft()
            if sitemap_url in visited_sitemaps:
                continue
            visited_sitemaps.add(sitemap_url)

            content, fetch_timed_out = _fetch_text_bounded(http_client, sitemap_url, deadline)
            if fetch_timed_out:
                timed_out = True
                return
            if not content:
                continue

            child_sitemaps, page_urls = _parse_sitemap_content(content, sitemap_url)
            if child_sitemaps:
                ordered = _prioritize_sitemaps(
                    [s for s in child_sitemaps if s not in visited_sitemaps],
                    path_prefix,
                )
                queue.extendleft(reversed(ordered))
            if page_urls and _collect_pages(page_urls):
                return

    def _run(http_client: httpx.Client) -> None:
        nonlocal timed_out
        base = base_url.rstrip("/")

        # 1. If scoped to a subpath (e.g. /blog), try scoped sitemaps first.
        if path_prefix:
            scoped = [
                f"{base}{path_prefix}/sitemap.xml",
                f"{base}{path_prefix}/sitemap_index.xml",
            ]
            _walk_queue(http_client, scoped)
            if timed_out or (limit > 0 and len(urls) >= limit) or (limit == 0 and urls):
                return

        # 2. Check robots.txt for declared Sitemap URLs.
        robots_text, robots_timed_out = _fetch_text_bounded(
            http_client, f"{base}/robots.txt", deadline
        )
        if robots_timed_out:
            timed_out = True
            return
        robots_sitemaps = (
            _prioritize_sitemaps(_extract_robots_sitemaps(robots_text, base_url), path_prefix)
            if robots_text
            else []
        )
        if robots_sitemaps:
            _walk_queue(http_client, robots_sitemaps)
            if timed_out or (limit > 0 and len(urls) >= limit) or (limit == 0 and urls):
                return

        # 3. Fallback root guesses when robots.txt had none (or didn't yield enough).
        guesses = [
            f"{base}/sitemap.xml",
            f"{base}/sitemap_index.xml",
            f"{base}/sitemap.xml.gz",
            f"{base}/sitemap",
        ]
        for guess in guesses:
            if guess in visited_sitemaps:
                continue
            _walk_queue(http_client, [guess])
            if timed_out or (limit > 0 and len(urls) >= limit) or (limit == 0 and urls):
                return

    if client is not None:
        _run(client)
    else:
        with httpx.Client(follow_redirects=True, headers=_DEFAULT_HEADERS) as own_client:
            _run(own_client)

    return urls, timed_out


def _from_sitemap(
    base_url: str,
    timeout: float = DEFAULT_DISCOVERY_TIMEOUT,
    *,
    limit: int = 0,
    path_prefix: str = "",
    skip_patterns: tuple[str, ...] = (),
    client: httpx.Client | None = None,
) -> list[str]:
    """Extract candidate URLs from sitemap.xml / sitemap_index.xml."""
    parsed_base, parsed_prefix = _parse_target(base_url)
    effective_prefix = path_prefix or parsed_prefix
    urls, _ = _walk_sitemaps(
        parsed_base,
        timeout=timeout,
        limit=limit,
        path_prefix=effective_prefix,
        skip_patterns=skip_patterns,
        client=client,
    )
    return urls


class _FeedLinkHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.feed_hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        rel_tokens = attr_map.get("rel", "").lower().split()
        if "alternate" not in rel_tokens:
            return
        href = attr_map.get("href", "").strip()
        if not href:
            return
        mime = attr_map.get("type", "").split(";", 1)[0].strip().lower()
        if mime in _FEED_MIME_TYPES or _FEED_HREF_RE.search(href):
            self.feed_hrefs.append(href)


def _discover_feed_urls_from_html(html: str, page_url: str) -> list[str]:
    parser = _FeedLinkHTMLParser()
    parser.feed(html)
    seen: set[str] = set()
    feeds: list[str] = []
    for href in parser.feed_hrefs:
        resolved = urljoin(page_url, href)
        if resolved not in seen and resolved.startswith(("http://", "https://")):
            seen.add(resolved)
            feeds.append(resolved)
    return feeds


def _extract_feed_item_urls(text: str, feed_url: str) -> list[str]:
    """Extract article links from RSS, Atom, or JSON Feed payloads."""
    stripped = text.lstrip("\ufeff \t\r\n")
    if not stripped:
        return []

    if stripped.startswith("{"):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            return []
        items = data.get("items", [])
        if not isinstance(items, list):
            return []
        urls: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            cand = item.get("url") or item.get("id")
            if isinstance(cand, str) and cand.strip():
                urls.append(urljoin(feed_url, cand.strip()))
        return urls

    if not stripped.startswith("<") or _HTML_SNIFF_RE.match(stripped[:200]):
        return []

    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
    try:
        tree = etree.fromstring(stripped.encode("utf-8"), parser)
    except (etree.XMLSyntaxError, ValueError):
        return []
    if tree is None:
        return []

    root_name = _local_name(tree.tag)
    urls = []
    if root_name in ("rss", "rdf"):
        for item in tree.iter():
            if _local_name(item.tag) != "item":
                continue
            for child in item:
                if _local_name(child.tag) == "link" and child.text:
                    urls.append(urljoin(feed_url, child.text.strip()))
                    break
    elif root_name == "feed":
        for entry in tree.iter():
            if _local_name(entry.tag) != "entry":
                continue
            for child in entry:
                if _local_name(child.tag) != "link":
                    continue
                rel = (child.get("rel") or "").strip().lower()
                mime = (child.get("type") or "").strip().lower()
                href = (child.get("href") or "").strip()
                if href and rel in ("", "alternate", "related") and "atom+xml" not in mime:
                    urls.append(urljoin(feed_url, href))
                    break
    return urls


def _from_rss(
    base_url: str,
    *,
    limit: int = 0,
    path_prefix: str = "",
    skip_patterns: tuple[str, ...] = (),
    timeout: float = 15.0,
    client: httpx.Client | None = None,
) -> list[str]:
    """Discover article URLs from RSS/Atom/JSON feeds with path-scope filtering."""
    parsed_base, parsed_prefix = _parse_target(base_url)
    effective_prefix = path_prefix or parsed_prefix
    base = parsed_base.rstrip("/")
    deadline = time.monotonic() + max(timeout, 1.0)

    collected: list[str] = []
    seen_urls: set[str] = set()
    visited_feeds: set[str] = set()

    def _add_feed_links(links: list[str]) -> bool:
        for link in links:
            if not link.startswith(("http://", "https://")):
                continue
            if link.lower().endswith((".xml", ".rss", ".atom")):
                continue
            if not _same_host(link, parsed_base):
                continue
            if not _matches_path_scope(link, effective_prefix):
                continue
            if skip_patterns and any(p in link for p in skip_patterns):
                continue
            if link in seen_urls:
                continue
            seen_urls.add(link)
            collected.append(link)
            if limit > 0 and len(collected) >= limit:
                return True
        return False

    def _probe_feed(http_client: httpx.Client, feed_url: str) -> bool:
        if feed_url in visited_feeds:
            return False
        visited_feeds.add(feed_url)
        text, _ = _fetch_text_bounded(http_client, feed_url, deadline)
        if not text:
            return False
        links = _extract_feed_item_urls(text, feed_url)
        if links:
            return _add_feed_links(links)
        # If this page is HTML, follow <link rel="alternate"> feeds.
        for alt in _discover_feed_urls_from_html(text, feed_url):
            if alt in visited_feeds:
                continue
            visited_feeds.add(alt)
            alt_text, _ = _fetch_text_bounded(http_client, alt, deadline)
            if alt_text:
                alt_links = _extract_feed_item_urls(alt_text, alt)
                if alt_links and _add_feed_links(alt_links):
                    return True
        return False

    def _run(http_client: httpx.Client) -> None:
        entry_pages: list[str] = []
        if effective_prefix:
            entry_pages.append(f"{base}{effective_prefix}")
        entry_pages.append(base)

        for page in entry_pages:
            if _probe_feed(http_client, page):
                return
            if collected:
                return

        # Direct well-known feed paths (scoped first, then root).
        feed_candidates: list[str] = []
        if effective_prefix:
            for p in _COMMON_FEED_PATHS:
                feed_candidates.append(f"{base}{effective_prefix}{p}")
        for p in _COMMON_FEED_PATHS:
            feed_candidates.append(f"{base}{p}")

        for cand in feed_candidates:
            if _probe_feed(http_client, cand):
                return
            if collected and limit == 0:
                return

    if client is not None:
        _run(client)
    else:
        with httpx.Client(follow_redirects=True, headers=_DEFAULT_HEADERS) as own_client:
            _run(own_client)

    return collected


def discover_urls(
    target: str,
    *,
    limit: int = 0,
    source_type: str = "auto",
    timeout: float = DEFAULT_DISCOVERY_TIMEOUT,
    skip_patterns: tuple[str, ...] = (),
    client: httpx.Client | None = None,
) -> DiscoveryResult:
    """Discover URLs for a domain or domain/subpath using sitemap and/or RSS fallback."""
    base_url, path_prefix = _parse_target(target)
    urls: list[str] = []
    seen: set[str] = set()
    source: str | None = None
    sitemap_timed_out = False
    rss_fallback_count = 0
    summary = ""

    if source_type in ("auto", "sitemap"):
        urls, sitemap_timed_out = _walk_sitemaps(
            base_url,
            timeout=timeout,
            limit=limit,
            path_prefix=path_prefix,
            skip_patterns=skip_patterns,
            client=client,
        )
        seen.update(urls)
        if urls:
            source = "sitemap"
            summary = f"Found {len(urls)} URLs via sitemap."

    need_rss = source_type == "rss" or (
        source_type == "auto" and (not urls or (sitemap_timed_out and (limit == 0 or len(urls) < limit)))
    )
    if need_rss:
        remaining_limit = max(limit - len(urls), 0) if limit > 0 else 0
        rss_urls = _from_rss(
            base_url,
            limit=remaining_limit if urls else limit,
            path_prefix=path_prefix,
            skip_patterns=skip_patterns,
            client=client,
        )
        added = 0
        for u in rss_urls:
            if u not in seen:
                seen.add(u)
                urls.append(u)
                added += 1
                if limit > 0 and len(urls) >= limit:
                    break
        rss_fallback_count = len(rss_urls)
        if source_type == "rss":
            if urls:
                source = "rss"
                summary = f"Found {len(urls)} URLs via RSS/Atom feed."
        elif sitemap_timed_out:
            summary = (
                f"sitemap timed out after {_fmt_seconds(timeout)}s; "
                f"fell back to RSS: {rss_fallback_count} URLs"
            )
            if added:
                source = "sitemap+rss" if source == "sitemap" else "rss"
        elif added and source is None:
            source = "rss"
            summary = f"sitemap returned 0 URLs; fell back to RSS: {rss_fallback_count} URLs"
    elif sitemap_timed_out:
        summary = f"sitemap timed out after {_fmt_seconds(timeout)}s."

    return DiscoveryResult(
        target=target,
        base_url=base_url,
        path_prefix=path_prefix,
        urls=urls,
        source=source,
        sitemap_timed_out=sitemap_timed_out,
        rss_fallback_count=rss_fallback_count,
        summary=summary,
    )


@aidar.command()
@click.argument("domain")
@click.option(
    "--output", "-o",
    default=None,
    type=click.Path(dir_okay=False, writable=True),
    help="Write URLs to file instead of stdout",
)
@click.option(
    "--limit",
    default=0,
    show_default=True,
    help="Max URLs to return (0 = all)",
)
@click.option(
    "--type", "source_type",
    type=click.Choice(["auto", "sitemap", "rss"]),
    default="auto",
    show_default=True,
    help="Discovery method",
)
@click.option(
    "--filter-ext",
    default=".html,.htm,/",
    show_default=True,
    help="Comma-separated URL suffixes/patterns to keep (empty = keep all)",
)
@click.option(
    "--discovery-timeout",
    default=DEFAULT_DISCOVERY_TIMEOUT,
    show_default=True,
    type=float,
    help="Max seconds for sitemap discovery before timing out",
)
@click.pass_context
def discover(
    ctx: click.Context,
    domain: str,
    output: str | None,
    limit: int,
    source_type: str,
    filter_ext: str,
    discovery_timeout: float,
) -> None:
    """Discover article URLs for a domain via sitemap or RSS feed.

    Outputs one URL per line to stdout (or --output file).
    Pipe directly into --batch: aidar discover example.com -o urls.txt
    """
    base_url, path_prefix = _parse_target(domain)
    scope_label = f"{base_url}{path_prefix}" if path_prefix else base_url
    click.echo(f"Discovering URLs for {scope_label} ...", err=True)

    result = discover_urls(
        domain,
        limit=limit,
        source_type=source_type,
        timeout=discovery_timeout,
    )
    if result.summary:
        click.echo(result.summary, err=True)

    urls = result.urls
    if not urls:
        click.echo(
            f"No URLs found for {scope_label}. "
            "Try --type rss or --type sitemap explicitly.",
            err=True,
        )
        raise SystemExit(1)

    # Filter to article-like URLs
    if filter_ext.strip():
        exts = [e.strip() for e in filter_ext.split(",") if e.strip()]
        filtered = [u for u in urls if any(u.endswith(e) or "/" in u.split(base_url)[-1] for e in exts)]
        # If filtering is too aggressive, fall back to all
        if len(filtered) < 3:
            filtered = urls
        urls = filtered

    if limit > 0:
        urls = urls[:limit]

    click.echo(f"Returning {len(urls)} URLs.", err=True)

    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write("\n".join(urls) + "\n")
        click.echo(f"Saved to {output}", err=True)
    else:
        for url in urls:
            click.echo(url)
