# Minimal architecture

## Shape

A scheduled, short-lived **modular monolith**:

```text
TOML config
    |
RSS/Atom fetch -> normalize -> deduplicate -> select -> Edition -> EPUB 3
                       |                                    |
                    SQLite                              local file
                                                  |
                                   later: email / cloud upload
                                          static OPDS feed
```

The Pi can run this pipeline: three feeds, bounded HTTP concurrency, SQLite, and a short-lived extraction process are modest. The LOQ is unnecessary until image processing, local embeddings, LLMs, or large paper/PDF workloads have measured demand. The ThinkPad is development/control. No cloud component is needed for the MVP.

## Small domain boundary

Use two plain dataclasses:

- `Item`: source identity/priority, source item ID, canonical URL, title, author, UTC publication/first-seen timestamps, cleaned XHTML, full-feed-content flag, and estimated reading minutes.
- `Edition`: deterministic ID, profile name, generation timestamp, publication date, optional future target minutes, and ordered selected items. Source names currently define its ordered sections.

The core does not expose feedparser objects, HTTP responses, SQL rows, Kindle addresses, or Dropbox tokens. `Edition` prevents EPUB generation from treating the product as an arbitrary list of feed entries without introducing an editorial framework.

## Module responsibilities

- `feeds.py`: HTTP/feed parsing and per-source errors; conditional requests using ETag/Last-Modified when available.
- `extract.py`: prefer feed `content`, otherwise optional linked-page extraction with a timeout, size cap, and source policy.
- `models.py`: `Item` and configuration dataclasses.
- `storage.py`: SQLite schema and transactions; source fetch state and item identity/fingerprint.
- `select.py`: time window, source priority, stable tie-breaks, deduplication, and a safety limit.
- `epub.py`: render and package a self-contained EPUB 3.3.
- `pipeline.py`: callable application orchestration across ingestion, persistence, selection, and publication.
- `cli.py`: parse arguments/configuration, configure logs, invoke the pipeline, and choose exit status.

The CLI parses arguments/configuration and invokes `pipeline.py`; the pipeline has no dependency on `argparse` or terminal state.

Delivery belongs later in `delivery.py` as a few functions selected by config. Add separate modules only when a second implementation makes a file genuinely unwieldy.

Delivery has two capability classes but one artifact boundary:

- **stock adapters** send or copy the EPUB through Amazon email, supported Kobo cloud storage, or local/USB workflows;
- **enhanced publication** exposes immutable EPUBs through a newest-first OPDS 1.2 feed for KOReader/homebrew clients.

Neither class imports into the core. OPDS is generated from the same issue metadata as the EPUB and can be static files; no API framework, daemon, device registry, or push queue is required. A tiny JSON latest-issue manifest is optional only if a future constrained client cannot consume OPDS or needs hash verification. Do not create separate Kindle/Kobo protocols.

## Identity and reruns

Identity uses a source-scoped feed GUID when present, otherwise a normalized canonical URL, otherwise normalized title + source + publication day. Persist the SHA-256 item key in SQLite. An edition gets a deterministic ID from its profile name, local publication date, and ordered selected item keys. Build to a temporary file, perform a basic archive/XML check, then atomically replace the final output. EPUBCheck remains the authoritative development validator.

## Failure and resource policy

- Per-request connect/read timeouts, recognizable User-Agent, maximum response size, and low concurrency (start at 3).
- Phase 1 makes one bounded request per source. Add conservative retry/backoff only after real failure data justifies the extra traffic and delay.
- One broken feed/article is recorded and skipped; invalid final EPUB fails the command.
- Sanitize extracted XHTML, reject scripts/forms/iframes, download only explicitly supported images, and never copy cookies into logs.
- Cache only the bounded feed response needed to reuse a `304 Not Modified`; linked article responses are not retained. Add retention only after measured storage growth.

## Configuration and secrets

Use TOML (`tomllib` is in Python 3.11+) for non-secret configuration. SMTP/cloud credentials come from environment variables or a local permission-restricted secrets file excluded from version control; never put them in the portable config. Validate URLs and file paths at startup.

## Deployment

- MVP: virtual environment on ThinkPad; manual command.
- Personal automation: same command under a systemd user timer or cron on the Pi, with output on local disk/NAS.
- Enhanced delivery after MVP: atomically publish the output directory and static OPDS feed through an existing LAN HTTP server; KOReader pulls it.
- LOQ: later invoked as a separate batch worker only for measured heavy stages; never required by core.
- Hosted: a future API may enqueue the same application service with per-user configuration/storage, but the core remains free of web/auth/billing imports.

Docker, an application web framework, a task queue, PostgreSQL, an internal scheduler, and device-side clients are intentionally absent. An existing static HTTP server is sufficient when OPDS is enabled later.

## Initial dependencies

| Component | Choice | License / obligations | Reason |
|---|---|---|---|
| Runtime/storage/config/EPUB ZIP | Python 3.11+ stdlib (`sqlite3`, `tomllib`, `zipfile`, XML, email) | PSF; commercial use and redistribution allowed; retain notices when redistributing Python | Removes four dependencies |
| Feed parsing | feedparser | BSD-2-Clause; commercial/redistribution allowed; retain notice | Mature malformed-feed handling |
| HTTP | httpx | BSD-3-Clause; commercial/redistribution allowed; retain notice | Timeouts, limits, conditional requests |
| Extraction | trafilatura >=1.8 | Apache-2.0; commercial/redistribution allowed; retain license/NOTICE and note changes | Maintained extraction; versions before 1.8 were GPLv3+ ([license](https://github.com/adbar/trafilatura)) |
| Validation (dev/CI) | EPUBCheck 5.3.0 | BSD-3-Clause; commercial/redistribution allowed; retain notice | Official checker, not runtime |

Do not initially add BeautifulSoup, Jinja2, Pillow, an ORM, Click/Typer, Pydantic, or EbookLib. Trafilatura already handles extraction; `argparse` and SQLite are sufficient; the EPUB templates are tiny. **EbookLib is AGPL-3.0** ([repository](https://github.com/aerkalov/ebooklib)); commercial use is allowed, but distributing or offering a modified combined network application can create source-sharing obligations. Avoiding it preserves licensing optionality and direct EPUB packaging is small enough to own. Calibre is GPL-3.0 and remains an external test/reference tool, not a linked runtime dependency.

The MVP uses bounded major-version ranges rather than a lock file. Before release, pin resolved versions with hashes, retain third-party notices, and run an automated dependency-license audit. Service terms (Amazon, Dropbox, Google, Instapaper, publishers) are contractual and must be reviewed separately from software licenses. The project itself has no licence yet and must not be described as open source until one is chosen.
