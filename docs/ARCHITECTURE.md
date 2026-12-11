# agu Architecture

**agu** is a single-binary pure-Go (`CGO_ENABLED=0`) application designed to run effortlessly on a Raspberry Pi, Linux, macOS, or Windows with zero Python/Calibre/Caddy/`tailscaled` dependencies.

## Package Overview

- `cmd/agu/main.go`: Unified CLI (`agu`, `setup`, `host`, `build`, `deliver`, `shelf`/`kobo`, `replay`, `status`, `doctor`, `feeds`, `init`, `setup-pi`, `import-history`, `version`). Running `agu` with no arguments opens the local settings studio in the default browser.
- `internal/assets`: `go:embed` static bundle containing 15 m NASA SRTM Prishtina contours (`prishtina_contours.json`), static Inter 4.1 `.ttf` fonts (`fonts/*.ttf`), and the compiled `shadcn/ui` settings app (`setup/*`).
- `internal/config`: `agu.toml` and standalone `ReaderProfile` loader/compiler, form-state validation/rendering, atomic save with `.bak` backup, and offline OPML feed import.
- `internal/text`: CJK + Latin/Albanian reading-time math, script detection, BCP-47 tag normalization, word-boundary exclusions, tracking-stripped URL deduplication, and multilingual factual-claim extraction.
- `internal/netguard`: Dial-time SSRF protection (blocking loopback, RFC1918, CGNAT, link-local, NAT64, IPv4-mapped IPv6, and legacy `inet_aton` literals), bounded HTTP downloads, and cross-origin redirect header stripping.
- `internal/model`: Canonical source-neutral structs (`Item`, `Edition`, `Story`, `StoryContentBlock`, `StoryProvenance`, `ArticleImage`).
- `internal/images`: Publisher-host URL trust validation, `og:image`/lead `<figure>` selection, Catmull-Rom resizing, grayscale e-ink encoding, and 180 KB size capping.
- `internal/feeds`: Concurrent conditional-GET RSS/Atom fetching (`gofeed`), `go-readability/v2` linked-page extraction, strict XML 1.0 allowlist XHTML sanitizer, and trailing boilerplate trimmer.
- `internal/kagi`: Isolated Kagi News batch capture, SHA-256 checksum-verified replay (`kind: "kaagu-kagi-batch"`), rich story normalization, cross-category duplicate merging, and selected-image caching.
- `internal/discovery`: Explicit topic vocabulary (`TERMS`), O(1) word-boundary `TextIndex`, profile-driven planner, and 6 credential-free research/release backends (`arxiv`, `openalex`, `github`, `pubmed` 2-step `esearch -> efetch`, `eric`, `plos`).
- `internal/render`: Structured story XHTML rendering (LaTeX inline math, provenance labels, deduplicated scannable points, PLOS CC-BY attribution), editorial information value, profile relevance scoring, and calm morning prose cleanup.
- `internal/epub`: Deterministic EPUB 3.3 builder + structural validator (`mimetype` first uncompressed, per-article `xml:lang`, multi-`<dc:language>`, Kobo `#story-top` footnote-popup guard, flowing CSS without `break-inside: avoid`), pure-Go in-memory KePub transformer (`div#book-columns`, `span.koboSpan`), and 4× BOX-averaged NASA SRTM `aperture` cover renderer using embedded Inter TTF fonts.
- `internal/state`: Atomic SQLite WAL store (`modernc.org/sqlite`) matching `var/agu.sqlite3` 1:1 (`feed_cache`, `published_stories`, `editions`, `edition_stories`) + legacy `history.json` import.
- `internal/pipeline`: Unified snapshot capture/replay (`schema: 2`, `kind: "agu-unified-edition"`), permutation-invariant Union-Find deduplication, multilingual scoring, and organic quota-free composition.
- `internal/kobo`: Wireless shelf & sync server (`kobo-sync.sqlite3` 1:1 schema) serving device-neutral `/shelf/<token>/`, `/shelf/<token>/opds.xml`, `/opds/<token>`, and `/shelf/<token>/latest.epub` alongside native Kobo Nickel Sync (`/kobo/<token>`, `storeapi.kobo.com` pass-through proxy, KePub packaging, Kobo Collection auto-pinning, and rolling prune).
- `internal/deliver`: Pure-Go stdlib device-neutral delivery channels — SMTP/TLS email delivery (STARTTLS 587 / implicit TLS 465, RFC 5322 MIME EPUB attachment, env-only credentials) for Kindle/PocketBook, atomic folder export (`agu-YYYY-MM-DD.epub` + `agu-latest.epub` + rolling retention) for Syncthing/Dropbox/Xteink/Boox/SD, and live OPDS 1.2 Atom catalog verification.
- `internal/host`: Embedded `tailscale.com/tsnet` Funnel, system Tailscale CLI auto-detection, embedded `certmagic` auto-HTTPS, cross-platform user background service installer (`systemd --user`, `launchd`, Windows Task Scheduler), live HTTPS `/ping` verifier, safe backup-first USB Kobo pairing, offline `agu doctor`, and `agu setup-pi`.
- `internal/setup`: Loopback-only HTTP server with CSRF + same-origin guards serving `setup-ui/` and hosting/pairing APIs.
- `setup-ui/`: Vite + React + TypeScript + Tailwind v4 + `shadcn/ui` settings & hosting studio compiling into `internal/assets/setup/`.
- `site/`: Static monochrome landing & download page ready for GitHub Pages.
