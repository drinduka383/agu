# agu

`agu` is a self-hosted morning edition generator and e-reader delivery server, distributed as a single Go binary.

[Download](https://drinduka383.github.io/agu/) · [Releases](https://github.com/drinduka383/agu/releases) · [E-Reader Setup & Testing](docs/EREADERS.md)

## How it works

`agu` has two parts compiled into one executable (`CGO_ENABLED=0`, with no Python, Calibre, Caddy, or external Tailscale daemon):

1. **Edition builder (`agu build`)**: fetches your RSS/Atom feeds (plus optional Kagi News briefs or academic/release archives), deduplicates stories against your local SQLite history so unchanged coverage does not repeat, filters them against your topics and reading-time budget, and writes a multilingual EPUB 3.3 file. If fewer stories qualify than the budget allows, the issue stays short rather than adding filler.
2. **Setup UI and delivery server (`agu`, `agu host`)**: opens a local browser interface to edit `agu.toml`, installs daily OS schedules, and delivers each issue to your e-reader over whichever transport your device uses (OPDS 1.2, web shelf, SMTP/TLS email, synced folder export, or native Kobo Sync), with optional built-in Tailscale Funnel or Let's Encrypt HTTPS.

## Supported e-readers

Every issue is built as a standard EPUB 3.3 file validated against W3C EPUBCheck 5.3.0.

| E-Reader | Delivery method | Sync mode | Setup & testing |
|---|---|---|---|
| **Kindle** (stock) | SMTP/TLS email (`[delivery.email]` → `@kindle.com`) or web upload | Automatic | [Kindle](docs/EREADERS.md#1-kindle-stock-amazon-firmware) |
| **PocketBook** (stock) | Built-in OPDS 1.2, `@pbsync.com` email, or Dropbox folder | Automatic | [PocketBook](docs/EREADERS.md#2-pocketbook-stock-firmware) |
| **KOReader** (any device) | Built-in OPDS 1.2 (`/shelf/<token>/opds.xml`) | On demand | [KOReader](docs/EREADERS.md#3-koreader-any-device) |
| **Onyx Boox / Android e-ink** | OPDS 1.2, Syncthing folder (`[delivery.folder]`), or web shelf | Automatic / on demand | [Boox & Android](docs/EREADERS.md#4-onyx-boox-bigme--android-e-ink-readers) |
| **Xteink** (X3 / X4 / CrossPoint), **reMarkable**, **Supernote** | Synced folder (`[delivery.folder]`) or `/shelf/<token>/latest.epub` | Folder / browser | [Xteink & minimal readers](docs/EREADERS.md#5-xteink-x3--x4--crosspoint--minimal-e-ink-readers) |
| **Kobo** (stock Nickel) | Native Kobo Sync (`/kobo/<token>`, KePub + Collections) | Automatic | [Kobo](docs/EREADERS.md#6-kobo-stock-nickel-firmware) |

See [docs/EREADERS.md](docs/EREADERS.md) for per-device setup steps and verification checklists.

## Install

Linux, Raspberry Pi (`amd64` / `arm64`), and macOS:

```sh
curl -fsSL https://raw.githubusercontent.com/drinduka383/agu/main/install.sh | sh
```

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/drinduka383/agu/main/install.ps1 | iex
```

Prebuilt binaries are available on [Releases](https://github.com/drinduka383/agu/releases). To build from source with Go:

```bash
CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o agu ./cmd/agu
```

## Quick start

1. Run `agu` (or double-click `agu.exe` on Windows) to open the local configuration UI in your browser.
2. Set your reading length, languages, topics, feeds (or import an OPML file), and delivery channel under **Delivery**:
   - **Wireless shelf & sync**: serves OPDS 1.2, a web shelf, `/latest.epub`, and Kobo Sync over HTTPS via built-in Tailscale Funnel, an existing system Tailscale installation, or your own domain with Let's Encrypt.
   - **Email delivery**: sends each issue over SMTP/TLS to `@kindle.com` or `@pbsync.com` using a password from an environment variable.
   - **Sync folder export**: writes `agu-YYYY-MM-DD.epub` and `agu-latest.epub` into a local folder for Syncthing, Dropbox, Nextcloud, or microSD transfer.
3. Check your config, build an issue, and test your delivery channel:

```bash
agu doctor --config agu.toml
agu build --config agu.toml

# Test individual delivery channels:
agu deliver verify-opds --config agu.toml --public-url https://<your-host>
agu deliver test-email --config agu.toml
agu deliver export-folder --config agu.toml --epub output/YYYY-MM-DD/agu-YYYY-MM-DD.epub
```

See [config/agu.example.toml](config/agu.example.toml) for a commented configuration reference.

## CLI & headless hosting

For a Raspberry Pi or headless server, every step is scriptable from the CLI:

```bash
# Config and feeds
agu setup --config agu.toml
agu init --output agu.toml
agu feeds import subscriptions.opml --config agu.toml

# Build, inspect, and offline replay
agu build --config agu.toml
agu status --config agu.toml
agu replay output/YYYY-MM-DD/snapshot --config agu.toml

# Always-on HTTPS shelf server (OPDS 1.2, /shelf, Kobo Sync)
agu host --store ~/.local/share/agu/shelf --mode tsnet
agu host --store ~/.local/share/agu/shelf --mode system-tailscale
agu host --store ~/.local/share/agu/shelf --mode domain --domain agu.example.com

# Install OS background service and daily timer (systemd, launchd, or Windows Task Scheduler)
agu host --install-service --config agu.toml --store ~/.local/share/agu/shelf --mode tsnet --morning-time 06:30

# Manage published issues (`agu kobo` is kept as an alias)
agu shelf list --store ~/.local/share/agu/shelf --all
agu shelf keep --store ~/.local/share/agu/shelf 2026-12-10
agu shelf restore --store ~/.local/share/agu/shelf 2026-12-10
agu shelf prune --store ~/.local/share/agu/shelf --keep 14
```

## Notes

- **Reading-time budget**: reading time is computed from the actual published text, including CJK scripts. Issues underfill rather than adding low-relevance filler.
- **Languages**: stories remain in their source language with per-article EPUB 3 `xml:lang` attributes for native hyphenation and font fallback.
- **Deterministic replay**: each build stores a checksummed snapshot on disk so past editions can be rebuilt offline without network or database writes.
- **Further reading**: [docs/EREADERS.md](docs/EREADERS.md), [docs/PI_KOBO_SYNC_SETUP.md](docs/PI_KOBO_SYNC_SETUP.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/PRODUCT_THESIS.md](docs/PRODUCT_THESIS.md).

## Development

```bash
CGO_ENABLED=0 go test ./...
EPUBCHECK_JAR=/path/to/epubcheck.jar go test -v -run TestEPUBCheck ./internal/epub
cd setup-ui && npm ci && npm run typecheck && npm run build
```

## License

`agu` is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE): you may use, modify, redistribute, and self-host it for noncommercial purposes. Commercial use requires separate permission from the author.

If you enable the optional Kagi News provider, Kagi's data remains subject to its own noncommercial terms (CC BY-NC).
