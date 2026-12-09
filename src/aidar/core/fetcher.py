from __future__ import annotations

import re
from pathlib import Path

import httpx
import trafilatura
from lxml import etree as lxml_etree
from lxml import html as lxml_html

from aidar.core import politeness
from aidar.core.politeness import HEADERS as _HEADERS

# Characters that make up pure-punctuation markdown lines: table separators
# (|---|---|) and horizontal rules (---, ***, ___). Such lines carry no words
# but would register as bullet lines, paragraphs, and sentence fragments
# downstream. Blank lines are kept — they are the paragraph separators.
_MD_PUNCT_CHARS = frozenset("|-:*_=: \t")

# Markdown structural syntax stripped before counting words, so "# Header" and
# "- item" markers don't inflate the per-1000-words denominators.
_MD_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_MD_ENUM_RE = re.compile(r"^\s*\d+[.)]\s+", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"`+|\*+")
_MD_TABLE_PIPE_RE = re.compile(r"\|")

# Trafilatura marks list items with "- " only, so a line-initial "*" is always
# emphasis ("**Note:** ..."), never a bullet — but it would count as one in
# bullet_density. Strip the whole leading emphasis span (opening and matching
# closing marker); inline emphasis later in the line is untouched.
_MD_LEADING_EMPHASIS_RE = re.compile(r"(?m)^(\s*)(\*{1,3})(\S[^*\n]*?)\2")


def _clean_markdown(text: str) -> str:
    """Drop markdown lines that are pure punctuation (hrules, table separators)
    and de-emphasize paragraph-initial bold/italic that mimics bullet markers."""
    lines = [
        line
        for line in text.splitlines()
        if not (line.strip() and set(line.strip()) <= _MD_PUNCT_CHARS)
    ]
    return _MD_LEADING_EMPHASIS_RE.sub(r"\1\3", "\n".join(lines))


def count_markdown_words(text: str) -> int:
    """Word count excluding markdown syntax markers (headings, bullets, emphasis)."""
    stripped = _MD_HEADING_RE.sub("", text)
    stripped = _MD_BULLET_RE.sub("", stripped)
    stripped = _MD_ENUM_RE.sub("", stripped)
    stripped = _MD_EMPHASIS_RE.sub("", stripped)
    stripped = _MD_TABLE_PIPE_RE.sub(" ", stripped)
    return len(stripped.split())


_QUOTE_TAG_RE = re.compile(r"<(?:blockquote|q)(?=[\s>/])", re.IGNORECASE)
_SKIP_QUOTE_ANCESTORS = frozenset(
    {"blockquote", "q", "head", "script", "style", "noscript", "template"}
)


def _preceding_is_space_or_empty(el: lxml_html.HtmlElement) -> bool:
    prev = el.getprevious()
    if prev is not None:
        text = prev.tail if prev.tail is not None else "".join(prev.itertext())
    else:
        parent = el.getparent()
        text = parent.text if parent is not None else ""
    return not text or text[-1].isspace()


def strip_quote_elements(html: str) -> tuple[str, int]:
    """Remove <blockquote> and <q> subtrees from HTML and count excluded words.

    Returns (cleaned_html, excluded_word_count). Returns the original HTML
    untouched when no quote tags are present.
    """
    if not html or not _QUOTE_TAG_RE.search(html):
        return html, 0

    try:
        parser = lxml_html.HTMLParser(encoding="utf-8")
        doc = lxml_html.fromstring(html.encode("utf-8"), parser=parser)
    except (lxml_etree.ParserError, ValueError):
        return html, 0

    to_remove = [
        el
        for el in doc.xpath(".//blockquote | .//q")
        if not any(anc.tag in _SKIP_QUOTE_ANCESTORS for anc in el.iterancestors())
    ]
    if not to_remove:
        return html, 0

    excluded_words = 0
    for el in to_remove:
        excluded_words += len(" ".join(el.itertext()).split())
        if (
            el.tag == "q"
            and el.tail
            and el.tail[0].isalnum()
            and not _preceding_is_space_or_empty(el)
        ):
            el.tail = " " + el.tail
        el.drop_tree()

    return lxml_html.tostring(doc, encoding="unicode"), excluded_words


class FetchError(Exception):
    def __init__(self, message: str, reason: str = "fetch_error") -> None:
        super().__init__(message)
        self.reason = reason


class FetchResult:
    """Holds extracted text plus any metadata trafilatura could extract."""

    __slots__ = (
        "text",
        "word_count",
        "title",
        "published_date",
        "raw_html",
        "language",
        "final_url",
        "excluded_quote_words",
    )

    def __init__(
        self,
        text: str,
        word_count: int,
        title: str | None = None,
        published_date: str | None = None,
        raw_html: str | None = None,
        language: str | None = None,
        final_url: str | None = None,
        excluded_quote_words: int = 0,
    ):
        self.text = text
        self.word_count = word_count
        self.title = title
        self.published_date = published_date  # ISO date string e.g. "2024-03-15" or None
        self.raw_html = raw_html  # HTML source (quotes stripped) for HTML-level pattern detectors
        self.language = language
        self.final_url = final_url
        self.excluded_quote_words = excluded_quote_words


def _extract(html: str) -> FetchResult | None:
    cleaned_html, excluded_quote_words = strip_quote_elements(html)
    doc = trafilatura.bare_extraction(
        cleaned_html,
        with_metadata=True,
        include_comments=False,
        include_tables=True,
        no_fallback=False,
    )

    if isinstance(doc, dict):
        extracted_text = str(doc.get("text") or "")
        title = str(doc.get("title") or "") or None
        published_date = str(doc.get("date") or "") or None
        language = str(doc.get("language") or "") or None
    else:
        extracted_text = doc.text or "" if doc else ""
        title = doc.title or None if doc else None
        published_date = doc.date or None if doc else None
        language = getattr(doc, "language", None) if doc else None

    if len(extracted_text.split()) < 20:
        # Fallback: extract without metadata
        text = trafilatura.extract(
            cleaned_html,
            output_format="markdown",
            include_formatting=True,
            include_tables=True,
            no_fallback=False,
        )
        if not text or count_markdown_words(text) < 20:
            return None
        return FetchResult(
            text=_clean_markdown(text),
            word_count=count_markdown_words(text),
            raw_html=cleaned_html,
            excluded_quote_words=excluded_quote_words,
        )

    # Markdown output keeps the document shape (# headers, - bullets, **bold**)
    # that structural and text-fallback detectors read; plain text drops it.
    text = trafilatura.extract(
        cleaned_html,
        output_format="markdown",
        include_formatting=True,
        include_comments=False,
        include_tables=True,
        no_fallback=False,
    )
    if not text:
        text = extracted_text
        word_count = count_words(text)
    else:
        text = _clean_markdown(text)
        word_count = count_markdown_words(text)

    return FetchResult(
        text=text,
        word_count=word_count,
        title=title,
        published_date=published_date,
        raw_html=cleaned_html,
        language=language,
        excluded_quote_words=excluded_quote_words,
    )


def fetch_url(url: str, timeout: int = 30) -> FetchResult:
    """Download URL and extract clean article text + metadata."""
    if not politeness.robots_allows(url):
        raise FetchError(f"robots.txt disallows fetching {url}", "robots_disallowed")
    politeness.wait_for_host(url)
    try:
        response = httpx.get(url, timeout=timeout, follow_redirects=True, headers=_HEADERS)
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        if status == 403:
            reason = "http_403"
        elif status == 429:
            reason = "http_429"
        elif status >= 500:
            reason = "http_5xx"
        else:
            reason = "http_4xx"
        raise FetchError(f"HTTP {status} fetching {url}", reason) from e
    except httpx.RequestError as e:
        reason = "timeout" if isinstance(e, httpx.TimeoutException) else "network_error"
        raise FetchError(f"Request failed for {url}: {e}", reason) from e

    content_type = response.headers.get("content-type", "").lower()
    if content_type and not any(kind in content_type for kind in ("html", "text/plain", "xhtml")):
        raise FetchError(f"Non-text content at {url}: {content_type}", "non_text_content")

    result = _extract(response.text)
    if result is None:
        raise FetchError(
            f"Could not extract readable text from {url}. "
            "The page may be JavaScript-rendered, paywalled, or have no article body."
        )
    result.final_url = str(response.url)
    return result


def read_file(path: Path) -> FetchResult:
    """Read a local .txt, .md or .html file."""
    if not path.exists():
        raise FetchError(f"File not found: {path}", "file_not_found")

    raw = path.read_text(encoding="utf-8", errors="replace")

    if path.suffix.lower() in (".html", ".htm"):
        result = _extract(raw)
        if result:
            return result
        cleaned, excluded = strip_quote_elements(raw)
        return FetchResult(
            text=cleaned,
            word_count=count_words(cleaned),
            raw_html=cleaned,
            excluded_quote_words=excluded,
        )

    if not raw.strip():
        raise FetchError(f"File is empty: {path}", "empty_text")
    word_count = count_markdown_words(raw) if path.suffix.lower() == ".md" else count_words(raw)
    return FetchResult(text=raw, word_count=word_count)


def count_words(text: str) -> int:
    return len(text.split())


async def fetch_url_async(url: str, client: httpx.AsyncClient) -> FetchResult:
    """Async version for bulk scanning."""
    if not await politeness.robots_allows_async(url, client):
        raise FetchError(f"robots.txt disallows fetching {url}", "robots_disallowed")
    await politeness.wait_for_host_async(url)
    try:
        response = await client.get(url, timeout=30, follow_redirects=True, headers=_HEADERS)
        response.raise_for_status()
    except httpx.HTTPStatusError as e:
        status = e.response.status_code
        if status == 403:
            reason = "http_403"
        elif status == 429:
            reason = "http_429"
        elif status >= 500:
            reason = "http_5xx"
        else:
            reason = "http_4xx"
        raise FetchError(f"HTTP {status} fetching {url}", reason) from e
    except httpx.RequestError as e:
        reason = "timeout" if isinstance(e, httpx.TimeoutException) else "network_error"
        raise FetchError(f"Request failed for {url}: {e}", reason) from e

    content_type = response.headers.get("content-type", "").lower()
    if content_type and not any(kind in content_type for kind in ("html", "text/plain", "xhtml")):
        raise FetchError(f"Non-text content at {url}: {content_type}", "non_text_content")

    result = _extract(response.text)
    if result is None:
        raise FetchError(f"No extractable text from {url}")
    result.final_url = str(response.url)
    return result
