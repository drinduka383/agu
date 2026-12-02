# Agent handoff

## Project

**agu** is a finite, personalized, multilingual morning edition generator and self-hosted native Kobo Sync server for e-readers (noncommercial, self-hosted, zero mandatory Calibre/cloud/LLM/Kagi).

## Current branch & state (`v2/clean-core`)

`main` (`f7fa020`) and `delivery/wireless-foundation` (`5182bac`) remain untouched as rollback points.

Completed on `v2/clean-core`:

- **Milestone 1 (CI & baseline hardening):** Fixed Python 3.11 syntax, Windows portability (`msvcrt` locking, UTF-8, LF `.gitattributes`), EPUB XML `id` collisions, infinite image-fetch/pagination loops, exclusion word-boundary matching, and wheel packaging. CI validates Ubuntu (3.11 & 3.13) + Windows (3.13) with EPUBCheck 5.3.0.
- **Milestone 2 (native Calibre-free Kobo Sync):** `src/ereader_digest/kobo_sync.py` (`agu kobo` / `agu-kobo`) backed by SQLite monotonic sync, Pillow e-ink cover thumbnails, `storeapi.kobo.com` pass-through proxy (preserving normal Kobo purchases), rolling shelf pruning (`agu kobo prune` / `[kobo] keep_latest`), and `agu setup-pi` systemd/Caddy generator.
- **Milestone 3 (unified multilingual pipeline & cleanup):**
  - Pruned 9 superseded legacy modules (`morning.py`, `treatment.py`, `editorial*.py`, `phase2b_*.py`).
  - Added CJK + Latin/Albanian reading-time & script helpers (`reading_time.py`), per-article `xml:lang` + multi-`<dc:language>` EPUB 3 (`epub.py`), multilingual continuity & material-update detection (`continuity.py`), SSRF private-IP/redirect guards (`http_client.py`), and generic local discovery (`discovery.py`).
  - Added unified SQLite WAL state (`state.py`), unified pipeline (`unified.py`) combining continuous direct feeds + optional Kagi News (with timezone-gap filling and cross-provider deduplication) + optional research APIs, offline OPML feed import (`feeds_manage.py`), offline diagnostics & Pi setup (`setup_tools.py`), and unified CLI (`agu_cli.py`).

## Pending physical hardware gate

- Live Clara BW wireless Sync test via `agu kobo` behind trusted HTTPS (Tailscale Funnel or Caddy on the home Raspberry Pi) is still pending.
- Read [docs/DELIVERY_HANDOFF.md](docs/DELIVERY_HANDOFF.md) and [docs/PI_KOBO_SYNC_SETUP.md](docs/PI_KOBO_SYNC_SETUP.md) before touching any physical Kobo device.

## Key commands

```bash
# Local tests (offline)
.venv/bin/python -m pytest

# Strict validation with EPUBCheck + wheel smoke test
EPUBCHECK_JAR=/path/to/epubcheck.jar .venv/bin/python scripts/check.py

# Unified CLI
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
- Keep `main` and `delivery/wireless-foundation` untouched unless the user explicitly asks to merge.
- Do not add `break-inside: avoid` / `page-break-inside: avoid` to EPUB CSS (causes Kobo pagination gaps).
