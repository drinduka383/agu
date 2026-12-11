# agu

**agu** turns your favorite news sources, blogs, and research feeds into a calm, finite morning newspaper built for e-ink — and delivers it automatically to your e-reader every morning.

It runs on your own computer or Raspberry Pi as a single standalone app, with no cloud account, no subscription, and no endless scrolling.

**[Download & install](https://drinduka383.github.io/agu/)** · **[Releases](https://github.com/drinduka383/agu/releases)** · **[E-Reader Setup & Testing Guide](docs/EREADERS.md)**

---

## What agu does

**agu** combines two things in one lightweight binary:

1. **The Morning Edition** — Every morning, `agu` collects fresh reporting from the RSS/Atom feeds (and optional Kagi News briefs or academic/release archives) you choose, filters out topics you block, remembers what you already read yesterday so nothing repeats without a real update, and typesets a bounded **EPUB 3.3** edition (for example, 7, 11, or 16 minutes of reading). Stories stay in their original languages with matching e-reader hyphenation, and if there isn't enough worth reading, the edition simply stays shorter — never padded with filler.
2. **Setup Studio & E-Reader Delivery** — Running `agu` opens a clean settings studio in your browser where you pick your reading length, languages, topics, sources, and delivery method. When your edition is ready, `agu` can serve it over a private **OPDS 1.2 catalog** and **web shelf**, email it directly to **Kindle** or **PocketBook**, export it into a **synced folder** (Syncthing, Dropbox, microSD), or sync natively with **Kobo** — with built-in HTTPS hosting and OS background scheduling.

---

## Works with your e-reader

Every edition is built as a standard, W3C EPUBCheck-validated **EPUB 3.3** file and can reach your device whichever way your hardware supports:

| E-Reader | Recommended Delivery | Automatic? | Guide & Testing |
|---|---|---|---|
| **Kindle** (stock) | Email (`[delivery.email]` → `@kindle.com`) or web shelf upload | Yes | [Kindle setup & tests](docs/EREADERS.md#1-kindle-stock-amazon-firmware) |
| **PocketBook** (stock) | Built-in **OPDS 1.2**, `@pbsync.com` email, or Dropbox folder | Yes | [PocketBook setup & tests](docs/EREADERS.md#2-pocketbook-stock-firmware) |
| **KOReader** (any device) | Built-in **OPDS 1.2** (`/shelf/<token>/opds.xml`) | 2 taps | [KOReader setup & tests](docs/EREADERS.md#3-koreader-any-device) |
| **Onyx Boox / Android e-ink** | **OPDS 1.2**, **Syncthing** folder (`[delivery.folder]`), or web shelf | Yes | [Boox / Android setup & tests](docs/EREADERS.md#4-onyx-boox-bigme--android-e-ink-readers) |
| **Xteink** (X3 / X4 / CrossPoint), **reMarkable**, **Supernote** | Sync folder (`[delivery.folder]`) or `/shelf/<token>/latest.epub` | Folder / browser | [Xteink & minimal readers](docs/EREADERS.md#5-xteink-x3--x4--crosspoint--minimal-e-ink-readers) |
| **Kobo** (stock Nickel) | Native Kobo Sync (`/kobo/<token>`, KePub + Collections) | Yes | [Kobo setup & tests](docs/EREADERS.md#6-kobo-stock-nickel-firmware) |

See [docs/EREADERS.md](docs/EREADERS.md) for step-by-step setup and a dedicated verification checklist for every reader family.

---

## Quick start

### 1. Install

**Linux / Raspberry Pi / macOS:**

```sh
curl -fsSL https://raw.githubusercontent.com/drinduka383/agu/main/install.sh | sh
```

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/drinduka383/agu/main/install.ps1 | iex
```

You can also grab prebuilt binaries directly from **[Releases](https://github.com/drinduka383/agu/releases)** (`linux/amd64`, `linux/arm64`, `darwin/amd64`, `darwin/arm64`, `windows/amd64`), or build from source with Go:

```bash
CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o agu ./cmd/agu
```

### 2. Configure your morning edition

Run `agu` (or double-click `agu.exe` on Windows) to open the local setup studio in your browser:

```bash
agu
```

Choose your reading length, languages, topics, and sources (paste RSS/Atom links or import an OPML file), then pick how you want editions delivered under **Delivery**:
- **Wireless shelf & sync** — serves OPDS 1.2, web shelf, direct `.epub`, and Kobo Sync over HTTPS (with built-in Tailscale Funnel, existing system Tailscale, or your own domain with automatic Let's Encrypt).
- **Email delivery** — emails each morning EPUB to `@kindle.com` or `@pbsync.com` over SMTP/TLS.
- **Sync folder export** — writes `agu-YYYY-MM-DD.epub` and `agu-latest.epub` into any Syncthing, Dropbox, Nextcloud, or microSD folder.

### 3. Build and test delivery

```bash
# Check config, SQLite state, and delivery channels offline:
agu doctor --config agu.toml

# Build today's edition (and deliver via your enabled channels):
agu build --config agu.toml

# Test individual delivery channels anytime:
agu deliver verify-opds --config agu.toml --public-url https://<your-host>
agu deliver test-email --config agu.toml
agu deliver export-folder --config agu.toml --epub output/YYYY-MM-DD/agu-YYYY-MM-DD.epub
```

See [config/agu.example.toml](config/agu.example.toml) for a fully annotated configuration file.

---

## CLI & headless self-hosting

Everything in the setup studio is also available directly from the command line — ideal for a Raspberry Pi or home server:

```bash
# Setup & feeds
agu setup --config agu.toml              # open local setup studio in browser
agu init --output agu.toml               # write a starter agu.toml
agu feeds import subscriptions.opml --config agu.toml

# Build, inspect & deterministic offline replay
agu build --config agu.toml              # fetch sources, build EPUB, run delivery
agu status --config agu.toml             # recent editions, continuity, feed health
agu replay output/YYYY-MM-DD/snapshot --config agu.toml

# Always-on HTTPS shelf server (OPDS 1.2 + /shelf + Kobo Sync)
agu host --store ~/.local/share/agu/shelf --mode tsnet
agu host --store ~/.local/share/agu/shelf --mode system-tailscale
agu host --store ~/.local/share/agu/shelf --mode domain --domain agu.example.com

# Install OS background service + daily morning timer (systemd / launchd / Task Scheduler)
agu host --install-service --config agu.toml --store ~/.local/share/agu/shelf --mode tsnet --morning-time 06:30

# Manage your wireless shelf archive (`agu kobo` also works as an alias)
agu shelf list --store ~/.local/share/agu/shelf --all
agu shelf keep --store ~/.local/share/agu/shelf 2026-12-10
agu shelf restore --store ~/.local/share/agu/shelf 2026-12-10
agu shelf prune --store ~/.local/share/agu/shelf --keep 14
```

---

## Design principles & technical overview

- **Finite, never endless:** reading-time budgets reflect the actual published text (including CJK scripts). Underfill is always preferred over filler; there is no engagement optimization.
- **Multilingual & original-source first:** reads continuous direct RSS/Atom feeds in any language right up to build time, with per-article EPUB 3 `xml:lang` attributes for native e-reader hyphenation and font fallback.
- **Single self-contained binary:** pure Go (`CGO_ENABLED=0`) with embedded SQLite, bundled Inter typography, embedded `shadcn/ui` settings app, embedded Tailscale Funnel (`tsnet`), and embedded Let's Encrypt HTTPS (`certmagic`). No Python, Calibre, Caddy, or `tailscaled` required.
- **Offline replayable:** every build records an immutable, checksum-verified snapshot so any past edition can be rebuilt deterministically offline.

Read more in [docs/EREADERS.md](docs/EREADERS.md), [docs/PI_KOBO_SYNC_SETUP.md](docs/PI_KOBO_SYNC_SETUP.md), and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Development & testing

```bash
# Run all Go unit tests offline:
CGO_ENABLED=0 go test ./...

# Validate generated multilingual EPUB with W3C EPUBCheck 5.3.0:
EPUBCHECK_JAR=/path/to/epubcheck.jar go test -v -run TestEPUBCheck ./internal/epub

# Rebuild the embedded setup UI:
cd setup-ui && npm ci && npm run typecheck && npm run build
```

CI runs Go tests on Linux and Windows, W3C EPUBCheck 5.3.0 validation, `setup-ui` typecheck/build verification, and 5-target cross-compilation on every push.

---

## License

`agu` is licensed under the **[PolyForm Noncommercial License 1.0.0](LICENSE)**: anyone may use, modify, redistribute, and self-host it for noncommercial purposes. Commercial use requires separate permission from the author.

If you enable the optional **Kagi News** provider, Kagi's curated news data remains subject to Kagi's own noncommercial terms (**CC BY-NC**; contact Kagi for commercial data rights).
