"""Domain opt-out / exclusion list (``domain_exclude.txt``)."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path


def parse_exclude_lines(lines: Iterable[str]) -> set[str]:
    """Normalize ``domain_exclude.txt`` lines to a set of bare lowercase hostnames.

    Blank lines and ``#`` comments (full-line or trailing) are ignored; a leading
    ``www.`` is dropped.
    """
    excluded: set[str] = set()
    for raw in lines:
        line = raw.split("#", 1)[0].strip().lower()
        if not line:
            continue
        line = line.removeprefix("https://").removeprefix("http://").split("/", 1)[0]
        excluded.add(line.removeprefix("www."))
    return excluded


def load_exclude_set(path: str | Path | None) -> set[str]:
    """Load the exclusion list; a missing file means nothing is excluded."""
    if not path:
        return set()
    file = Path(path)
    if not file.is_file():
        return set()
    return parse_exclude_lines(file.read_text(encoding="utf-8").splitlines())


def is_excluded(domain: str, excluded: Collection[str]) -> bool:
    """True when ``domain`` or any parent domain is on the exclusion list."""
    host = domain.strip().lower().removeprefix("www.").rstrip(".")
    while host:
        if host in excluded:
            return True
        _, _, host = host.partition(".")
    return False
