from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse
from xml.etree import ElementTree

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from aidar.core.exclusions import is_excluded, load_exclude_set
from aidar.db.database import get_connection
from aidar.db.queries import (
    count_domain_leaderboard,
    delete_domain,
    get_corpus_percentile,
    get_domain_extremes,
    get_domain_leaderboard,
    get_domain_scans,
    get_domain_stats,
    get_domain_trend,
    get_domains_last_scanned,
    get_global_stats,
    get_pattern_detail,
    get_pattern_stats,
    get_recent_scans,
    get_stale_urls,
    get_submissions,
    record_submission,
)
from aidar.models.config import AppConfig

DB_PATH = os.environ.get("AIDAR_DB", "aidar.db")
ADMIN_KEY = os.environ.get("AIDAR_ADMIN_KEY", "")

app = FastAPI(title="aidar.lol", docs_url=None, redoc_url=None)

BASE_DIR = Path(__file__).parent
REPO_DIR = BASE_DIR.parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")
SITE_URL = "https://aidar.lol"
templates.env.globals["SITE_URL"] = SITE_URL

# ── Score bands ──────────────────────────────────────────────────────────────
# One source of truth for colour and wording, taken from the scorer's own label
# thresholds (0-15 LIKELY HUMAN, 16-29 UNCERTAIN, 30+ LIKELY AI). The old
# templates coloured at 35/65 while labelling at 15/30, so a 25 showed green
# next to an UNCERTAIN label.
HUMAN_MAX = AppConfig.likely_human_threshold
AI_MIN = AppConfig.likely_ai_threshold


def score_band(score: float | int | None) -> str:
    """Aggregate 0-100 index -> 'human' | 'mixed' | 'ai'."""
    s = float(score or 0)
    if s <= HUMAN_MAX:
        return "human"
    if s >= AI_MIN:
        return "ai"
    return "mixed"


def norm_band(value: float | None) -> str:
    """Normalized 0-1 category/pattern score -> 'human' | 'mixed' | 'ai'."""
    v = float(value or 0)
    if v >= 0.65:
        return "ai"
    if v >= 0.35:
        return "mixed"
    return "human"


BAND_LABEL = {"human": "LIKELY HUMAN", "mixed": "UNCERTAIN", "ai": "LIKELY AI"}

# The editor's margin note on a domain, by band. Rotated by domain so a
# leaderboard of neighbours doesn't read as one canned line.
VERDICTS = {
    "human": [
        "Reads like a person. Probably a typo in here somewhere.",
        "Clean. A few em dashes, all of them earned.",
        "Nothing to flag. Someone still writes their own drafts.",
    ],
    "mixed": [
        "Some tells. Could be a person who reads a lot of LinkedIn.",
        "Hedged in places. Worth a second read.",
        "Half the drafts need a red pen. Half don't.",
    ],
    "ai": [
        "Delve detected. Tapestry suspected.",
        "It's not just a blog, it's a rich tapestry of em dashes.",
        "This one needs a red pen and a long walk.",
    ],
}


def verdict_for(domain: str, score: float | int | None) -> str:
    lines = VERDICTS[score_band(score)]
    return lines[sum(map(ord, domain)) % len(lines)]


templates.env.filters["band"] = score_band
templates.env.filters["nband"] = norm_band
templates.env.globals["BAND_LABEL"] = BAND_LABEL
templates.env.globals["HUMAN_MAX"] = HUMAN_MAX
templates.env.globals["AI_MIN"] = AI_MIN
templates.env.globals["style_version"] = hashlib.sha256(
    (BASE_DIR / "static" / "style.css").read_bytes()
).hexdigest()[:8]


def _trend_chart(trend: list[dict], width: int = 720, height: int = 180) -> dict | None:
    """Plot geometry for the score-over-time chart: one dot per dated article,
    a rolling mean line, and the two label thresholds as ruled lines."""
    rows = [r for r in trend if r.get("published_date") and r.get("score") is not None]
    if len(rows) < 2:
        return None
    rows = rows[-160:]
    pad_l, pad_r, pad_t, pad_b = 34, 10, 10, 24
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - pad_b
    top = max(AI_MIN + 10, max(int(r["score"]) for r in rows) + 5)

    def y(score: float) -> float:
        return round(pad_t + plot_h * (1 - min(score, top) / top), 1)

    n = len(rows)
    points = []
    for i, r in enumerate(rows):
        x = round(pad_l + plot_w * (i / (n - 1)), 1)
        title = r.get("title") or r.get("url") or ""
        points.append(
            {
                "x": x,
                "y": y(r["score"]),
                "band": score_band(r["score"]),
                "tip": f"{str(r['published_date'])[:10]} · {r['score']}/100 · {title}"[:160],
                "url": r.get("url"),
            }
        )
    window = max(3, n // 12)
    rolling = []
    for i in range(n):
        chunk = rows[max(0, i - window + 1) : i + 1]
        rolling.append(f"{points[i]['x']},{y(sum(c['score'] for c in chunk) / len(chunk))}")
    half = n // 2
    early = sum(r["score"] for r in rows[:half]) / max(half, 1)
    late = sum(r["score"] for r in rows[half:]) / max(n - half, 1)
    return {
        "width": width,
        "height": height,
        "points": points,
        "rolling": " ".join(rolling),
        "ai_y": y(AI_MIN),
        "human_y": y(HUMAN_MAX),
        "pad_l": pad_l,
        "right": width - pad_r,
        "bottom": height - pad_b,
        "first": str(rows[0]["published_date"])[:7],
        "last": str(rows[-1]["published_date"])[:7],
        "drift": round(late - early, 1),
        "count": n,
        "total": len(trend),
    }


def load_sources() -> list[dict]:
    """sources.yaml: the upstream lists and papers the patterns credit."""
    import yaml

    path = Path(os.environ.get("AIDAR_SOURCES", REPO_DIR / "sources.yaml"))
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return []
    return [s for s in data.get("sources") or [] if isinstance(s, dict) and s.get("id")]


def _pattern_sources(pattern_id: str) -> list[dict]:
    return [s for s in load_sources() if pattern_id in (s.get("derived_patterns") or [])]

# In-memory scan status (per-dyno). NOTE: on Heroku without Postgres,
# scans are written to an ephemeral SQLite and won't survive a dyno restart.
# Add DATABASE_URL (Heroku Postgres) to make web-triggered scans persistent.
_scan_status: dict[str, str] = {}
_scan_summaries: dict[str, dict] = {}
_scan_progress: dict[str, dict] = {}
_scan_last_completed: dict[str, float] = {}  # domain → unix timestamp

RATE_LIMIT_SECONDS = 60 * 60 * 6  # 6 hours between web-triggered rescans
WEB_SCAN_LIMIT = 100
WEB_SCAN_CONCURRENCY = 2
_scan_semaphores: dict[int, asyncio.Semaphore] = {}

# Lazy-loaded analyzer singleton (loaded once at first scan request)
_analyzer = None
_analyzer_config = None


def _get_scan_semaphore() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = _scan_semaphores.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(WEB_SCAN_CONCURRENCY)
        _scan_semaphores[loop_id] = sem
    return sem


def _alt_domain(domain: str) -> str:
    return domain[4:] if domain.startswith("www.") else f"www.{domain}"


_exclude_cache: tuple[Path, float, set[str]] | None = None


def _excluded_domains() -> set[str]:
    """Opted-out domains from domain_exclude.txt (AIDAR_EXCLUDE_FILE), cached by mtime."""
    global _exclude_cache
    path = Path(os.environ.get("AIDAR_EXCLUDE_FILE", REPO_DIR / "domain_exclude.txt"))
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return set()
    if _exclude_cache is None or _exclude_cache[:2] != (path, mtime):
        _exclude_cache = (path, mtime, load_exclude_set(path))
    return _exclude_cache[2]


def _domain_excluded(domain: str) -> bool:
    return is_excluded(domain, _excluded_domains())


def _resolve_domain_stats(conn, domain: str) -> tuple[str, dict]:
    if _domain_excluded(domain):
        return domain, {"scans": 0}
    stats = get_domain_stats(conn, domain)
    if stats.get("scans", 0) > 0:
        return domain, stats
    alt = _alt_domain(domain)
    alt_stats = get_domain_stats(conn, alt)
    if alt_stats.get("scans", 0) > 0:
        return alt, alt_stats
    return domain, stats


def _current_pattern_signatures() -> dict[str, tuple[int, str]]:
    analyzer, _ = _get_analyzer()
    return {p.id: (p.version, p.fingerprint()) for p in analyzer.registry.all_patterns()}


def _domain_stale_urls(conn, domain: str) -> list[str]:
    if not hasattr(conn, "execute"):
        return []
    analyzer, _ = _get_analyzer()
    if not hasattr(analyzer, "registry"):
        return []
    host = urlparse(domain if "://" in domain else f"https://{domain}").netloc or domain
    sigs = {p.id: (p.version, p.fingerprint()) for p in analyzer.registry.all_patterns()}
    stale = list(get_stale_urls(conn, sigs, domain=host))
    alt = _alt_domain(host)
    if alt != host:
        for url in get_stale_urls(conn, sigs, domain=alt):
            if url not in stale:
                stale.append(url)
    return stale


def _scan_status_for(domain: str) -> str | None:
    return _scan_status.get(domain) or _scan_status.get(_alt_domain(domain))


def _normalize_submitted_domain(value: str) -> str:
    candidate = value.strip()
    parsed = urlparse(candidate if "://" in candidate else f"//{candidate}")
    # Drop any "user:password@" so logins and email addresses are never stored.
    return parsed.netloc.rpartition("@")[2].lower().rstrip(".")


def _get_analyzer():
    global _analyzer, _analyzer_config
    if _analyzer is None:
        from aidar.core.analyzer import Analyzer
        from aidar.models.config import AppConfig
        from aidar.patterns.loader import (
            default_patterns_dir,
            load_patterns,
            load_weight_config,
        )
        from aidar.patterns.registry import PatternRegistry

        pd_env = os.environ.get("AIDAR_PATTERNS_DIR")
        pd = Path(pd_env) if pd_env else (default_patterns_dir() or REPO_DIR / "patterns")
        patterns = load_patterns(pd)
        weights = load_weight_config(pd)
        registry = PatternRegistry(patterns)
        _analyzer = Analyzer(registry)
        _analyzer_config = AppConfig(patterns_dir=str(pd), weights=weights)
    return _analyzer, _analyzer_config


async def _run_domain_scan(
    domain: str,
    limit: int = WEB_SCAN_LIMIT,
    discovery_timeout: float | None = None,
    rescan_stale: bool = True,
) -> None:
    """Background task: discover → include stale URLs → filter → scan → store results."""
    from aidar.core.discovery import DEFAULT_DISCOVERY_TIMEOUT, _normalize_domain, discover_urls
    from aidar.core.ingestion import ScanSummary, filter_prose_urls, scan_urls
    from aidar.db.queries import store_result, url_already_scanned

    timeout = DEFAULT_DISCOVERY_TIMEOUT if discovery_timeout is None else discovery_timeout

    async with _get_scan_semaphore():
        _scan_status[domain] = "running"
        _scan_progress[domain] = {"phase": "discovering", "total": 0, "completed": 0, "saved": 0}
        try:
            base_url = _normalize_domain(domain)
            conn = get_conn()
            skip = ("/tag/", "/page/", "/author/", "/category/")
            existing_urls: set[str] = set()
            if hasattr(conn, "execute"):
                host = urlparse(base_url).netloc or domain
                alt = _alt_domain(host)
                existing_urls = {
                    row[0]
                    for row in conn.execute(
                        "SELECT url FROM scans WHERE domain IN (?, ?) AND url IS NOT NULL",
                        (host, alt),
                    ).fetchall()
                }
                exclude_fn = existing_urls.__contains__
            else:
                exclude_fn = lambda u: url_already_scanned(conn, u)  # noqa: E731

            discovery = await asyncio.to_thread(
                discover_urls,
                domain,
                limit=limit,
                timeout=timeout,
                skip_patterns=skip,
                exclude=exclude_fn,
            )
            urls = list(discovery.urls)
            stale_urls = _domain_stale_urls(conn, domain) if rescan_stale else []
            if stale_urls:
                seen_urls = set(urls)
                for stale_url in stale_urls:
                    if stale_url not in seen_urls:
                        seen_urls.add(stale_url)
                        urls.append(stale_url)

            summary = ScanSummary(discovered=len(discovery.urls) + discovery.excluded_count)
            if discovery.excluded_count:
                summary.filtered += discovery.excluded_count
                summary.reasons["already_scanned"] += discovery.excluded_count
            if not urls:
                _scan_summaries[domain] = summary.as_dict()
                _scan_status[domain] = "done" if discovery.excluded_count > 0 else "error:no_urls"
                _scan_last_completed[domain] = time.time()
                return

            filtered = filter_prose_urls(urls, base_url=base_url)
            urls = filtered.kept
            summary.record_rejections(filtered.rejected)
            if len(urls) > limit:
                deferred = len(urls) - limit
                summary.filtered += deferred
                summary.reasons["limit"] += deferred
                urls = urls[:limit]
            if not urls:
                _scan_summaries[domain] = summary.as_dict()
                _scan_status[domain] = "done"
                _scan_last_completed[domain] = time.time()
                return

            analyzer, config = _get_analyzer()
            _scan_progress[domain] = {
                "phase": "reading",
                "total": len(urls),
                "completed": 0,
                "saved": 0,
            }

            def _on_progress(completed: int, total: int, saved: int) -> None:
                _scan_progress[domain] = {
                    "phase": "reading",
                    "total": total,
                    "completed": completed,
                    "saved": saved,
                }

            outcomes = await scan_urls(
                urls, analyzer, config, concurrency=5, on_progress=_on_progress
            )
            _scan_progress[domain] = {
                "phase": "saving",
                "total": len(urls),
                "completed": len(urls),
                "saved": sum(1 for o in outcomes if o.result is not None),
            }
            summary.record_outcomes(outcomes)
            for outcome in outcomes:
                if outcome.result is not None:
                    store_result(conn, outcome.result)

            _scan_summaries[domain] = summary.as_dict()
            _scan_progress[domain] = {
                "phase": "done",
                "total": len(urls),
                "completed": len(urls),
                "saved": summary.saved,
            }
            _scan_status[domain] = "done"
            _scan_last_completed[domain] = time.time()
        except Exception:
            _scan_status[domain] = "error"
            _scan_progress.pop(domain, None)


def get_conn():
    return get_connection(DB_PATH)


def _read_only() -> bool:
    """Whether this web process must reject all mutating routes."""
    return os.environ.get("AIDAR_READ_ONLY", "").strip().lower() in {"1", "true", "yes", "on"}


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    conn = get_conn()
    conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "read_only": "true" if _read_only() else "false"}


def _index_context(
    request: Request, q: str = "", page: int = 1, limit: int = 200, label: str = ""
) -> dict:
    page = max(page, 1)
    limit = max(1, min(limit, 500))
    conn = get_conn()
    label_filter = label or None
    excluded = _excluded_domains()
    total_domains = count_domain_leaderboard(conn, label_filter, exclude=excluded)
    leaderboard = get_domain_leaderboard(
        conn,
        limit=limit,
        offset=(page - 1) * limit,
        label_filter=label_filter,
        sort="alpha",
        exclude=excluded,
    )
    return {
        "request": request,
        "leaderboard": leaderboard,
        "stats": get_global_stats(conn),
        "q": q,
        "label": label,
        "page": page,
        "limit": limit,
        "total_domains": total_domains,
        "total_pages": max((total_domains + limit - 1) // limit, 1),
        "read_only": _read_only(),
    }


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, q: str = "", page: int = 1, limit: int = 200, label: str = ""):
    allowed_labels = {"LIKELY AI", "UNCERTAIN", "LIKELY HUMAN"}
    if label and label not in allowed_labels:
        raise HTTPException(status_code=400, detail="Invalid label filter")
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context=_index_context(request, q=q, page=page, limit=limit, label=label),
    )


@app.post("/submit", response_class=HTMLResponse)
async def submit_site(request: Request, background_tasks: BackgroundTasks):
    from fastapi.responses import RedirectResponse

    if _read_only():
        raise HTTPException(status_code=403, detail="Read-only web replica")
    form = await request.form()
    domain = _normalize_submitted_domain(str(form.get("domain", "")))
    if not domain:
        context = _index_context(request)
        context["submit_error"] = "Enter a domain, like example.com."
        return templates.TemplateResponse(
            request=request, name="index.html", context=context, status_code=400
        )

    if _domain_excluded(domain):
        context = _index_context(request)
        context["submit_error"] = (
            f"{domain} has opted out and is not scanned. See the about page for details."
        )
        return templates.TemplateResponse(
            request=request, name="index.html", context=context, status_code=403
        )

    conn = get_conn()
    # scripts/refresh_live.py submits domains every day; only visitors are of interest.
    if not request.headers.get("user-agent", "").startswith("aidar-refresh/"):
        record_submission(conn, domain)
    resolved, stats = _resolve_domain_stats(conn, domain)
    target_domain = resolved if stats.get("scans", 0) > 0 else domain

    # Rate limit: already in flight?
    if _scan_status_for(target_domain) in ("queued", "running"):
        return RedirectResponse(url=f"/domain/{target_domain}", status_code=303)

    # Rate limit: scanned too recently (in-memory)
    last = max(
        _scan_last_completed.get(target_domain, 0),
        _scan_last_completed.get(_alt_domain(target_domain), 0),
    )
    if time.time() - last < RATE_LIMIT_SECONDS:
        return RedirectResponse(url=f"/domain/{target_domain}", status_code=303)

    # Rate limit: check DB for recent scan unless pages are stale against current patterns
    has_stale = bool(_domain_stale_urls(conn, target_domain))
    if stats.get("latest") and not has_stale:
        try:
            latest_dt = datetime.fromisoformat(stats["latest"].replace("Z", "+00:00"))
            age_s = (datetime.now(UTC) - latest_dt).total_seconds()
            if age_s < RATE_LIMIT_SECONDS:
                return RedirectResponse(url=f"/domain/{target_domain}", status_code=303)
        except Exception:
            pass

    _scan_status[target_domain] = "queued"
    _scan_progress[target_domain] = {"phase": "queued", "total": 0, "completed": 0, "saved": 0}
    background_tasks.add_task(_run_domain_scan, target_domain)
    return RedirectResponse(url=f"/domain/{target_domain}", status_code=303)


@app.get("/domain/{domain:path}", response_class=HTMLResponse)
async def domain_page(request: Request, domain: str, sort: str = "recent"):
    from fastapi.responses import RedirectResponse

    conn = get_conn()
    resolved, stats = _resolve_domain_stats(conn, domain)
    if resolved != domain and stats.get("scans", 0) > 0:
        qs = f"?sort={sort}" if sort != "recent" else ""
        return RedirectResponse(url=f"/domain/{resolved}{qs}", status_code=302)
    scan_status = _scan_status_for(domain)
    if _domain_excluded(domain):
        return templates.TemplateResponse(
            request=request,
            name="domain_missing.html",
            context={
                "request": request,
                "domain": domain,
                "scan_status": None,
                "excluded": True,
                "read_only": _read_only(),
            },
            status_code=404,
        )
    if stats.get("scans", 0) == 0:
        status_code = 200 if scan_status in ("queued", "running") else 404
        return templates.TemplateResponse(
            request=request,
            name="domain_missing.html",
            context={
                "request": request,
                "domain": domain,
                "scan_status": scan_status,
                "read_only": _read_only(),
            },
            status_code=status_code,
        )
    sort = sort if sort in ("recent", "highest", "lowest") else "recent"
    scans = get_domain_scans(conn, domain, limit=200, sort=sort)
    trend = get_domain_trend(conn, domain)
    percentile = get_corpus_percentile(conn, int(stats.get("avg_score", 0)))
    top_pages, bottom_pages = get_domain_extremes(conn, domain, n=5)

    for scan in scans:
        try:
            scan["categories"] = json.loads(scan.get("score_json") or "{}")
        except Exception:
            scan["categories"] = {}

    analyzer, _ = _get_analyzer()
    pattern_catalog = {pattern.id: pattern for pattern in analyzer.registry.all_patterns()}
    domain_pattern_values: dict[str, list[float]] = {}
    for scan in scans:
        for pattern in scan.get("patterns", []):
            domain_pattern_values.setdefault(pattern["pattern_id"], []).append(
                float(pattern.get("norm_score") or 0.0)
            )
    strongest_patterns = [
        {
            "id": pattern_id,
            "name": pattern_catalog[pattern_id].name if pattern_id in pattern_catalog else pattern_id,
            "avg_score": round(sum(values) / len(values), 3),
            "version": pattern_catalog[pattern_id].version if pattern_id in pattern_catalog else None,
        }
        for pattern_id, values in sorted(
            domain_pattern_values.items(),
            key=lambda item: (-sum(item[1]) / len(item[1]), item[0]),
        )[:8]
    ]

    stale_count = len(_domain_stale_urls(conn, domain))
    last_completed = max(
        _scan_last_completed.get(domain, 0),
        _scan_last_completed.get(_alt_domain(domain), 0),
    )
    recently_rescanned = (time.time() - last_completed) < RATE_LIMIT_SECONDS
    is_old = False
    if stats.get("latest"):
        try:
            latest_dt = datetime.fromisoformat(stats["latest"].replace("Z", "+00:00"))
            is_old = (datetime.now(UTC) - latest_dt).total_seconds() >= RATE_LIMIT_SECONDS
        except Exception:
            is_old = True
    can_rescan = (
        not _read_only()
        and scan_status not in ("queued", "running")
        and not recently_rescanned
        and (stale_count > 0 or is_old)
    )

    return templates.TemplateResponse(
        request=request,
        name="domain.html",
        context={
            "request": request,
            "domain": domain,
            "stats": stats,
            "scans": scans,
            "trend": trend,
            "percentile": percentile,
            "top_pages": top_pages,
            "bottom_pages": bottom_pages,
            "strongest_patterns": strongest_patterns,
            "category_avgs": _category_averages(scans[:20]),
            "chart": _trend_chart(trend),
            "verdict": verdict_for(domain, stats.get("avg_score")),
            "sort": sort,
            "admin_key_set": bool(ADMIN_KEY),
            "read_only": _read_only(),
            "scan_status": scan_status,
            "stale_count": stale_count,
            "can_rescan": can_rescan,
        },
    )


CATEGORY_ORDER = ["tropes", "phrases", "punctuation", "structure", "vocabulary", "emoji"]
CATEGORY_BLURB = {
    "tropes": "stock rhetorical moves",
    "phrases": "hedges and idioms",
    "punctuation": "em dashes and friends",
    "structure": "bullets, headers, rhythm",
    "vocabulary": "word choice and register",
    "emoji": "emoji density",
}
templates.env.globals["CATEGORY_BLURB"] = CATEGORY_BLURB


def _category_averages(scans: list[dict]) -> list[dict]:
    """Average category scores over recent scans, in a fixed display order."""
    out = []
    for cat in CATEGORY_ORDER:
        vals = [
            float(s["categories"][cat])
            for s in scans
            if isinstance(s.get("categories"), dict) and cat in s["categories"]
        ]
        if vals:
            out.append({"name": cat, "value": sum(vals) / len(vals)})
    return out


def _check_admin_key(key: str) -> None:
    if not ADMIN_KEY:
        raise HTTPException(status_code=403, detail="Admin key not configured.")
    if key != ADMIN_KEY:
        raise HTTPException(status_code=403, detail="Invalid admin key.")


@app.get("/admin/submissions", response_class=HTMLResponse)
async def admin_submissions_form(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="submissions.html",
        context={"request": request, "submissions": None},
    )


@app.post("/admin/submissions", response_class=HTMLResponse)
async def admin_submissions(request: Request):
    form = await request.form()
    _check_admin_key(str(form.get("admin_key", "")))
    return templates.TemplateResponse(
        request=request,
        name="submissions.html",
        context={"request": request, "submissions": get_submissions(get_conn())},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/admin/delete-domain", response_class=HTMLResponse)
async def admin_delete_domain(request: Request):
    from fastapi.responses import RedirectResponse

    if _read_only():
        raise HTTPException(status_code=403, detail="Read-only web replica")
    form = await request.form()
    _check_admin_key(str(form.get("admin_key", "")))
    domain = str(form.get("domain", "")).strip()
    if not domain:
        raise HTTPException(status_code=400, detail="No domain specified.")
    deleted = delete_domain(get_conn(), domain)
    return RedirectResponse(url=f"/?deleted={domain}&rows={deleted}", status_code=303)


@app.get("/patterns", response_class=HTMLResponse)
async def patterns_page(request: Request):
    conn = get_conn()
    pattern_stats = get_pattern_stats(conn)
    global_stats = get_global_stats(conn)

    # Build a lookup from pattern_id → PatternDef for the template
    analyzer, _ = _get_analyzer()
    catalog: dict[str, dict] = {}
    for pat in analyzer.registry.all_patterns():
        catalog[pat.id] = {
            "name": pat.name,
            "description": pat.description,
            "category": pat.category,
            "detection_type": pat.detection_type,
            "version": pat.version,
            "severity": pat.severity,
        }

    # Group every loaded pattern by category; attach corpus stats where they exist.
    observed = {p["pattern_id"]: p for p in pattern_stats}
    groups = []
    for cat in CATEGORY_ORDER:
        rows = []
        for pid, meta in catalog.items():
            if meta["category"] != cat:
                continue
            seen = observed.get(pid)
            rows.append(
                {
                    "id": pid,
                    **meta,
                    "avg_score": seen["avg_score"] if seen else None,
                    "occurrences": seen["occurrences"] if seen else 0,
                }
            )
        rows.sort(key=lambda r: (r["avg_score"] is None, -(r["avg_score"] or 0), r["id"]))
        if rows:
            groups.append({"name": cat, "patterns": rows})

    return templates.TemplateResponse(
        request=request,
        name="patterns.html",
        context={
            "request": request,
            "groups": groups,
            "has_observations": bool(pattern_stats),
            "pattern_count": len(catalog),
            "stats": global_stats,
        },
    )


def _signal_sample(pattern) -> dict:  # noqa: ANN001 - PatternDef
    """What the detector looks for, in a form a reader can scan: sample terms or
    regexes, the per-N-words rate, and the low/high normalisation thresholds."""
    params = pattern.params or {}
    terms = params.get("terms") or []
    regexes = params.get("patterns") or []
    return {
        "terms": [str(t) for t in terms[:18]],
        "terms_more": max(len(terms) - 18, 0),
        "regexes": [str(r) for r in regexes[:6]],
        "regexes_more": max(len(regexes) - 6, 0),
        "metric": params.get("metric"),
        "per_n_words": params.get("per_n_words"),
        "low": params.get("threshold_low"),
        "high": params.get("threshold_high"),
    }


@app.get("/patterns/{pattern_id}", response_class=HTMLResponse)
async def pattern_detail_page(request: Request, pattern_id: str):
    analyzer, _ = _get_analyzer()
    pattern = analyzer.registry.get_pattern(pattern_id)
    if pattern is None:
        raise HTTPException(status_code=404, detail="Unknown pattern")
    conn = get_conn()
    detail = get_pattern_detail(conn, pattern_id)
    return templates.TemplateResponse(
        request=request,
        name="pattern_detail.html",
        context={
            "request": request,
            "pattern": pattern,
            "detail": detail,
            "references": pattern.references,
            "sources": _pattern_sources(pattern_id),
            "signal": _signal_sample(pattern),
        },
    )


@app.get("/sources", response_class=HTMLResponse)
async def sources_page(request: Request):
    analyzer, _ = _get_analyzer()
    names = {p.id: p.name for p in analyzer.registry.all_patterns()}
    sources = load_sources()
    for s in sources:
        s["patterns"] = [
            {"id": pid, "name": names.get(pid, pid)} for pid in s.get("derived_patterns") or []
        ]
    sources.sort(key=lambda s: (-len(s["patterns"]), str(s.get("name", s["id"])).lower()))
    return templates.TemplateResponse(
        request=request,
        name="sources.html",
        context={"request": request, "sources": sources},
    )


SAMPLE_DRAFT = (
    "In today's fast-paced digital landscape, it's worth noting that we must delve into "
    "the rich tapestry of modern software engineering — and it's not just a trend, it's a "
    "fundamental shift in how teams build, ship, and scale resilient systems.\n\n"
    "Here's the kicker: the old playbook no longer works. Organizations that embrace "
    "clarity, velocity, and craft don't just survive — they thrive. "
    "Ultimately, the key takeaway is simple: the future belongs to builders who care."
)


def _find_redpen_highlights(text: str, registry, firing_ids: set[str], max_marks: int = 24) -> list[dict]:
    """Locate concrete character spans in text matching firing frequency/regex patterns."""
    candidates: list[tuple[int, int, str, str, str]] = []
    for pat in registry.all_patterns():
        if pat.id not in firing_ids:
            continue
        params = pat.params or {}
        if pat.detection_type == "frequency":
            terms = params.get("terms") or []
            mode = params.get("match_mode", "contains")
            for term in terms:
                t = str(term).strip()
                if not t:
                    continue
                escaped = re.escape(t)
                pattern = rf"\b{escaped}\b" if mode == "word_boundary" else escaped
                for match in re.finditer(pattern, text, re.IGNORECASE):
                    candidates.append((match.start(), match.end(), pat.id, pat.name, pat.category))
                    if len(candidates) > 250:
                        break
        elif pat.detection_type == "regex":
            for raw_rx in params.get("patterns") or []:
                try:
                    for match in re.finditer(str(raw_rx), text, re.IGNORECASE | re.MULTILINE):
                        if match.end() > match.start():
                            candidates.append(
                                (match.start(), match.end(), pat.id, pat.name, pat.category)
                            )
                            if len(candidates) > 250:
                                break
                except re.error:
                    continue
        elif pat.id == "em_dash_overuse":
            for match in re.finditer(r"\s?[—–]\s?", text):
                candidates.append((match.start(), match.end(), pat.id, pat.name, pat.category))

    # Prefer earlier spans; for identical starts, prefer the longer match.
    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    chosen: list[dict] = []
    cursor = 0
    for start, end, pid, pname, cat in candidates:
        if start < cursor or end <= start:
            continue
        chosen.append(
            {
                "num": len(chosen) + 1,
                "start": start,
                "end": end,
                "pattern_id": pid,
                "pattern_name": pname,
                "category": cat,
                "excerpt": text[start:end].strip()[:80],
            }
        )
        cursor = end
        if len(chosen) >= max_marks:
            break
    return chosen


def _load_domain_comparison_side(conn, raw_domain: str) -> dict | None:
    domain = _normalize_submitted_domain(raw_domain)
    if not domain:
        return None
    resolved, stats = _resolve_domain_stats(conn, domain)
    if stats.get("scans", 0) == 0:
        return {"domain": domain, "found": False}
    scans = get_domain_scans(conn, resolved, limit=100, sort="recent")
    for scan in scans:
        try:
            scan["categories"] = json.loads(scan.get("score_json") or "{}")
        except Exception:
            scan["categories"] = {}
    analyzer, _ = _get_analyzer()
    pattern_catalog = {p.id: p for p in analyzer.registry.all_patterns()}
    pvals: dict[str, list[float]] = {}
    for scan in scans:
        for pat in scan.get("patterns", []):
            pvals.setdefault(pat["pattern_id"], []).append(float(pat.get("norm_score") or 0.0))
    strongest = [
        {
            "id": pid,
            "name": pattern_catalog[pid].name if pid in pattern_catalog else pid,
            "avg_score": round(sum(vals) / len(vals), 3),
        }
        for pid, vals in sorted(pvals.items(), key=lambda item: (-sum(item[1]) / len(item[1]), item[0]))[:6]
    ]
    cat_list = _category_averages(scans[:20])
    return {
        "domain": resolved,
        "found": True,
        "stats": stats,
        "score": int(stats.get("avg_score", 0)),
        "band": score_band(stats.get("avg_score")),
        "verdict": verdict_for(resolved, stats.get("avg_score")),
        "categories": {c["name"]: c["value"] for c in cat_list},
        "strongest": strongest,
    }


@app.get("/paste", response_class=HTMLResponse)
async def paste_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="paste.html",
        context={"request": request, "sample_draft": SAMPLE_DRAFT},
    )


@app.post("/api/analyze-text")
async def api_analyze_text(request: Request):
    from aidar.core.fetcher import count_markdown_words
    from aidar.core.scorer import compute_aggregate

    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Expected JSON body with 'text'") from exc

    text = str(payload.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Paste at least a few sentences to analyze.")
    if len(text) > 50_000:
        text = text[:50_000]

    word_count = count_markdown_words(text)
    if word_count < 10:
        raise HTTPException(status_code=400, detail="Need at least 10 words to score a draft.")

    analyzer, config = _get_analyzer()
    sv = analyzer.run(text, word_count)
    agg = compute_aggregate(sv, config, word_count=word_count)
    pat_catalog = {p.id: p for p in analyzer.registry.all_patterns()}
    firing = sorted(
        [r for r in sv.pattern_results if r.normalized_score > 0],
        key=lambda r: (-r.normalized_score, r.pattern_id),
    )
    firing_ids = {r.pattern_id for r in firing}
    highlights = _find_redpen_highlights(text, analyzer.registry, firing_ids)
    band = score_band(agg.aggregate_score)
    return {
        "score": agg.aggregate_score,
        "band": band,
        "label": BAND_LABEL[band],
        "verdict": verdict_for(text[:40], agg.aggregate_score),
        "word_count": word_count,
        "short_warning": word_count < 100,
        "categories": [
            {
                "name": cat,
                "blurb": CATEGORY_BLURB.get(cat, ""),
                "value": round(float(sv.as_dict().get(cat, 0.0)), 3),
                "band": norm_band(sv.as_dict().get(cat, 0.0)),
            }
            for cat in CATEGORY_ORDER
        ],
        "firing_patterns": [
            {
                "id": r.pattern_id,
                "name": pat_catalog[r.pattern_id].name if r.pattern_id in pat_catalog else r.pattern_id,
                "category": r.category,
                "score": round(r.normalized_score, 3),
                "band": norm_band(r.normalized_score),
                "raw_value": round(r.raw_value, 2),
            }
            for r in firing
        ],
        "highlights": highlights,
    }


@app.get("/compare", response_class=HTMLResponse)
async def compare_page(request: Request, a: str = "", b: str = ""):
    conn = get_conn()
    all_domains = [
        row["domain"]
        for row in conn.execute(
            "SELECT DISTINCT domain FROM scans WHERE domain != '' ORDER BY domain ASC"
        ).fetchall()
    ]
    left = _load_domain_comparison_side(conn, a) if a.strip() else None
    right = _load_domain_comparison_side(conn, b) if b.strip() else None
    category_rows = []
    if left and left.get("found") and right and right.get("found"):
        for cat in CATEGORY_ORDER:
            lv = float(left["categories"].get(cat, 0.0))
            rv = float(right["categories"].get(cat, 0.0))
            category_rows.append(
                {
                    "name": cat,
                    "blurb": CATEGORY_BLURB.get(cat, ""),
                    "left": lv,
                    "right": rv,
                    "delta": round(lv - rv, 2),
                }
            )
    return templates.TemplateResponse(
        request=request,
        name="compare.html",
        context={
            "request": request,
            "a": a.strip(),
            "b": b.strip(),
            "left": left,
            "right": right,
            "category_rows": category_rows,
            "domains": all_domains,
        },
    )


@app.get("/methodology")
async def methodology():
    from fastapi.responses import RedirectResponse

    return RedirectResponse(url="/about#methodology", status_code=301)


@app.get("/about", response_class=HTMLResponse)
async def about(request: Request):
    return templates.TemplateResponse(request=request, name="about.html", context={"request": request})


@app.get("/api/leaderboard")
async def api_leaderboard(limit: int = 100, offset: int = 0, label: str | None = None):
    allowed_labels = {"LIKELY AI", "UNCERTAIN", "LIKELY HUMAN"}
    if label and label not in allowed_labels:
        raise HTTPException(status_code=400, detail="Invalid label filter")
    limit = max(1, min(limit, 100))
    offset = max(offset, 0)
    conn = get_conn()
    excluded = _excluded_domains()
    items = get_domain_leaderboard(
        conn, limit=limit, offset=offset, label_filter=label, exclude=excluded
    )
    total = count_domain_leaderboard(conn, label, exclude=excluded)
    return {
        "items": items,
        "limit": limit,
        "offset": offset,
        "total": total,
        "next_offset": offset + limit if offset + limit < total else None,
    }


@app.get("/api/docs")
async def api_docs() -> dict:
    """Machine-readable public API contract for lightweight consumers."""
    return {
        "version": "1",
        "description": "Aidar stylistic trend index; not an authorship verdict.",
        "endpoints": {
            "/api/leaderboard": {
                "method": "GET",
                "params": {"limit": "1-100", "offset": "0+", "label": ["LIKELY AI", "UNCERTAIN", "LIKELY HUMAN"]},
                "response": "{items, limit, offset, total, next_offset}",
            },
            "/api/domain/{domain}": {
                "method": "GET",
                "response": "{stats, scans}; scans include pattern evidence and scorer metadata",
            },
            "/api/scan-status/{domain}": {"method": "GET", "response": "{domain, status, summary}"},
            "/feed.xml": {"method": "GET", "response": "RSS 2.0 (bounded recent scans)"},
        },
        "limits": {"leaderboard_default": 100, "leaderboard_max": 100, "feed_max": 50},
    }


@app.get("/robots.txt")
async def robots() -> Response:
    """Cloudflare adds its own crawler rules above this."""
    return Response(
        f"User-agent: *\nAllow: /\n\nSitemap: {SITE_URL}/sitemap.xml\n", media_type="text/plain"
    )


@app.get("/sitemap.xml")
async def sitemap() -> Response:
    """List every page worth indexing."""
    root = ElementTree.Element("urlset", {"xmlns": "http://www.sitemaps.org/schemas/sitemap/0.9"})

    def add(path: str, last_changed: str | None = None) -> None:
        entry = ElementTree.SubElement(root, "url")
        ElementTree.SubElement(entry, "loc").text = f"{SITE_URL}{path}"
        if last_changed:
            ElementTree.SubElement(entry, "lastmod").text = last_changed[:10]

    for path in ("/", "/about", "/patterns", "/sources", "/compare", "/paste"):
        add(path)
    analyzer, _ = _get_analyzer()
    for pattern in analyzer.registry.all_patterns():
        add(f"/patterns/{pattern.id}")
    for domain, last_scanned in get_domains_last_scanned(get_conn()):
        if not _domain_excluded(domain):
            add(f"/domain/{domain}", last_scanned)
    return Response(
        ElementTree.tostring(root, encoding="utf-8", xml_declaration=True),
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/feed.xml")
async def feed() -> Response:
    """Return a bounded RSS feed of recently persisted page scans."""
    conn = get_conn()
    root = ElementTree.Element(
        "rss",
        {"version": "2.0", "xmlns:atom": "http://www.w3.org/2005/Atom"},
    )
    channel = ElementTree.SubElement(root, "channel")
    ElementTree.SubElement(channel, "title").text = "aidar.lol recent scans"
    ElementTree.SubElement(channel, "link").text = "https://aidar.lol/"
    ElementTree.SubElement(channel, "description").text = "Recent stylistic index scans"
    excluded = _excluded_domains()
    recent = [
        item
        for item in get_recent_scans(conn, limit=200)
        if not is_excluded(str(item.get("domain") or ""), excluded)
    ]
    for item in recent[:50]:
        entry = ElementTree.SubElement(channel, "item")
        title = item.get("title") or item.get("url") or item.get("domain") or "Aidar scan"
        ElementTree.SubElement(entry, "title").text = str(title)
        url = item.get("url")
        if url:
            ElementTree.SubElement(entry, "link").text = str(url)
            ElementTree.SubElement(entry, "guid", {"isPermaLink": "true"}).text = str(url)
        ElementTree.SubElement(entry, "description").text = (
            f"{item.get('domain', '')}: stylistic index {item.get('score', '—')} "
            f"({item.get('label', 'UNCERTAIN')})"
        )
        scanned_at = item.get("scanned_at")
        if scanned_at:
            try:
                parsed = datetime.fromisoformat(str(scanned_at).replace("Z", "+00:00"))
                ElementTree.SubElement(entry, "pubDate").text = parsed.strftime(
                    "%a, %d %b %Y %H:%M:%S %z"
                )
            except ValueError:
                pass
    body = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    return Response(
        content=body,
        media_type="application/rss+xml",
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.get("/api/domain/{domain:path}")
async def api_domain(domain: str):
    conn = get_conn()
    resolved, stats = _resolve_domain_stats(conn, domain)
    if stats.get("scans", 0) == 0:
        raise HTTPException(status_code=404)
    scans = get_domain_scans(conn, resolved)
    for scan in scans:
        try:
            scan["score_vector"] = json.loads(scan.get("score_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            scan["score_vector"] = {}
        scan.pop("score_json", None)
    return {
        "api_version": "1",
        "description": "Aidar stylistic trend index; not an authorship verdict.",
        "stats": stats,
        "scans": scans,
        "limits": {"scan_rows": 100},
    }


@app.get("/api/scan-status/{domain:path}")
async def api_scan_status(domain: str):
    conn = get_conn()
    resolved, stats = _resolve_domain_stats(conn, domain)
    status = _scan_status_for(domain) or "unknown"
    summary = _scan_summaries.get(domain) or _scan_summaries.get(_alt_domain(domain))
    progress = _scan_progress.get(domain) or _scan_progress.get(_alt_domain(domain))
    return {
        "domain": resolved if stats.get("scans", 0) > 0 else domain,
        "status": status,
        "scans": stats.get("scans", 0),
        "progress": progress,
        "summary": summary,
    }


@app.get("/badge/{domain:path}")
async def badge(domain: str):
    """SVG badge for embedding: ![aidar](https://aidar.lol/badge/example.com)"""
    conn = get_conn()
    _, stats = _resolve_domain_stats(conn, domain)

    if stats.get("scans", 0) == 0:
        right_text = "no data"
        color = "#9f9f9f"
    else:
        avg = stats["avg_score"]
        right_text = f"{avg}/100"
        color = {"ai": "#c8102e", "mixed": "#b7791f", "human": "#2f7d5b"}[score_band(avg)]

    left = "aidar"
    lw = len(left) * 7 + 10  # approx pixel width of left label
    rw = len(right_text) * 7 + 10
    total = lw + rw
    lx = lw // 2
    rx = lw + rw // 2

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{total}" height="20">
  <linearGradient id="s" x2="0" y2="100%">
    <stop offset="0" stop-color="#bbb" stop-opacity=".1"/>
    <stop offset="1" stop-opacity=".1"/>
  </linearGradient>
  <clipPath id="r"><rect width="{total}" height="20" rx="3" fill="#fff"/></clipPath>
  <g clip-path="url(#r)">
    <rect width="{lw}" height="20" fill="#555"/>
    <rect x="{lw}" width="{rw}" height="20" fill="{color}"/>
    <rect width="{total}" height="20" fill="url(#s)"/>
  </g>
  <g fill="#fff" text-anchor="middle" font-family="DejaVu Sans,Verdana,Geneva,sans-serif" font-size="11">
    <text x="{lx}" y="15" fill="#010101" fill-opacity=".3">{left}</text>
    <text x="{lx}" y="14">{left}</text>
    <text x="{rx}" y="15" fill="#010101" fill-opacity=".3">{right_text}</text>
    <text x="{rx}" y="14">{right_text}</text>
  </g>
</svg>"""
    return Response(
        content=svg, media_type="image/svg+xml", headers={"Cache-Control": "max-age=3600"}
    )


@app.get("/og/{domain:path}")
async def og_image(domain: str):
    """1200×630 Open Graph preview image for a domain."""
    from PIL import Image, ImageDraw, ImageFont

    W, H = 1200, 630
    BG = (243, 245, 247)  # proof paper
    FG = (30, 34, 48)  # ink
    DIM = (106, 116, 135)
    RULE = (201, 211, 222)
    BAND_RGB = {"ai": (200, 16, 46), "mixed": (183, 121, 31), "human": (47, 125, 91)}

    conn = get_conn()
    _, stats = _resolve_domain_stats(conn, domain)
    avg = stats.get("avg_score", 0) if stats.get("scans", 0) else None

    img = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(img)
    # Ruled manuscript lines and the red margin rule
    for yy in range(96, H, 48):
        draw.line([(0, yy), (W, yy)], fill=RULE, width=1)
    draw.line([(120, 0), (120, H)], fill=(232, 160, 170), width=2)

    # Try to load a decent font; fall back to default
    try:
        font_big = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 96
        )
        font_med = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 36)
        font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 24)
    except Exception:
        font_big = ImageFont.load_default(size=96)
        font_med = ImageFont.load_default(size=36)
        font_sm = ImageFont.load_default(size=24)

    # Top-left brand
    draw.text((150, 50), "aidar.lol", font=font_sm, fill=FG)

    # Domain name (centered, possibly truncated)
    disp_domain = domain if len(domain) <= 30 else domain[:28] + "…"
    bbox = draw.textbbox((0, 0), disp_domain, font=font_med)
    dw = bbox[2] - bbox[0]
    draw.text(((W - dw) // 2, 180), disp_domain, font=font_med, fill=FG)

    # Score (big, centered)
    if avg is not None:
        score_text = str(int(avg))
        band = score_band(avg)
        color = BAND_RGB[band]
        bbox2 = draw.textbbox((0, 0), score_text, font=font_big)
        sw = bbox2[2] - bbox2[0]
        draw.text(((W - sw) // 2, 270), score_text, font=font_big, fill=color)
        # The editor's ring around the grade
        cx, cy, r = W // 2, 270 + (bbox2[3] + bbox2[1]) // 2, max(sw, 110) // 2 + 34
        draw.ellipse([cx - r, cy - r + 6, cx + r + 8, cy + r - 4], outline=color, width=5)

        # Label below score
        label = BAND_LABEL[band]
        bbox3 = draw.textbbox((0, 0), label, font=font_sm)
        lw2 = bbox3[2] - bbox3[0]
        draw.text(((W - lw2) // 2, 425), label, font=font_sm, fill=color)

        scans = stats.get("scans", 0)
        sub_text = f"stylistic index across {scans} pages"
        bbox4 = draw.textbbox((0, 0), sub_text, font=font_sm)
        sw2 = bbox4[2] - bbox4[0]
        draw.text(((W - sw2) // 2, 470), sub_text, font=font_sm, fill=DIM)
    else:
        msg = "not yet scanned"
        bbox2 = draw.textbbox((0, 0), msg, font=font_med)
        mw = bbox2[2] - bbox2[0]
        draw.text(((W - mw) // 2, 300), msg, font=font_med, fill=DIM)

    # Bottom tagline
    tagline = "// is the internet writing itself yet?"
    bbox5 = draw.textbbox((0, 0), tagline, font=font_sm)
    tw = bbox5[2] - bbox5[0]
    draw.text(((W - tw) // 2, 560), tagline, font=font_sm, fill=DIM)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png", headers={"Cache-Control": "max-age=3600"})
