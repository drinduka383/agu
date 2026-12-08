# agu Architecture

**agu** is a single self-hosted Python package (`ereader_digest`) designed to run comfortably on a Raspberry Pi or personal computer with zero cloud services, zero LLMs, and zero Calibre dependency.

## Pipeline Overview

1. **Configuration & Local Settings App (`unified.py`, `profile.py`, `feeds_manage.py`, `setup_web.py`, `setup-ui/`):**
   One `agu.toml` defines reading-time limits, reading languages, editorial interests (`ReaderProfile`), continuous direct `[[feeds]]`, optional `[providers.kagi]`, optional `[providers.research]`, and optional `[kobo]` publishing/pruning settings. Configuration can be edited via the loopback-only `agu setup` web app, `agu init`, or `agu feeds import` (offline OPML).
2. **Bounded Capture & Immutable Snapshots (`unified.py`, `feeds.py`, `extract.py`, `images.py`, `http_client.py`, `kagi.py`, `discovery.py`):**
   - Direct RSS/Atom feeds use conditional GET (`ETag` / `If-Modified-Since`) cached in SQLite, optional per-feed linked-page extraction (`trafilatura` + allowlist XHTML sanitizer), and bounded Pillow image resizing.
   - All HTTP fetches validate public URLs and redirect hops against private/loopback/link-local SSRF targets.
   - Optional Kagi News batches (`kagi.py`) and profile-driven research APIs (`discovery.py`: arXiv, OpenAlex, GitHub, PubMed, ERIC, PLOS) capture raw payloads into a checksum-verified snapshot directory (`output/YYYY-MM-DD/snapshot/`) alongside a read-only copy of prior continuity state (`state-input.json`) for deterministic offline replay (`agu replay`).
3. **Cross-Provider Deduplication, Multilingual Continuity & Organic Composition (`unified.py`, `state.py`, `continuity.py`, `reading_time.py`, `story_render.py`):**
   - Cross-provider duplicates merge via permutation-invariant Union-Find by DOI, tracking-stripped canonical URL, or multilingual title-token similarity (preserving original-language direct feeds and stories fresher than Kagi's batch cutoff).
   - Continuity state lives atomically in SQLite WAL (`var/agu.sqlite3`). Previously published stories are suppressed unless new factual claims arrive (supported across Latin, Albanian, and CJK scripts).
   - Reading-time costs are computed from the actual rendered prose (including CJK character rates). Organic quota-free composition selects the strongest personalized stories within `target_minutes` / `maximum_minutes` and `max_article_seconds`, preferring underfill over filler.
   - `story_render.py` renders both structured Kagi/research stories (with inline LaTeX math, provenance labels, and deduplicated scannable points) and direct feed prose (`morning_item` typography cleanup).
4. **EPUB 3 / KePub Rendering & Native Kobo Sync (`epub.py`, `cover.py`, `kepub.py`, `kobo_sync.py`, `setup_tools.py`):**
   - `epub.py` packages deterministic, structurally validated EPUB 3 files with per-article `lang`/`xml:lang`, multi-`<dc:language>` OPF metadata, optional `aperture` monochrome e-ink poster cover (`cover.py`), and Kobo-safe flowing CSS (no `break-inside: avoid`).
   - `kobo_sync.py` (`agu kobo`) implements stock Kobo Nickel sync backed by SQLite monotonic sequence numbers, on-the-fly KePub delivery (`kepub.py`), Pillow e-ink cover thumbnails, Kobo collection auto-pinning + private `/shelf` UI, rolling shelf pruning (`keep_latest` / `agu kobo prune`), and `storeapi.kobo.com` pass-through so normal Kobo purchases continue working behind trusted HTTPS (Tailscale Funnel or Caddy).
   - `setup_tools.py` provides offline diagnostics (`agu doctor`) and Raspberry Pi systemd/Caddy generation (`agu setup-pi`).

## Key Modules

- `agu_cli.py`: unified `agu` CLI (`setup`, `init`, `build`, `replay`, `status`, `feeds`, `doctor`, `setup-pi`, `import-history`, `kobo`).
- `unified.py`: config loading, multi-provider snapshot capture/replay, Union-Find deduplication, scoring, and organic finite composition.
- `state.py`: atomic SQLite WAL store for feed cache, published-story continuity, and edition ledger.
- `epub.py`, `cover.py`, `kepub.py`, `story_render.py`, `reading_time.py`, `continuity.py`: multilingual newspaper rendering, reading-time estimation, e-ink covers, KePub conversion, and EPUB 3 packaging.
- `kobo_sync.py`: Calibre-free native Kobo Sync HTTP server and store.
- `setup_web.py`, `setup_tools.py`, `feeds_manage.py`: loopback-only settings studio, offline diagnostics, Pi deployment generator, and OPML import.
- `feeds.py`, `extract.py`, `images.py`, `http_client.py`: direct RSS/Atom ingestion, extraction, image processing, and SSRF guards.
- `kagi.py`, `discovery.py`: optional Kagi News adapter/replay and unified research/release discovery (arXiv, OpenAlex, GitHub, PubMed, ERIC, PLOS).
