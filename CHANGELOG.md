# Changelog

All notable changes to the aidar pattern repository and tooling.

Format: `[version] — date — description`
Pattern version bumps are noted separately from tool version bumps.

---

## Unreleased

- Added a committed `uv` lockfile and CI checks for Python 3.11 and 3.12.
- Consolidated ad hoc scripts into focused pytest regressions; Ruff and mypy now
  have explicit, passing repository contracts.
- Fixed stale-scan detection for patterns absent from an older scan.
- Fixed domain pages taking seconds (minutes for the largest domains) and returning 503s when crawled:
  the stale-scan query read every score for each pattern instead of the few for each page.
- Added `/sitemap.xml`, `/robots.txt`, canonical links and per-domain descriptions so search engines can
  find every page and tell duplicates (`?sort=`, http) apart.
- Added a record of the domains visitors submit (domain and date only), listed at `/admin/submissions`
  behind `AIDAR_ADMIN_KEY`. The daily refresh job is left out.
- Fixed submitted-domain normalization and preserved raw HTML in web-triggered scans.
- Aligned package metadata and runtime version reporting with v0.4.0.
- Bumped package version to 0.5.0 (not tagged).
- Installed wheels now bundle `patterns/` as package data (`aidar/patterns_data`), found via
  `importlib.resources`; CI builds the wheel and runs `aidar analyze --text` from a clean venv.
- Crawl politeness: page fetches check `robots.txt` (cached per host, reason `robots_disallowed`),
  one honest User-Agent (`aidar/<version> (+https://aidar.lol/about)`) is used everywhere, and
  requests are rate-limited per host (`AIDAR_HOST_DELAY` / `--host-delay`, default 1s).
- Site: style-signal caveat on home, leaderboard and domain pages; methodology, crawl policy and
  opt-out sections on `/about` (`/methodology` redirects); `.github/ISSUE_TEMPLATE/opt-out.yml`.
  Domains in `domain_exclude.txt` are hidden from leaderboard, domain pages, API, feed and badges.
- Removed a stray `test.txt` and a session dump (`docs/compact.md`); dropped a personal path from the runbook.

## Tool Changes

### [0.4.0] — 2026-03-09
- **`html_regex` detection type**: new `HTMLRegexDetector` runs patterns against raw HTML source, with a `text_patterns` fallback for plain-text/markdown input. Enables detection of structural HTML signals (bold-first list items) that trafilatura strips from extracted text.
- **`FetchResult.raw_html`**: fetcher now stores original HTML response; threaded through `Analyzer.run()` to all detectors.
- **`aidar analyze --text TEXT`**: new option to analyze raw text directly without a URL or file path.
- **`aidar discover` — relative sitemap fix**: added `_sitemap_direct()` fallback that fetches and parses `sitemap.xml` directly when trafilatura's `sitemap_search` returns empty (trafilatura silently drops relative `<loc>` entries). Discovery now works on sites like carteakey.dev that use root-relative sitemap paths.
- **`PatternDef`**: `html_regex` added to valid detection types.

### [0.3.0] — 2026-03-09
- **Tropes Category**: Added `tropes` as the primary detection category with a leading weight of 0.40.
- **Regex Detectors**: Support for Regex-based pattern matching in `PatternRegistry`.
- **Scoring Engine**: Redistributed category weights to prioritize human-discernible writing tropes.
- **Infrastructure**: Added pattern refresh worker, domain sync workflows, and HN sync runbook.
- **Fixes**: Hardened sitemap discovery and configured SQLite artifacts to be ignored.

### [0.2.0] — 2026-02-26
- **Pattern versioning**: `version` field in all YAML files; stored per-row in DB
- **`aidar patterns versions`**: shows loaded vs stored pattern versions, flags stale scans
- **`aidar track --rescan-stale`**: re-scans URLs where pattern versions have changed
- **`aidar discover`**: discover article URLs from sitemap or RSS feed
- **`aidar track`**: one-command domain monitoring (discover + scan + save)
- **Published date extraction**: trafilatura now extracts article publish date; stored in DB
- **Percentile scoring**: `get_corpus_percentile()` for relative ranking across corpus
- **Threshold recalibration**: lowered to 15/30 based on observed scan data (was 30/65)
- **`FetchResult`** object replaces bare tuples from fetcher functions
- Web: submit-site form, domain trend chart, percentile display in leaderboard
- **Web UI Polishing**: Switched font to IBM Plex Mono, added Dead Internet Theory & Stack sections to About page, and included local GIF scouter animation.
- **Domain Dashboard**: Added top/bottom pages, sort controls, rate limiting, and raised scan limits. Share support via OG image and share button.
- **Infrastructure**: Updated Litestream (0.5.9) with fallback to `SEED_DB_URL` in `start.sh`, added `track-and-sync` script with permanent Heroku token support.

### [0.1.0] — 2026-02-25
- Initial release: 12 patterns, `analyze`, `compare`, `scan`, `patterns` CLI commands
- SQLite persistence, FastAPI web dashboard, async bulk scanning

---

## Pattern Changes

### [ai_section_headers v1] — 2026-03-09
New pattern. `html_regex` detector for AI-cliché section heading content: "The Takeaway", "The Problem", "Why This Matters", "Key Takeaways", "Moving Forward", "What's Next", "Getting Started", "In Conclusion". Uses DOTALL `.{0,N}?` matching to handle inner anchor tags (`<a name="...">`) that CMSes like dev.to, Ghost, and Hugo inject inside heading elements. Falls back to bare heading-line matching in extracted text.

### [second_person_address v2] — 2026-03-09
New pattern. Frequency detector for reader-directed rhetorical constructions: "We've all been there", "You might be wondering", "Picture this", "Sound familiar?", "Let me walk you through", "Have you ever". Includes the "Here's how it actually went/worked/happened" reveal formula — ubiquitous in AI-assisted dev.to/LinkedIn/Substack posts.

### [short_punchy_fragments v2] — 2026-03-09
Added "And honestly?" / "Honestly?" as a regex pattern — the AI dramatic-pause reveal construction ("And honestly? I lost all motivation.") identified in HN discussion as an emerging Claude-specific tell.

### [bold_first_bullets v2] — 2026-03-09
Migrated to `html_regex` detection type. Now runs against raw HTML source, detecting `<li>...<strong>` patterns (including icon-prefixed bullets common in AI-generated docs). Falls back to markdown `**` syntax detection for plain-text input.

### [short_punchy_fragments v1] — 2026-03-09
New pattern. Regex detector for standalone single-word emphasis sentences ("Openly." "Devastating."), short prepositional fragments used as sentences, and 3+ consecutive very short sentences — the manufactured staccato rhythm of RLHF-optimized "readability".

### [tricolon_abuse v1] — 2026-03-09
New pattern. Regex detector for overuse of rule-of-three structures: three semicolon-joined parallel clauses, comma-separated noun-phrase triplets ending with "and", and the "not just X, not just Y, not just Z" negation tricolon.

### [ai_writing_tropes v3] — 2026-03-09
Major expansion: 209 terms across 17 structural/tonal/compositional tropes. New sections added: Negative Parallelism, Em-Dash Addiction (`—`), Unicode Decoration (`→`), Gerund Fragment Litany. Existing sections significantly expanded. Word-choice tropes (Delve, Tapestry, Quietly, Serves As) kept exclusively in `vocabulary/`. Reference updated to `https://tropes.fyi/directory`.

### [ai_word_choice_tropes v2] — 2026-03-09
Major expansion: 123 terms across four word-choice trope families. New sections added: *"Delve" and Friends* (delve, certainly, utilize, leverage, robust, streamline, harness, cutting-edge, seamlessly, actionable insights, holistic approach, etc.) and *"Tapestry" and "Landscape"* (tapestry, landscape, paradigm shift, synergy, ecosystem, cornerstone, bedrock, at the forefront of, at the intersection of, etc.).

### [negative_parallelism v1] — 2026-03-09
New pattern. Regex-based detector capturing "It's not X — it's Y" and "not because X, but because Y" sentence reframes.

### [hedging_phrases v2] — 2026-02-26
Added: `honestly`, `to be honest`, `to be fair`, `to be clear`, `genuinely`,
`truthfully`, `candidly`, `i must say`, `i have to say`

Rationale: "Honestly" is one of the most consistent AI authenticity-performance markers.
Models use it to appear candid while still hedging. Submitted from field observation.

---

### [sentence_burstiness v1] — 2026-02-26
New pattern. CV of sentence lengths, inverted. Low variation = uniform = AI-like.

### [type_token_ratio v1] — 2026-02-26
New pattern. Standardized TTR over sliding 50-word windows. Lightweight perplexity proxy.

### [question_avoidance v1] — 2026-02-26
New pattern. AI almost never asks questions. Inverted question rate.

### [transition_overload v1] — 2026-02-26
New pattern. furthermore/moreover/additionally density cluster.
