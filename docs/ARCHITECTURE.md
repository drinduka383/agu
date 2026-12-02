# agu Architecture

**agu** is a single self-hosted Python package (`ereader_digest`) designed to run comfortably on a Raspberry Pi or personal computer with zero cloud services, zero LLMs, and zero Calibre dependency.

## Pipeline Overview

1. **Configuration (`unified.py`, `config.py`, `profile.py`, `feeds_manage.py`):**
   One `agu.toml` defines reading-time limits, reading languages, editorial interests (`ReaderProfile`), continuous direct `[[feeds]]`, optional `[providers.kagi]`, optional `[providers.research]`, and optional `[kobo]` publishing/pruning settings. Feeds can be added individually or imported offline from OPML (`agu feeds import`).
2. **Bounded Capture & Immutable Snapshots (`unified.py`, `feeds.py`, `extract.py`, `images.py`, `http_client.py`, `kaagu/adapter.py`, `kaagu/supplemental.py`, `discovery.py`):**
   - Direct RSS/Atom feeds use conditional GET (`ETag` / `If-Modified-Since`) cached in SQLite, optional per-feed linked-page extraction (`trafilatura` + allowlist XHTML sanitizer), and bounded Pillow image resizing.
   - All HTTP fetches validate public URLs and redirect hops against private/loopback/link-local SSRF targets.
   - Optional Kagi News batches and profile-driven research APIs (arXiv, OpenAlex, GitHub, PubMed, ERIC, PLOS) capture raw payloads into a checksum-verified snapshot directory (`output/YYYY-MM-DD/snapshot/`) alongside a read-only copy of prior continuity state (`state-input.json`) for deterministic offline replay (`agu replay`).
3. **Cross-Provider Deduplication, Multilingual Continuity & Newspaper Composition (`unified.py`, `state.py`, `continuity.py`, `reading_time.py`, `story_render.py`, `presentation.py`):**
   - Cross-provider duplicates merge by DOI, tracking-stripped canonical URL, or multilingual title-token similarity (preserving original-language direct feeds and stories fresher than Kagi's batch cutoff).
   - Continuity state lives atomically in SQLite WAL (`var/agu.sqlite3`). Previously published stories are suppressed unless new factual claims arrive (supported across Latin, Albanian, and CJK scripts).
   - Reading-time costs are computed from the actual rendered prose (including CJK character rates). Two-pass composition ensures balanced section coverage, enforces a single-article morning cap (`max_article_seconds`), and respects `target_minutes` / `maximum_minutes` without adding filler.
   - Both direct feeds (`presentation.py`) and structured stories (`story_render.py`) render as continuous newspaper prose (no bullet or numbered lists, genuine bold/italic emphasis, blockquotes, and underlined source links).
4. **EPUB 3 Rendering & Native Kobo Sync (`epub.py`, `kobo_sync.py`, `setup_tools.py`):**
   - `epub.py` packages deterministic, structurally validated EPUB 3 files with per-article `lang`/`xml:lang`, multi-`<dc:language>` OPF metadata, and Kobo-safe flowing CSS (no `break-inside: avoid`).
   - `kobo_sync.py` (`agu kobo`) implements stock Kobo Nickel sync backed by SQLite monotonic sequence numbers, Pillow e-ink cover thumbnails, rolling shelf pruning (`keep_latest` / `agu kobo prune`), and `storeapi.kobo.com` pass-through so normal Kobo purchases continue working behind trusted HTTPS (Tailscale Funnel or Caddy).
   - `setup_tools.py` provides offline diagnostics (`agu doctor`) and Raspberry Pi systemd/Caddy generation (`agu setup-pi`).

## Key Modules

- `agu_cli.py`: unified `agu` CLI (`init`, `build`, `replay`, `status`, `feeds`, `doctor`, `setup-pi`, `import-history`, `kobo`).
- `unified.py`: config loading, multi-provider snapshot capture/replay, deduplication, scoring, and two-pass finite composition.
- `state.py`: atomic SQLite WAL store for feed cache, published-story continuity, and edition ledger.
- `epub.py`, `presentation.py`, `story_render.py`, `reading_time.py`, `continuity.py`: multilingual newspaper rendering, reading-time estimation, and EPUB 3 packaging.
- `kobo_sync.py`: Calibre-free native Kobo Sync HTTP server and store.
- `feeds.py`, `extract.py`, `images.py`, `http_client.py`, `feeds_manage.py`: direct RSS/Atom ingestion, extraction, image processing, SSRF guards, and OPML import.
- `kaagu/adapter.py`, `kaagu/supplemental.py`, `discovery.py`: optional Kagi News and research/release providers.
- `cli.py`, `pipeline.py`, `storage.py`, `select.py`: minimal legacy `ereader-digest` RSS-only compatibility CLI.
