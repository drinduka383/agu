# agu

**agu** is a finite, personalized, multilingual morning newspaper generator and self-hosted wireless Kobo Sync server for your e-reader.

- **Finite by design:** bounded to your morning reading time (e.g. 10–12 minutes). Zero infinite feeds, zero filler, zero engagement tricks.
- **Multilingual & original-source first:** reads continuous direct RSS/Atom feeds in any language (`en`, `sq`, `zh`, etc.) right up to build time, with CJK-aware reading-time math and per-article EPUB 3 `xml:lang` tags for Kobo hyphenation and font fallback.
- **Pluggable sources in one pipeline:** combine direct continuous feeds (with optional per-feed linked-page extraction), optional **Kagi News** batches (with automatic timezone-gap filling and cross-day deduplication), and optional profile-driven research/release APIs (arXiv, OpenAlex, PubMed, ERIC, PLOS, GitHub).
- **Zero-Calibre wireless Kobo Sync:** built-in `agu kobo` (`agu-kobo`) server with SQLite monotonic sync, minimalist e-ink cover thumbnails, and `storeapi.kobo.com` pass-through so normal Kobo purchases keep working.
- **Self-hosted & noncommercial:** runs on a Raspberry Pi, Linux, macOS, or Windows with Python 3.11+ and SQLite — no cloud account, no LLM, no Calibre required.

## Quick start (5 minutes)

```bash
python3 -m venv .venv
.venv/bin/pip install -e .        # on Windows: .venv\Scripts\pip install -e .

# 1. Create or customize your profile, feeds, and languages in the local setup studio:
agu setup --config agu.toml       # opens a loopback-only localhost form in your browser
# Or write a neutral starter config directly from the CLI:
agu init --output agu.toml

# Optional: import feeds from an OPML export or add one directly:
agu feeds import subscriptions.opml --config agu.toml
agu feeds add https://example.org/feed.xml --name "Example" --language en --section Local --config agu.toml

# 2. Verify your setup offline:
agu doctor --config agu.toml

# 3. Build today's morning edition EPUB (and capture an immutable replay snapshot):
agu build --config agu.toml

# 4. Inspect recent editions, continuity count, and feed health:
agu status --config agu.toml

# 5. Deterministic offline replay from any snapshot (zero network, zero DB writes):
agu replay output/YYYY-MM-DD/snapshot --config agu.toml
```

See [config/agu.example.toml](config/agu.example.toml) for a full commented configuration example.

## Wireless Kobo delivery (no Calibre required)

Run `agu kobo` (or `agu-kobo`) on a home Raspberry Pi or always-on machine behind a trusted HTTPS endpoint (such as Tailscale Funnel or Caddy):

```bash
# Initialize the Kobo sync store once:
agu kobo init --store ~/.local/share/agu/kobo

# Build today's edition and publish it straight to Kobo in one command:
agu build --config agu.toml --publish-kobo ~/.local/share/agu/kobo

# Serve native Kobo Sync on loopback (expose via Tailscale Funnel / Caddy):
agu kobo serve --store ~/.local/share/agu/kobo \
  --public-url https://<your-pi>.<your-tailnet>.ts.net

# Keep only the newest 14 unpinned issues on your Kobo shelf (saved editions are never pruned):
agu kobo prune --store ~/.local/share/agu/kobo --keep 14

# Save (pin) a favorite edition, or restore an archived one back to Kobo:
agu kobo keep --store ~/.local/share/agu/kobo 2026-12-08
agu kobo restore --store ~/.local/share/agu/kobo 2026-12-08

# Generate ready-to-install Raspberry Pi systemd units + Caddy snippet:
agu setup-pi --out deploy/pi \
  --config /home/pi/agu/agu.toml \
  --kobo-store /home/pi/.local/share/agu/kobo \
  --public-url https://<your-pi>.<your-tailnet>.ts.net
```

See [docs/PI_KOBO_SYNC_SETUP.md](docs/PI_KOBO_SYNC_SETUP.md) for the complete Raspberry Pi + Tailscale Funnel + Clara BW setup steps.

## How Kagi News + direct feeds work together

Kagi News publishes on fixed batch intervals, which can leave an overnight blind spot depending on your timezone and flattens sources into English summaries. In `agu.toml`:

- Enable `[providers.kagi]` if you want Kagi's multi-source summaries.
- Add your continuous `[[feeds]]` in whatever languages you read (`en`, `sq`, `zh`, ...).
- At morning build time, direct feeds fetch right up to build time — catching anything published after Kagi's latest batch in its original language and voice.
- Cross-provider URL/DOI/title deduplication merges overlaps cleanly, and atomic SQLite continuity (`var/agu.sqlite3`) suppresses repeats when Kagi catches up the next day unless there is a material update.

## Migrating legacy history

If you have an existing `history.json` from an earlier `kaagu` or `agu morning` setup:

```bash
agu import-history path/to/history.json --config agu.toml
```

The simple RSS-only `ereader-digest --config config/example.toml` CLI remains available for minimal feed-only setups.

## Development & testing

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest

# Strict CI check (pytest + EPUBCheck + wheel build + CLI smoke tests):
EPUBCHECK_JAR=/path/to/epubcheck.jar .venv/bin/python scripts/check.py
```

CI runs the full test suite, EPUBCheck 5.3.0 (including multilingual EPUB 3 validation), wheel installation, and CLI smoke tests on Ubuntu (Python 3.11 & 3.13) and Windows (Python 3.13).

## License

`agu` is licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)**: anyone may use, modify, redistribute, and self-host it for noncommercial purposes. Commercial use requires separate permission from the author.

If you enable the optional **Kagi News** provider, Kagi's curated news data remains subject to Kagi's own noncommercial terms (**CC BY-NC**; contact Kagi for commercial data rights).

