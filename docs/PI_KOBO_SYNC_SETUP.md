# Self-hosted Kobo Sync (no Calibre required)

`agu-kobo` runs a small local Kobo Sync server directly from `agu`, backed by
SQLite and immutable validated EPUBs. It works on a Raspberry Pi, Linux, macOS,
or Windows without Calibre, Calibre-Web, custom device certificates, or a
central account.

## 1. Initialize and publish an edition

You can invoke the Kobo server either as `agu kobo ...` or `agu-kobo ...`:

```bash
agu kobo init --store ~/.local/share/agu/kobo

# Option A: Build today's edition and publish it straight into the Kobo store:
agu build --config agu.toml --publish-kobo ~/.local/share/agu/kobo

# Option B: Publish any existing EPUB file manually:
agu kobo publish --store ~/.local/share/agu/kobo \
  --epub output/agu-morning.epub --date 2026-12-02
```

Tip: set `[kobo] state_dir = "~/.local/share/agu/kobo"` and `keep_latest = 14` in `agu.toml`
so a daily timer builds today's edition, publishes it to Kobo, and automatically archives
unpinned issues older than 14 days off your Kobo shelf on the next Sync.

To save (pin) a specific favorite edition so auto-pruning never deletes it:

- **On Kobo:** add the edition to any Kobo Collection (for example `"Saved"`), then Sync.
- **In a browser:** open `<your-public-url>/kobo/<token>/shelf` to Save, Unsave, Delete, or Restore archived issues.
- **From the CLI:**
  ```bash
  agu kobo keep --store ~/.local/share/agu/kobo 2026-12-08
  agu kobo unkeep --store ~/.local/share/agu/kobo 2026-12-08
  agu kobo restore --store ~/.local/share/agu/kobo 2026-12-08
  agu kobo list --store ~/.local/share/agu/kobo --all
  ```

To generate ready-to-install user `systemd` units (`agu-kobo.service`, `agu-morning.service`,
`agu-morning.timer`) and a `Caddyfile.snippet` automatically:

```bash
agu setup-pi --out deploy/pi \
  --config /home/pi/agu/agu.toml \
  --kobo-store /home/pi/.local/share/agu/kobo \
  --public-url https://<your-pi>.<your-tailnet>.ts.net
```

Publishing is idempotent: re-publishing the same profile, date, and EPUB bytes
returns the same book ID without creating duplicates on Kobo.

## 2. Expose over trusted HTTPS (recommended on a Raspberry Pi)

Run `agu-kobo serve` bound to loopback (`127.0.0.1:8787`), then put a real
publicly trusted HTTPS certificate in front of it so stock Kobo firmware trusts
the connection with zero `.kobo/certificates/` modifications:

- **Tailscale Funnel** (works from any Wi-Fi, home or away):
  ```bash
  agu-kobo serve --store ~/.local/share/agu/kobo \
    --public-url https://<your-pi>.<your-tailnet>.ts.net
  # In another shell / systemd unit:
  tailscale funnel --bg 8787
  ```
- **Existing reverse proxy (Caddy / Nginx)** on your own domain:
  Forward `/kobo/` to `http://127.0.0.1:8787` and pass
  `--public-url https://<your-domain>`.

Store pass-through (`storeapi.kobo.com`) is enabled by default so normal Kobo
account sync and store purchases continue to work. Pass `--no-proxy` to run
completely offline.

## 3. Generate the private Kobo config snippet

```bash
agu-kobo kobo-config --store ~/.local/share/agu/kobo \
  --public-url https://<your-pi>.<your-tailnet>.ts.net \
  --output kobo-snippet.conf
```

Back up `.kobo/Kobo/Kobo eReader.conf` privately before editing, then merge only
the `api_endpoint` and `image_host` lines into `[OneStoreServices]`. Never share
or commit the file — the `/kobo/<token>` URL is a bearer credential.

Safely eject the Kobo, reconnect Wi-Fi, and tap ordinary stock **Sync**.
Each morning edition appears in **My Books** with its date and cover thumbnail;
subsequent Syncs deliver only new editions.
