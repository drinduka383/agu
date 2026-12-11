# agu

**agu** is a finite, personalized, multilingual morning newspaper generator and self-hosted wireless e-reader sync server (**Kobo Sync + OPDS 1.2 + web shelf**) distributed as a single pure-Go binary.

Download page & prebuilt binaries: **[drinduka383.github.io/agu](https://drinduka383.github.io/agu/)** · **[Releases](https://github.com/drinduka383/agu/releases)**

- **Finite by design:** bounded to your morning reading time (e.g. 7, 11, or 16 minutes). Zero infinite feeds, zero filler, zero engagement loops.
- **Single standalone binary:** pure Go (`CGO_ENABLED=0`) with embedded SQLite, bundled Inter typography for e-ink poster covers, embedded `shadcn/ui` settings app, embedded Tailscale Funnel (`tsnet`), and embedded Let's Encrypt HTTPS (`certmagic`). No Python, no Calibre, no Caddy, no `tailscaled` required.
- **E-reader agnostic:** native Kobo Nickel Sync (KePub + Kobo Collections auto-pinning + `storeapi.kobo.com` pass-through so normal Kobo purchases keep working) **plus** an OPDS 1.2 Atom catalog (`/opds.xml`) and direct EPUB downloads (`/shelf`) for KOReader, PocketBook, Boox, Thorium, and mobile readers.
- **Multilingual & original-source first:** reads continuous direct RSS/Atom feeds in any language (`en`, `sq`, `zh`, etc.) right up to build time, with CJK-aware reading-time math and per-article EPUB 3 `xml:lang` tags for e-reader hyphenation and font fallback.
- **Pluggable sources in one pipeline:** combine direct continuous feeds (with optional per-feed linked-page extraction), optional **Kagi News** batches (with timezone-gap filling and cross-day deduplication), and optional research/release APIs (arXiv, OpenAlex, PubMed, ERIC, PLOS, GitHub).

## Install

**Raspberry Pi / Linux / macOS:**

```sh
curl -fsSL https://raw.githubusercontent.com/drinduka383/agu/main/install.sh | sh
```

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/drinduka383/agu/main/install.ps1 | iex
```

**Or build from source (Go 1.27+):**

```bash
CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o agu ./cmd/agu
```

## Quick start

```bash
# 1. Open the local settings & zero-setup hosting studio (or simply double-click agu.exe):
agu
# (equivalent to `agu setup --config agu.toml`)

# 2. Optional: import feeds from OPML or write a starter config from CLI:
agu init --output agu.toml
agu feeds import subscriptions.opml --config agu.toml

# 3. Verify your setup offline:
agu doctor --config agu.toml

# 4. Build today's morning edition EPUB (and capture an immutable replay snapshot):
agu build --config agu.toml

# 5. Inspect recent editions, continuity count, and feed health:
agu status --config agu.toml

# 6. Deterministic offline replay from any snapshot (zero network, zero DB writes):
agu replay output/YYYY-MM-DD/snapshot --config agu.toml
```

See [config/agu.example.toml](config/agu.example.toml) for a full commented configuration example.

## Zero-setup wireless sync (Kobo + OPDS)

`agu host` exposes your Kobo Sync server, OPDS 1.2 catalog (`/opds.xml`), and private `/shelf` over trusted HTTPS in one command:

```bash
# Option A — Built-in Tailscale Funnel (zero external Tailscale install, 1 browser sign-in):
agu host --store ~/.local/share/agu/kobo --mode tsnet

# Option B — Existing system Tailscale Funnel:
agu host --store ~/.local/share/agu/kobo --mode system-tailscale

# Option C — Own domain with built-in Let's Encrypt HTTPS (zero Caddy required):
agu host --store ~/.local/share/agu/kobo --mode domain --domain agu.example.com

# Install OS-native background service + daily morning schedule (systemd --user / launchd / Windows Task Scheduler):
agu host --install-service --config agu.toml --store ~/.local/share/agu/kobo --mode tsnet --morning-time 06:30
```

You can also configure hosting, run a live HTTPS `/ping` check, detect a USB-connected Kobo (with mandatory timestamped backup before editing `Kobo eReader.conf`), and copy your Kobo/OPDS credentials directly inside `agu setup`.

### Kobo store commands

```bash
agu kobo init --store var/kobo
agu build --config agu.toml --publish-kobo var/kobo
agu kobo list --store var/kobo
agu kobo prune --store var/kobo --keep 14
agu kobo keep --store var/kobo 2026-12-10
agu kobo restore --store var/kobo 2026-12-10
agu kobo kobo-config --store var/kobo --public-url https://<host> --output kobo-snippet.conf
```

See [docs/PI_KOBO_SYNC_SETUP.md](docs/PI_KOBO_SYNC_SETUP.md) for Raspberry Pi details and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full package layout.

## Development & testing

```bash
# Run all Go unit tests offline:
CGO_ENABLED=0 go test ./...

# Validate generated multilingual EPUB with W3C EPUBCheck 5.3.0:
EPUBCHECK_JAR=/path/to/epubcheck.jar go test -v -run TestEPUBCheck ./internal/epub

# Rebuild the embedded shadcn/ui settings app:
cd setup-ui && npm ci && npm run typecheck && npm run build
```

CI validates Ubuntu + Windows (`go test ./...`), W3C EPUBCheck 5.3.0, cross-compilation for all 5 targets (`linux/amd64`, `linux/arm64`, `darwin/amd64`, `darwin/arm64`, `windows/amd64`), and `setup-ui` typecheck/build.

## License

`agu` is licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)**: anyone may use, modify, redistribute, and self-host it for noncommercial purposes. Commercial use requires separate permission from the author.

If you enable the optional **Kagi News** provider, Kagi's curated news data remains subject to Kagi's own noncommercial terms (**CC BY-NC**; contact Kagi for commercial data rights).
