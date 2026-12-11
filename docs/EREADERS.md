# E-Reader Setup & Verification Guide

**agu** produces standard, W3C EPUBCheck-validated **EPUB 3.3** files (with optional automatic KePub conversion for Kobo) and delivers them over four built-in channels — all inside the single `agu` binary:

1. **Wireless Shelf & OPDS 1.2 Server** (`agu host`) — serves `/shelf/<token>/`, `/shelf/<token>/opds.xml` (and `/opds/<token>`), `/shelf/<token>/latest.epub`, and `/kobo/<token>` over trusted HTTPS.
2. **Email Delivery** (`[delivery.email]`) — sends `agu-YYYY-MM-DD.epub` automatically over SMTP/TLS (STARTTLS on port 587 or implicit TLS on port 465).
3. **Sync Folder Export** (`[delivery.folder]`) — atomically writes `agu-YYYY-MM-DD.epub` and `agu-latest.epub` (with optional rolling pruning) into any folder synced by Syncthing, Dropbox, Nextcloud, BooxDrop, or mounted microSD/USB storage.
4. **Native Kobo Sync** (`/kobo/<token>`) — syncs directly into stock Kobo firmware with KePub packaging, collection auto-pinning, and `storeapi.kobo.com` pass-through.

> **Security note:** Never share, log, or commit URLs containing `/shelf/<token>`, `/opds/<token>`, or `/kobo/<token>`, and never put SMTP passwords directly in `agu.toml` (always use `password_env`, default `AGU_SMTP_PASSWORD`).

---

## Compatibility & Verification Matrix

| E-Reader | Primary Delivery Method | Automatic Daily Sync? | Verification Status |
|---|---|---|---|
| **Kobo** (Clara, Libra, Sage, Elipsa — stock Nickel) | Native Kobo Sync (`/kobo/<token>`) or OPDS via KOReader | Yes — tap Sync | Hardware-verified (Kobo Clara BW) + automated unit/protocol tests |
| **Kindle** (Paperwhite, Basic, Scribe, Oasis — stock) | Email (`[delivery.email]` → `@kindle.com`) or Send to Kindle web/app | Yes — arrives over Wi-Fi | Protocol-tested (SMTP/TLS + MIME) + W3C EPUBCheck 5.3.0 |
| **PocketBook** (Era, Verse, InkPad — stock) | Built-in OPDS 1.2 (`/shelf/<token>/opds.xml`), `@pbsync.com` email, or Dropbox folder | Yes | Protocol-tested (OPDS 1.2 Atom XML + SMTP/TLS) + W3C EPUBCheck 5.3.0 |
| **KOReader** (on Kobo, Kindle, PocketBook, Android, Linux) | OPDS 1.2 (`/shelf/<token>/opds.xml` or `/opds/<token>`) | On-demand in 2 taps | Protocol-tested (OPDS 1.2 Atom XML) + W3C EPUBCheck 5.3.0 |
| **Onyx Boox / Bigme / Android E-Ink** | OPDS 1.2 (KOReader / Readest), Syncthing folder (`[delivery.folder]`), or `/shelf/<token>/` | Yes (Syncthing) / 2 taps (OPDS) | Protocol-tested (OPDS 1.2 + atomic folder export) + W3C EPUBCheck 5.3.0 |
| **Xteink** (X3, X4, CrossPoint) & minimal SD / Wi-Fi readers | Sync folder (`[delivery.folder]` → microSD / Wi-Fi transfer) or `/shelf/<token>/latest.epub` | Folder/SD sync or browser pull | File-format verified (W3C EPUBCheck 5.3.0 + atomic folder export) |
| **reMarkable / Supernote / USB-only readers** | Sync folder (`[delivery.folder]`) or web shelf (`/shelf/<token>/`) | Manual / companion app | File-format verified (W3C EPUBCheck 5.3.0 + atomic folder export) |

---

## Baseline Preflight (All E-Readers)

Before testing a specific device, verify your config and build one clean edition offline or live:

```bash
# 1. Validate agu.toml, SQLite state, and configured delivery channels (offline):
agu doctor --config agu.toml

# 2. Build today's edition (or add --review for a dry run without mutating state):
agu build --config agu.toml --review
```

If you want to strictly validate the generated EPUB against the W3C EPUB 3.3 spec (optional, requires Java + [EPUBCheck](https://github.com/w3c/epubcheck/releases)):

```bash
java -jar epubcheck.jar output/YYYY-MM-DD/agu-YYYY-MM-DD.epub
```

---

## 1. Kindle (Stock Amazon Firmware)

Stock Kindles do not support OPDS catalogs, so `agu` delivers morning editions via Amazon's **Send to Kindle** email gateway (`@kindle.com`) using built-in SMTP/TLS (`[delivery.email]`). Amazon converts the incoming EPUB 3.3 cleanly into Kindle format and pushes it over Wi-Fi.

### Setup

1. Find your device's `@kindle.com` address in Amazon **Manage Your Content and Devices → Preferences → Personal Document Settings**.
2. Add your sending email address (for example `you@fastmail.com` or `you@gmail.com`) to Amazon's **Approved Personal Document E-mail List**.
3. Configure `[delivery.email]` in **agu setup → Delivery → Email delivery** or directly in `agu.toml`:

   ```toml
   [delivery.email]
   enabled = true
   smtp_host = "smtp.fastmail.com"   # or smtp.gmail.com, smtp.mailbox.org, etc.
   smtp_port = 587                   # 587 (STARTTLS) or 465 (implicit TLS)
   username = "you@example.com"
   password_env = "AGU_SMTP_PASSWORD"
   from = "you@example.com"
   to = "your-device@kindle.com"
   ```

4. Export your SMTP app password in the environment where `agu build` runs (never commit it to `agu.toml`):

   ```bash
   export AGU_SMTP_PASSWORD="your-app-specific-password"
   ```

   *(On Windows PowerShell: `$env:AGU_SMTP_PASSWORD = "your-app-specific-password"`.)*

### Testing Checklist

1. **Offline config check:** `agu doctor --config agu.toml` — confirms `email_delivery` is `ok` and `AGU_SMTP_PASSWORD` is present (without printing the password).
2. **Send a minimal test EPUB:**
   - In `agu setup`: click **Send test email** under **Delivery → Email delivery**, **or**
   - From CLI:
     ```bash
     agu deliver test-email --config agu.toml
     ```
   Expect JSON output with `"sent": true`.
3. **Device check:** Wait 1–2 minutes with Wi-Fi enabled on your Kindle, confirm **"agu (Test)"** appears in your Library, open it, and verify typography and pagination.
4. **Full edition test:** Run `agu build --config agu.toml` and confirm `"email_delivery": {"sent": true, ...}` in the output.

> **Alternative (no SMTP needed):** Open `<public-url>/shelf/<token>/` on your phone or computer, download `agu-YYYY-MM-DD.epub`, and drop it onto [amazon.com/sendtokindle](https://www.amazon.com/sendtokindle).

---

## 2. PocketBook (Stock Firmware)

Stock PocketBook readers support **three** native `agu` delivery paths out of the box:

- **Option A — Built-in OPDS 1.2 (recommended, zero third-party mail):** Add your private `/shelf/<token>/opds.xml` catalog in PocketBook's built-in **Browser / Network Services / OPDS** catalog settings.
- **Option B — Send-to-PocketBook Email:** Configure `[delivery.email]` exactly as in the Kindle section above, setting `to = "you@pbsync.com"` and approving your `from` address in your PocketBook account.
- **Option C — Dropbox Sync:** Enable `[delivery.folder]` pointing at your synced `Dropbox/Apps/Dropbox PocketBook/agu` directory so PocketBook pulls new editions automatically.

### Testing Checklist

- **If using OPDS 1.2:**
  1. Start `agu host --store var/shelf --mode tsnet` (or your chosen hosting mode).
  2. Run:
     ```bash
     agu deliver verify-opds --config agu.toml --public-url https://<your-host>
     ```
     Expect `"ok": true` and `"entry_count"` matching your published editions.
  3. Open your OPDS catalog on the PocketBook, download today's edition, and verify covers, multilingual hyphenation, and chapter navigation.
- **If using Send-to-PocketBook:** Run `agu deliver test-email --config agu.toml` and confirm `"agu (Test)"` arrives in the PocketBook library.
- **If using Dropbox folder sync:** Run `agu deliver export-folder --config agu.toml --epub output/YYYY-MM-DD/agu-YYYY-MM-DD.epub`, let Dropbox sync, and tap Sync on PocketBook.

---

## 3. KOReader (Any Device)

KOReader has native, rock-solid **OPDS 1.2** support across Kobo, Kindle (jailbroken), PocketBook, Boox, Android, and Linux.

### Setup

1. Run your wireless shelf server:
   ```bash
   agu host --store var/shelf --mode tsnet
   ```
   *(Or start hosting inside `agu setup → Delivery → Wireless shelf & sync`.)*
2. Build and publish at least one edition:
   ```bash
   agu build --config agu.toml --publish-shelf var/shelf
   ```
3. Copy your private **OPDS 1.2 URL** (`https://<your-host>/shelf/<token>/opds.xml` or `https://<your-host>/opds/<token>`) from `agu setup → Show reader links`.
4. In KOReader: open **Top menu → Search (magnifying glass) → OPDS catalog → + (Add catalog)**, name it `agu`, and paste your private OPDS URL.

### Testing Checklist

1. Verify HTTPS + OPDS from your computer first:
   ```bash
   agu deliver verify-opds --config agu.toml --public-url https://<your-host>
   ```
   Confirm `"ok": true` and `entry_count >= 1`.
2. In KOReader, open the `agu` OPDS catalog and confirm your editions list with cover thumbnails and summaries.
3. Tap an edition to download and open it; check table of contents, section breaks, embedded grayscale images (if enabled), and multi-language hyphenation.

---

## 4. Onyx Boox, Bigme & Android E-Ink Readers

Android e-ink tablets give you the widest choice of workflows:

- **Option A — Automatic silent sync (Syncthing):** Install Syncthing on both your `agu` host and your Boox tablet, share a folder (e.g. `~/Sync/agu` ↔ `/Books/agu`), and enable `[delivery.folder]` in `agu.toml`:
  ```toml
  [delivery.folder]
  enabled = true
  path = "~/Sync/agu"
  keep_latest = 14
  ```
  Each morning build writes `agu-YYYY-MM-DD.epub` and updates `agu-latest.epub`, pruning unpinned issues older than 14 days without touching any other books in the folder.
- **Option B — OPDS 1.2:** Add `<public-url>/shelf/<token>/opds.xml` in **KOReader**, **Readest**, **Moon+ Reader**, or **BookFusion**.
- **Option C — Web Shelf / BooxDrop:** Bookmark `<public-url>/shelf/<token>/` in NeoBrowser or EInkBro to tap and download today's `.epub` directly into NeoReader.

### Testing Checklist

1. **For Syncthing / folder export:**
   ```bash
   agu deliver export-folder --config agu.toml --epub output/YYYY-MM-DD/agu-YYYY-MM-DD.epub
   ```
   Confirm both `agu-YYYY-MM-DD.epub` and `agu-latest.epub` appear on your Boox tablet and open cleanly in NeoReader or KOReader.
2. **For OPDS 1.2:** Run `agu deliver verify-opds --config agu.toml --public-url https://<your-host>` and verify a download inside your reader app.

---

## 5. Xteink (X3 / X4 / CrossPoint) & Minimal E-Ink Readers

Lightweight e-ink readers such as the **Xteink X3 / X4** (both stock firmware and community **CrossPoint** firmware), **reMarkable**, **Supernote**, and USB/microSD readers work best with plain, clean **EPUB 3.3** files and either folder sync or direct HTTP download.

### Setup

- **Option A — Synced Folder / microSD (`[delivery.folder]`):** Point `[delivery.folder].path` to your mounted microSD card folder, staging directory, or local sync folder. `agu` writes both dated `agu-YYYY-MM-DD.epub` and a stable `agu-latest.epub` filename, and automatically removes expired `agu-*.epub` files while leaving all your other books untouched.
- **Option B — Direct Web Shelf / Latest EPUB:** With `agu host` running, pull `https://<your-host>/shelf/<token>/latest.epub` or browse `https://<your-host>/shelf/<token>/` (and if running CrossPoint firmware with OPDS enabled, point it at `https://<your-host>/shelf/<token>/opds.xml`).
- **Tip for very small or low-RAM displays:** In `agu setup → Delivery`, you can switch **Basic cover** on (for a fast, minimal typography-only title page) and optionally toggle **Article photos** off to keep each morning EPUB tiny (typically 30–80 KB).

### Testing Checklist

1. Run `agu build --config agu.toml` (with `fetch_images = false` if you want minimal file size) and check file size and validity.
2. Test folder export:
   ```bash
   agu deliver export-folder --config agu.toml --epub output/YYYY-MM-DD/agu-YYYY-MM-DD.epub
   ```
   Verify `agu-YYYY-MM-DD.epub` and `agu-latest.epub` are written cleanly.
3. Transfer or sync `agu-YYYY-MM-DD.epub` to the device, open it, and verify:
   - Cover / title page renders cleanly without layout overflow.
   - Chapter navigation / table of contents jumps cleanly between stories.
   - Paragraphs flow smoothly without artificial blank gaps.

---

## 6. Kobo (Stock Nickel Firmware)

For stock Kobo devices (Clara, Libra, Sage, Elipsa), `agu` includes a native Kobo Sync endpoint (`/kobo/<token>`) that packages your EPUB as **KePub** on the fly, serves crisp e-ink covers, proxies `storeapi.kobo.com` so normal Kobo purchases and account sync keep working, and preserves any edition you add to a Kobo **Collection**.

### Setup

1. Start hosting with `agu host --store var/kobo --mode tsnet` (or inside `agu setup → Delivery → Wireless shelf & sync`).
2. Pair your Kobo in one of two safe ways:
   - **Automatic backup-first USB pairing (in `agu setup`):** Connect your Kobo over USB, click **Scan USB Kobo**, confirm the timestamped backup checkbox, and click **Backup & pair Kobo**. `agu` saves a private backup of `Kobo eReader.conf` before updating only `[OneStoreServices]`.
   - **Manual snippet:** Run:
     ```bash
     agu shelf kobo-config --store var/kobo --public-url https://<your-host> --output kobo-snippet.conf
     ```
     Back up `.kobo/Kobo/Kobo eReader.conf` yourself, then paste the `[OneStoreServices]` lines into it.
3. Safely eject your Kobo and tap **Sync**.

### Testing Checklist

1. **HTTPS reachability:** Click **Test HTTPS** in `agu setup` (verifies `GET https://<your-host>/ping` returns `ok`).
2. **Publish & sync:** Run `agu build --config agu.toml --publish-shelf var/kobo`, tap **Sync** on Kobo, and confirm today's edition downloads with its cover and opens in KePub pagination.
3. **Pinning & pruning:** Add an edition to a Kobo Collection (e.g. `Saved`), sync again, and confirm `agu shelf list --store var/kobo` marks it `"pinned": true` so `agu shelf prune --keep 14` never removes it.
4. **Store pass-through:** Confirm existing Kobo store books and account sync remain intact.

---

## Managing Your Wireless Shelf (Any Reader)

Whether you connect via OPDS, Web Shelf, or Kobo Sync, the same store commands manage your archive:

```bash
agu shelf list --store var/shelf --all
agu shelf keep --store var/shelf 2026-12-10     # pin so pruning never removes it
agu shelf unkeep --store var/shelf 2026-12-10
agu shelf restore --store var/shelf 2026-12-10  # bring back an archived issue
agu shelf prune --store var/shelf --keep 14
```

You can also open `https://<your-host>/shelf/<token>/` in any browser to save, restore, delete, or download any edition as a plain `.epub`.
