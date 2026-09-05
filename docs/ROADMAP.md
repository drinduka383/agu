# Roadmap and acceptance

Each phase ends with a use/no-use decision. Dates are deliberately absent.

## Phase 0 — discovery (complete)

- Delivery, EPUB, competitor, licensing, and risk research.
- Architecture and scope decision.
- No proof-of-concept: W3C EPUB packaging, EPUBCheck, Calibre recipes, and KindleEar already establish technical feasibility. The remaining uncertainty is product usefulness, which only a real MVP can test.
- Enhanced-device research: use KOReader/OPDS before custom clients; no MVP scope change.

## Phase 1 — smallest useful MVP

- One sample TOML profile with three RSS/Atom feeds.
- Fetch items in an explicit UTC interval (CLI default: previous 24 hours).
- Use feed-provided full content; optionally extract the linked page per source.
- Normalize safe XHTML, deduplicate, group by source, and generate one local EPUB.
- SQLite stores bounded source response/cache headers and item identity.
- One sample configuration, one end-to-end fixture test, and setup/run documentation.

### Objective acceptance criteria

- A documented command exits 0 and atomically writes one EPUB for fixed local fixtures without network access.
- EPUBCheck reports zero errors; warnings are either zero or explicitly documented.
- The edition has a unique identifier, title, language, generation timestamp, title page, reading-time estimate, clickable two-level TOC, source sections, and article headings.
- Each article includes title, source link, and available author/date; body remains readable with images disabled.
- Output order and article IDs are identical for identical config, input fixtures, and clock.
- Duplicate GUID/URL/fingerprint inputs appear once; a repeated run does not create duplicate database rows or article entries.
- One malformed feed and one failed article fetch are logged and do not prevent remaining sources from producing an issue. Failure of every source returns non-zero and does not replace a prior valid issue.
- Network calls have timeouts, response-size limits, bounded concurrency, conditional fetch support, and no secrets in logs.
- External HTML cannot introduce script, forms, iframes, remote CSS, or path traversal into the EPUB.
- EPUBCheck reports zero errors/warnings for the real sample. Before claiming device compatibility, smoke-test current Calibre, one other independent reader, one stock Kobo, and Amazon Send-to-Kindle conversion.
- On a Raspberry Pi 3 with three representative feeds, a measured run completes within 5 minutes and peaks below 256 MiB RAM. This is a validation budget, not a performance promise.

## Phase 2 — personal reliability

Only if Drin reads the generated issue repeatedly:

- systemd timer/cron recipe, retention policy, clearer run summaries;
- optional images with size/dimension caps;
- deterministic keyword/source-priority selection;
- deterministic Quick/Regular/Long attention budgets using measured reading time, only after the basic estimate is evaluated;
- opt-in Kindle email and supported-model Kobo cloud upload adapters;
- optional static OPDS 1.2 feed, tested through KOReader on one Kobo 4.x configuration and one known-good jailbroken Kindle.

## Phase 3 — differentiation

Only after the base habit is proven:

- arXiv and PubMed metadata/abstract adapters;
- weekly literature-review layout with DOI/citation metadata;
- story clustering and explainable “selected because” rules;
- brief/standard/deep presentation choices, with provenance and without an engagement loop;
- import adapters for an existing Miniflux/FreshRSS/Wallabag instance.

## Later, only with evidence

Broader reader/client compatibility, multiple profiles/schedules, local embeddings, optional LLM ranking, and a configuration UI. Multi-user hosting, auth, billing, queues, cloud databases, and remote LOQ workers require actual external users or measured compute pressure.

A custom Kobo/Kindle downloader is later still: build it only if KOReader catalog sync cannot provide an acceptable daily pull workflow. First specify and publish a tested compatibility matrix; never make jailbreak installation part of the core application's setup.

## Stop/reconsider gates

- If Calibre Fetch News provides an equally pleasant issue with less effort, contribute recipes/themes there instead.
- If extraction failures dominate, narrow supported sources to full-content feeds rather than building a crawler.
- If delivery support burden exceeds publication work, remain a local EPUB generator and document device workflows.
- Before any hosted full-text product, obtain publisher permissions/licences and professional legal review.
