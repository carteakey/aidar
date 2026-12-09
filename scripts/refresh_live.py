#!/usr/bin/env python3
"""Periodically refresh stale or unscanned domains on the live aidar.lol app.

Picks up to --max-domains sites per run (unscanned entries from domains.txt
first, then the oldest last_scanned sites from /api/leaderboard whose scan is
older than --min-age-days) and submits them sequentially via POST /submit,
waiting for each scan to finish before starting the next so a single 512 MB
dyno stays responsive and Litestream replicates cleanly to R2.
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json


def _get_json(url: str, timeout: float = 20.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "aidar-refresh/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_leaderboard(base_url: str) -> list[dict]:
    items: list[dict] = []
    offset = 0
    while True:
        data = _get_json(f"{base_url}/api/leaderboard?limit=100&offset={offset}")
        items.extend(data.get("items") or [])
        next_offset = data.get("next_offset")
        if not next_offset:
            break
        offset = int(next_offset)
    return items


def _load_domains_file(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [
        line.strip().lower()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _pick_candidates(
    leaderboard: list[dict],
    curated: list[str],
    *,
    min_age_days: int,
    max_domains: int,
) -> list[tuple[str, str]]:
    live_norm = {
        str(item["domain"]).lower().removeprefix("www."): item for item in leaderboard
    }
    chosen: list[tuple[str, str]] = []
    seen: set[str] = set()

    # 1. Curated domains not yet on the live leaderboard
    for domain in curated:
        norm = domain.removeprefix("www.")
        if norm not in live_norm and norm not in seen:
            seen.add(norm)
            chosen.append((domain, "new"))
            if len(chosen) >= max_domains:
                return chosen

    # 2. Oldest live domains past min_age_days
    cutoff = datetime.now(timezone.utc) - timedelta(days=min_age_days)
    stale: list[tuple[datetime, str]] = []
    for item in leaderboard:
        raw_ts = item.get("last_scanned")
        try:
            dt = (
                datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                if raw_ts
                else datetime.min.replace(tzinfo=timezone.utc)
            )
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            dt = datetime.min.replace(tzinfo=timezone.utc)
        if dt <= cutoff:
            stale.append((dt, str(item["domain"])))

    stale.sort(key=lambda pair: pair[0])
    for dt, domain in stale:
        norm = domain.lower().removeprefix("www.")
        if norm not in seen:
            seen.add(norm)
            chosen.append((domain, f"stale:{dt.date().isoformat()}"))
            if len(chosen) >= max_domains:
                break

    return chosen


def _submit_and_wait(base_url: str, domain: str, wait_timeout: int) -> str:
    body = urllib.parse.urlencode({"domain": domain}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/submit",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "aidar-refresh/1.0",
        },
    )

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect())
    try:
        opener.open(req, timeout=20)
    except urllib.error.HTTPError as exc:
        if exc.code not in (302, 303):
            return f"http_{exc.code}"

    deadline = time.monotonic() + wait_timeout
    while time.monotonic() < deadline:
        time.sleep(5)
        try:
            st = _get_json(
                f"{base_url}/api/scan-status/{urllib.parse.quote(domain, safe='')}"
            )
        except Exception:
            continue
        status = str(st.get("status") or "unknown")
        if status not in ("queued", "running"):
            return status
    return "timeout"


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh stale domains on live aidar.lol")
    parser.add_argument("--base-url", default="https://aidar.lol")
    parser.add_argument("--domains-file", type=Path, default=Path("domains.txt"))
    parser.add_argument("--max-domains", type=int, default=5)
    parser.add_argument("--min-age-days", type=int, default=7)
    parser.add_argument("--wait-timeout", type=int, default=180)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    leaderboard = _fetch_leaderboard(base_url)
    curated = _load_domains_file(args.domains_file)
    candidates = _pick_candidates(
        leaderboard,
        curated,
        min_age_days=args.min_age_days,
        max_domains=args.max_domains,
    )

    if not candidates:
        print("All curated and tracked domains are up to date.")
        return 0

    print(f"Selected {len(candidates)} domain(s) to refresh (corpus={len(leaderboard)}):")
    for domain, reason in candidates:
        print(f"  - {domain} ({reason})")

    if args.dry_run:
        return 0

    for domain, reason in candidates:
        print(f"Refreshing {domain} ({reason})...", flush=True)
        outcome = _submit_and_wait(base_url, domain, wait_timeout=args.wait_timeout)
        print(f"  -> {domain}: {outcome}", flush=True)
        time.sleep(3)

    return 0


if __name__ == "__main__":
    sys.exit(main())
