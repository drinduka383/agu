# Self-hosted Wireless Shelf & E-Reader Delivery (Single Binary)

`agu` ships as a single static binary with a built-in wireless shelf server (**OPDS 1.2 + web shelf + native Kobo Sync**), built-in **SMTP/TLS email delivery** (for Kindle `@kindle.com` and PocketBook `@pbsync.com`), **atomic folder export** (for Syncthing, Dropbox, Xteink, Boox, reMarkable, Supernote), embedded Tailscale Funnel (`tsnet`), and embedded Let's Encrypt HTTPS (`certmagic`). It runs on a Raspberry Pi, Linux, macOS, or Windows without Python, Calibre, Calibre-Web, custom device certificates, or Caddy.

For step-by-step setup and verification checklists for **Kindle, PocketBook, KOReader, Onyx Boox, Xteink, and Kobo**, see [docs/EREADERS.md](EREADERS.md).

## 1. Install `agu`

```bash
# Linux / Raspberry Pi (arm64 & amd64) / macOS
curl -fsSL https://raw.githubusercontent.com/drinduka383/agu/main/install.sh | sh
```

Or on Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/drinduka383/agu/main/install.ps1 | iex
```

## 2. Configure & turn on hosting (recommended)

Launch the local setup studio (or double-click `agu` with no arguments):

```bash
agu setup --config agu.toml
```

Under **Delivery → Wireless shelf & sync**, open **HTTPS hosting & e-reader links** to:

1. Enable HTTPS hosting:
   - **Built-in Tailscale Funnel (`--mode tsnet`)** (default): runs embedded `tsnet` Funnel directly inside `agu` (1 browser sign-in, no `tailscaled`, no root, static `https://<host>.ts.net` URL, works on any Wi-Fi).
   - **Existing Tailscale (`--mode system-tailscale`)**: automatically detects and reuses system `tailscale` Funnel if already installed on the machine.
   - **Custom domain (`--mode domain --domain agu.example.com`)**: embedded ACME / Let's Encrypt TLS directly inside `agu` (no Caddy or Nginx needed).
2. Install the OS background service (`systemd --user` on Linux/Pi, `launchd` on macOS, Task Scheduler on Windows) so editions build automatically every morning and the sync server stays online.
3. Verify live HTTPS reachability (`/ping`), pair a USB-connected Kobo (with an automatic private backup of `Kobo eReader.conf` before modifying anything), or copy your private OPDS / shelf URL.

Or from the CLI:

```bash
# Build & publish today's edition
agu build --config agu.toml --publish-kobo ~/.local/share/agu/kobo

# Option A — Run the sync server with built-in Tailscale Funnel (no tailscaled needed)
agu host --store ~/.local/share/agu/kobo --mode tsnet

# Option B — Run behind existing system Tailscale Funnel
agu host --store ~/.local/share/agu/kobo --mode system-tailscale

# Option C — Run on your own domain with built-in Let's Encrypt HTTPS
agu host --store ~/.local/share/agu/kobo --mode domain --domain agu.example.com

# Install OS background services (sync server + daily morning build timer)
agu host --install-service --config agu.toml --store ~/.local/share/agu/kobo --mode tsnet --morning-time 06:30

# Generate the private Kobo [OneStoreServices] snippet manually (or use USB auto-pairing in `agu setup`)
agu kobo kobo-config --store ~/.local/share/agu/kobo --public-url https://<your-host> --output kobo-snippet.conf
```

## 3. Managing editions & rolling shelf pruning

Set `[kobo] state_dir = "~/.local/share/agu/kobo"` and `keep_latest = 14` in `agu.toml`
so the daily timer publishes today's edition and automatically archives unpinned
issues older than 14 days off your Kobo shelf on the next Sync.

To save (pin) a favorite edition so auto-pruning never removes it:

- **On Kobo:** add the edition to any Kobo Collection (for example `"Saved"`), then Sync.
- **In a browser:** open `<your-public-url>/kobo/<token>/shelf` to Save, Unsave, Delete, Restore, or download raw `.epub` files.
- **From the CLI:**
  ```bash
  agu kobo keep --store ~/.local/share/agu/kobo 2026-12-08
  agu kobo unkeep --store ~/.local/share/agu/kobo 2026-12-08
  agu kobo restore --store ~/.local/share/agu/kobo 2026-12-08
  agu kobo list --store ~/.local/share/agu/kobo --all
  agu kobo prune --store ~/.local/share/agu/kobo --keep 14
  ```

Publishing is idempotent: re-publishing the same profile, date, and EPUB bytes
returns the same book ID without creating duplicates.

## 4. Supported e-readers

Every running `agu` server serves device-neutral endpoints under your private bearer URL (never share or commit URLs containing `/shelf/<token>`, `/opds/<token>`, or `/kobo/<token>`):

- **KOReader / PocketBook / Boox / Readest (OPDS 1.2):** add `<public-url>/shelf/<token>/opds.xml` (or `<public-url>/opds/<token>`) as an OPDS catalog, and verify live with `agu deliver verify-opds --config agu.toml --public-url <public-url>`.
- **Any browser / Xteink / reMarkable / Supernote / direct download:** open `<public-url>/shelf/<token>/` or fetch `<public-url>/shelf/<token>/latest.epub` (or configure `[delivery.folder]` for Syncthing / Dropbox / microSD export).
- **Stock Kindle (`@kindle.com`) & PocketBook (`@pbsync.com`):** enable `[delivery.email]` and verify with `agu deliver test-email --config agu.toml`.
- **Stock Kobo (Nickel):** point `[OneStoreServices]` `api_endpoint` and `image_host` to `<public-url>/kobo/<token>` (generated via `agu setup` USB pairing or `agu shelf kobo-config`). `storeapi.kobo.com` pass-through is enabled by default so normal Kobo account sync and store purchases continue to work.

See [docs/EREADERS.md](EREADERS.md) for full testing checklists for every e-reader.

## 5. Manual systemd / Caddy deployment files (optional)

If you prefer generating standalone `systemd` unit files and a `Caddyfile.snippet` for a headless Raspberry Pi:

```bash
agu setup-pi --out deploy/pi \
  --config /home/pi/agu/agu.toml \
  --kobo-store /home/pi/.local/share/agu/kobo \
  --public-url https://<your-pi>.<your-tailnet>.ts.net
```
