# Agent handoff

## Project

**agu** is a finite, personalized, multilingual morning edition generator and self-hosted e-reader delivery server (**OPDS 1.2 + web shelf + SMTP/TLS email + synced folder export + native Kobo Sync**) written in pure Go (`CGO_ENABLED=0`, zero mandatory Python/Calibre/Caddy/`tailscaled`/cloud/LLM/Kagi).

## Current state

`delivery/wireless-foundation` (`5182bac`) remains untouched as a rollback branch.

- **Pure-Go single-binary core (`cmd/agu` + `internal/*`):**
  - Embedded static assets (`internal/assets`): 15 m NASA SRTM Prishtina contours, 4 bundled Inter 4.1 static `.ttf` fonts, and compiled `shadcn/ui` local setup studio (`setup-ui/` -> `internal/assets/setup/`).
  - Full SQLite schema 1:1 parity (`modernc.org/sqlite` WAL) with existing `var/agu.sqlite3` and `kobo-sync.sqlite3` stores, plus exact snapshot v2 (`kind: "agu-unified-edition"`) and Kagi batch v1 (`kind: "kaagu-kagi-batch"`) replay parity.
  - E-reader-agnostic delivery (`internal/kobo` + `internal/deliver` + `docs/EREADERS.md`): device-neutral wireless shelf (`/shelf/<token>/`, `/shelf/<token>/opds.xml`, `/opds/<token>`, `/shelf/<token>/latest.epub`), native Kobo Sync (`/kobo/<token>`, KePub, aperture e-ink covers, `storeapi.kobo.com` proxy, Kobo collection auto-pinning), SMTP/TLS email delivery (`[delivery.email]` for Kindle `@kindle.com` and PocketBook `@pbsync.com`), and atomic synced folder export (`[delivery.folder]` for Syncthing, Dropbox, Boox, Xteink, reMarkable, Supernote, microSD). Legacy `[kobo]` config remains 100% compatible.
  - Zero-setup hosting (`internal/host`, `agu host`, and Delivery panel in `agu setup`): embedded `tailscale.com/tsnet` Funnel (1 browser sign-in, no `tailscaled` install), system Tailscale auto-detection, optional embedded `certmagic` auto-HTTPS, cross-platform user background services (`systemd --user`, `launchd`, Windows Task Scheduler), live HTTPS `/ping` and OPDS 1.2 verification, one-click test email, and explicit backup-first USB Kobo pairing.
  - Distribution: `install.sh`, `install.ps1`, static download landing page (`site/index.html`), and `.github/workflows/release.yml` building standalone binaries for `linux/amd64`, `linux/arm64`, `darwin/amd64`, `darwin/arm64`, and `windows/amd64`.

## Key commands

```bash
# Local tests (offline, pure Go)
CGO_ENABLED=0 go test ./...

# Build standalone binary
CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o agu ./cmd/agu

# Cross-compile for Raspberry Pi (64-bit)
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -ldflags="-s -w" -o agu-linux-arm64 ./cmd/agu

# Strict EPUBCheck 5.3.0 validation
EPUBCHECK_JAR=/path/to/epubcheck.jar go test -v -run TestEPUBCheck ./internal/epub

# Unified CLI
agu                         # launches local setup & hosting studio in browser
agu setup --config agu.toml
agu host --store var/shelf --mode tsnet
agu host --install-service --config agu.toml --store var/shelf --mode tsnet
agu init --output agu.toml
agu feeds import subscriptions.opml --config agu.toml
agu doctor --config agu.toml
agu build --config agu.toml --publish-shelf var/shelf
agu deliver test-email --config agu.toml
agu deliver verify-opds --config agu.toml --public-url https://<host>
agu deliver export-folder --config agu.toml --epub output/YYYY-MM-DD/agu-YYYY-MM-DD.epub
agu replay output/YYYY-MM-DD/snapshot --config agu.toml
agu status --config agu.toml
agu shelf serve --store var/shelf --public-url https://<host>
agu shelf prune --store var/shelf --keep 14
```

## Key rules

- Add no filler merely to hit the attention budget; underfill is valid.
- Do not introduce engagement optimization.
- Selector reading-time cost must match the actual published text (including CJK scripts).
- Never print, log, or commit private bearer `/kobo/<token>`, `/shelf/<token>`, or `/opds/<token>` URLs, SMTP passwords, or credentials.
- Never modify physical Kobo files (`Kobo eReader.conf`, certificates, or `KoboReader.sqlite`) without explicit user approval and a private backup first.
- Keep `delivery/wireless-foundation` untouched.
- Do not add `break-inside: avoid` / `page-break-inside: avoid` to EPUB CSS (causes Kobo pagination gaps).
