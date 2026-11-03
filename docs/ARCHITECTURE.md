# Minimal architecture

## Shape

A short-lived **modular monolith**, invoked manually today:

```text
TOML config
    |
RSS/Atom fetch -> normalize -> deduplicate -> select
                       |                       |
                    SQLite              optional extraction
                                               |
                                     images + morning presentation
                                               |
                                         Edition -> EPUB 3
                                                      |
                                                  local file
```

The Pi can run this pipeline: three feeds, bounded HTTP concurrency, SQLite, and a short-lived extraction process are modest. The LOQ is unnecessary until image processing, local embeddings, LLMs, or large paper/PDF workloads have measured demand. The ThinkPad is development/control. No cloud component is needed for the MVP.

## Small domain boundary

Use plain dataclasses:

- `Item`: source identity/priority, source item ID, canonical URL, title, author, UTC publication/first-seen timestamps, cleaned XHTML, full-feed-content flag, estimated reading minutes, optional `ArticleImage`, and an optional publication section label.
- `ArticleImage`: source URL, alt text, caption/credit text, and validated bytes, MIME type, and dimensions. Its local filename is derived from the processed image hash.
- `Edition`: deterministic ID, profile name, generation timestamp, publication date, optional target minutes, and ordered selected items. Explicit section labels define publication sections; source names are the compatibility fallback for historical and live inputs.

The core does not expose feedparser objects, HTTP responses, SQL rows, delivery addresses, or service credentials. `Edition` is the single input to the canonical EPUB renderer.

## Deterministic-alpha boundaries

`ReaderProfile` is an agu-owned editorial model containing structured location, reading languages, a reading-time range, broad and specific 0–3 interest weights, exclusions, world-news appetite, and explicit local-news policy/useful categories. The existing selector consumes its compatibility fields unchanged.

Tally is not part of agu architecture. Its first-alpha responses were temporary bootstrap data only. Future onboarding will be an agu-owned setup page writing agu-owned profile storage; that UI and storage are outside this milestone. Delivery configuration is separate from editorial personalization.

Every reader-facing edition, regardless of whether its stories came from live feeds, frozen fixtures, manual work, deterministic discovery, or later treatment stages, passes through the same `Edition` → EPUB renderer. The renderer presents the publication and never profile explanations, selection reasons, or other internal editorial reasoning.

The next intended boundary is `ReaderProfile` → deterministic `DiscoveryPlan`. `DiscoveryPlan` is not implemented here.

## Phase 2A.1 editorial boundary

The existing live pipeline above is preserved. The separately invoked prototype is:

```text
reader TOML + annotated source-document fixtures
    -> Story (explicit event ID; one or more Item records)
    -> substantive admission + separate reader/importance signals
    -> marginal additions/depth upgrades under a soft time budget
    -> ordered EditionItem plans + separate development report
```

- `ReaderProfile`: agu-owned location, language, reading-time, weighted-interest, exclusion, world-news, and local-information policy. Compatibility fields preserve the frozen selector's current inputs. Delivery and account data do not belong in this model.
- `Story`: stable event ID, title, original `Item` records, topic/location labels,
  scope, public importance, confidence, and costed `PresentationOption` values.
  Broader-consequence labels, utility kinds, and utility applicability (topics, places, tools)
  distinguish significance/usefulness from topic match. Optional `context_for`
  event IDs let context compete only after a related story earns space.
  Only explicit identical event IDs merge; conflicting annotations are rejected.
  Duplicate reports do not increase importance/confidence or renew an event's age.
- `PresentationOption`: brief/standard/deep plus estimated seconds. These are
  fixture-authored planning options; short prose is not silently synthesized.
- `EditionItem`: story, section, chosen depth, and seconds. Tuple position defines
  reading order. No score, reader profile, or explanation belongs in this object.
- `editorial.py`: pure callable `select_edition(candidates, profile, now=...)`.
  `EditorialResult.ranking` contains the debug-only admission/signal assessments;
  `.trace` records marginal assembly actions; `.items` contains the edition plan.
  `editorial_demo.py` loads the fixture and renders
  Markdown, independent of argparse/terminal state in the selector itself.

Admission cannot be purchased with freshness or source affinity. A small topic
table makes broad interest weaker than explicit narrower interest; a level-3
registered narrow interest can establish admission. Utility needs separately
declared applicability, with a practical affected-location fallback for actionable
local information. Global scope alone does not establish public
priority. Greedy marginal assembly discounts repeated broad topic families and
compares additions with depth upgrades. Saturation remains soft; time cost and
the quality floor relax only while larger editions retain substantial spare budget. New stories enter at their least-cost
supplied responsible treatment. No evictions or fixed category quotas are used.
The target allows underfill and a quality-gated 5% overrun capped at 60 seconds.
This favors continuity, not a global numeric optimum or a universal subset rule.
The original policy is in [PHASE_2A_1.md](PHASE_2A_1.md); the bounded real-data calibration is in [PHASE_2A_2.md](PHASE_2A_2.md).

Future source adapters can continue producing `Item`; an annotation/grouping
stage can supply `Story` without changing extraction/storage. Before using this
in publication, supply real presentation text and measured costs, then deliberately
change the `Edition`/renderer boundary from raw `Item` to `EditionItem`. Do not
pretend an existing full article fits a selected brief cost. No database migration,
plugin framework, additional dependency, or delivery coupling is required now.

## Module responsibilities

- `feeds.py`: HTTP/feed parsing and per-source errors; conditional requests using ETag/Last-Modified when available.
- `extract.py`: prefer feed `content`, otherwise optional linked-page extraction with a timeout, size cap, and source policy.
- `images.py`: choose one explicit lead figure, retrieve a bounded publisher-host image, validate/resize it with Pillow, and omit failures and duplicates.
- `presentation.py`: apply the default morning policy to copies of extracted items: normalize excessive emphasis, omit block code, reduce links, and recalculate the existing text estimate.
- `models.py`: source, publication, reader-profile, story, and edition-choice dataclasses.
- `storage.py`: SQLite schema and transactions; source fetch state and item identity/fingerprint.
- `select.py`: legacy live time window, source priority, stable tie-breaks, deduplication, and a safety limit.
- `editorial.py` / `editorial_demo.py`: the separate Phase 2A.2 calibrated admission/composition experiment and debug/comparison runner.
- `epub.py`: render and package a self-contained EPUB 3.3.
- `pipeline.py`: callable application orchestration across ingestion, persistence, selection, and publication.
- `cli.py`: parse arguments/configuration, configure logs, invoke the pipeline, and choose exit status.

The CLI parses arguments/configuration and invokes `pipeline.py`; the pipeline has no dependency on `argparse` or terminal state.

Phase 1.5 uses one allowlist sanitizer for feed HTML and linked-page content.
Trafilatura returns structured XML, which is mapped to HTML before sanitization;
plain-text extraction is no longer used for article bodies. `lxml`, already
installed through Trafilatura and now declared directly, parses and serializes
the XHTML. Unsupported media and detached captions are pruned before semantic
context is lost. Footer cleanup uses corroborated trailing patterns rather than
publisher selectors. Phase 1.6 captures one image candidate from the original
markup before omission; successful images are rendered separately with their
captions, while failed/unsupported media remain absent. The EPUB renderer and
extracted XHTML still support full code; the morning policy sits after extraction
and image preparation, before `Edition` construction. There is no new profile UI.
Details are in the [Phase 1.6 report](PHASE_1_6.md).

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
- Sanitize extracted XHTML, reject scripts/forms/iframes and unsafe link targets, and never copy cookies into logs. Images use a stricter publisher-host HTTPS/no-redirect policy, with download, decoded-pixel, dimension, and packaged-byte caps. Decode serially for bounded memory; omit images and captions together on failure.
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
| HTML parsing/serialization | lxml >=5,<7 | BSD-3-Clause; retain notices | Already installed with Trafilatura; explicit dependency for semantic sanitization |
| Image validation/resizing | Pillow >=12,<13 | MIT-CMU; retain Pillow and bundled-codec notices when redistributing binaries | Added in Phase 1.6 for bounded decoding, orientation, resizing, and metadata removal; [decision](PHASE_1_6.md) |
| Validation (dev/CI) | EPUBCheck 5.3.0 | BSD-3-Clause; commercial/redistribution allowed; retain notice | Official checker, not runtime |

Do not add BeautifulSoup, Jinja2, an ORM, Click/Typer, Pydantic, or EbookLib. Trafilatura already handles extraction; `argparse` and SQLite are sufficient; the EPUB templates are tiny. **EbookLib is AGPL-3.0** ([repository](https://github.com/aerkalov/ebooklib)); commercial use is allowed, but distributing or offering a modified combined network application can create source-sharing obligations. Avoiding it preserves licensing optionality and direct EPUB packaging is small enough to own. Calibre is GPL-3.0 and remains an external test/reference tool, not a linked runtime dependency.

The MVP uses bounded major-version ranges rather than a lock file. Before release, pin resolved versions with hashes, retain third-party notices, and run an automated dependency-license audit. Service terms (Amazon, Dropbox, Google, Instapaper, publishers) are contractual and must be reviewed separately from software licenses. The project itself has no licence yet and must not be described as open source until one is chosen.
