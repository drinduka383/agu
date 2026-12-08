# Agent handoff

## Project

**agu** is a finite, personalized, multilingual morning edition generator and self-hosted native Kobo Sync server for e-readers (noncommercial, self-hosted, zero mandatory Calibre/cloud/LLM/Kagi).

## Current state

`delivery/wireless-foundation` (`5182bac`) remains untouched as a rollback branch.

- **Baseline & CI hardening:** Python 3.11+ & Windows portability (`msvcrt` locking, UTF-8, LF `.gitattributes`), EPUB XML `id` safety, bounded image fetching/pagination, word-boundary exclusion matching, and wheel packaging. CI validates Ubuntu (3.11 & 3.13) + Windows (3.13) with EPUBCheck 5.3.0.
- **Native Calibre-free Kobo Sync:** `src/ereader_digest/kobo_sync.py` (`agu kobo` / `agu-kobo`) backed by SQLite monotonic sync, KePub conversion (`kepub.py`), Pillow e-ink poster covers (`cover.py`), `storeapi.kobo.com` pass-through proxy (preserving normal Kobo purchases), Kobo collection auto-pinning + private `/shelf` UI, rolling shelf pruning (`agu kobo prune` / `[kobo] keep_latest`), and `agu setup-pi` systemd/Caddy generator.
- **Unified multilingual pipeline:**
  - Single unified CLI (`agu_cli.py`) and local `shadcn/ui` settings app (`setup_web.py` + `setup-ui/`).
  - CJK + Latin/Albanian reading-time & script helpers (`reading_time.py`), per-article `xml:lang` + multi-`<dc:language>` EPUB 3 (`epub.py`), multilingual continuity & material-update detection (`continuity.py`), SSRF private-IP/redirect guards (`http_client.py`), unified research discovery across arXiv, OpenAlex, GitHub, PubMed, ERIC, and PLOS (`discovery.py`), and isolated Kagi News replay (`kagi.py`).
  - Atomic SQLite WAL state (`state.py`), unified pipeline (`unified.py`) combining continuous direct feeds + optional Kagi News (with timezone-gap filling and cross-provider deduplication) + optional research APIs, story & prose rendering (`story_render.py`), offline OPML feed import (`feeds_manage.py`), and offline diagnostics & Pi setup (`setup_tools.py`).

## Key commands

```bash
# Local tests (offline)
.venv/bin/python -m pytest

# Strict validation with EPUBCheck + wheel smoke test
EPUBCHECK_JAR=/path/to/epubcheck.jar .venv/bin/python scripts/check.py

# Unified CLI
agu setup --config agu.toml
agu init --output agu.toml
agu feeds import subscriptions.opml --config agu.toml
agu doctor --config agu.toml
agu build --config agu.toml --publish-kobo var/kobo
agu replay output/YYYY-MM-DD/snapshot --config agu.toml
agu status --config agu.toml
agu kobo serve --store var/kobo --public-url https://<host>
agu kobo prune --store var/kobo --keep 14
agu setup-pi --out deploy/pi --config /home/pi/agu/agu.toml --kobo-store /home/pi/.local/share/agu/kobo --public-url https://<host>
```

## Key rules

- Add no filler merely to hit the attention budget; underfill is valid.
- Do not introduce engagement optimization.
- Selector reading-time cost must match the actual published text (including CJK scripts).
- Never print, log, or commit private bearer `/kobo/<token>` URLs or credentials.
- Never modify physical Kobo files (`Kobo eReader.conf`, certificates, or `KoboReader.sqlite`) without explicit user approval and a private backup first.
- Keep `delivery/wireless-foundation` untouched.
- Do not add `break-inside: avoid` / `page-break-inside: avoid` to EPUB CSS (causes Kobo pagination gaps).
