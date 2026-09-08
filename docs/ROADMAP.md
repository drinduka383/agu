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

## Phase 1.5 — publication quality (implemented and software-validated)

The first Kobo test validated the technical MVP and gave positive evidence for
the finite morning edition: four articles, ~7 estimated minutes, and a coffee
finished together. See [the findings, exact changes, and validation](PHASE_1_5.md).

- Preserve source headings, paragraphs, lists, quotations, code, emphasis, and links.
- Omit unsupported media and associated captions together; retain text/code figures.
- Conservatively remove recognizable trailing UI, subscription, and press-contact blocks.
- Keep source sections and a compact two-level contents page; no section redesign.
- Keep the reading-time algorithm; record geographic relevance for later ranking.
- Regression fixtures, full tests, a rebuilt real issue, EPUBCheck, and comparison
  with the original issue are complete. The second physical Kobo read supplied Phase 1.6 findings.

Phase 1.5 stopped before Phase 2. Images were deferred in that pass.

## Phase 1.6 — publication-first proofreading (implemented and software-validated)

- Normalize long/dense body emphasis while preserving short emphasis and headings.
- Omit code blocks in the default morning presentation with one neutral note;
  preserve full code in extraction and rendering for a possible technical edition.
- Reduce prose links, remove detached navigation, and use one discreet provenance
  link per article. Keep the compact TOC and source sections.
- Include at most one qualifying lead figure per article, with bounded JPEG/PNG
  processing and local EPUB images, alt text, captions, and credits.
- Full regression suite, real sample, EPUBCheck, image/reference inspection, size
  comparison, and external review bundle: see [the Phase 1.6 report](PHASE_1_6.md).

The Phase 1.6 publication behavior remains the live pipeline while editorial
personalization is tested independently.

## Phase 2A — editorial-personalization prototype (historical policy)

Question: can one reader's interests and location inform a useful finite morning
read within one attention budget?

- TOML reader profile: 12 minutes, Kosovo, importance 1/2/3 interests.
- `Item` documents, explicitly grouped `Story` candidates, costed presentation
  options, and selected `EditionItem` plans.
- Inspectable deterministic signals; public-interest priority even without a
  personal-topic match; optional favorite sources confer only a small bonus.
- Whole-budget optimization with a hard time ceiling, no required story count,
  no fixed section template, no padding, and no rewriting.
- Controlled 22-report/20-story fixture, regression tests, and reproducible
  debug report (superseded by the Phase 2A.1 rerun).
- Full tests and curated review ZIP; [Phase 2A assessment](PHASE_2A.md).

Manual review found broad-topic overvaluation, engineering saturation, and
cross-budget churn. Its findings led to Phase 2A.1, not live-source integration.

## Phase 2A.1 — editorial policy refinement

- Admission by material importance, reader relevance/utility, or linked context;
  freshness and favorite sources cannot buy admission.
- Small topic hierarchy, separate utility applicability, explicit wider-consequence
  evidence, soft family saturation, novelty, and marginal additions/depth upgrades.
- No fill quota; quality-gated overrun up to 5%/60 seconds; stable expansion without
  a universal subset constraint or fixed section percentages.
- Same 22-report fixture; original Kosovo profile plus two synthetic readers;
  all three at 8/12/20 minutes, with per-candidate diagnostics and continuity checks.
- Invariant tests, complete regression suite, [findings](PHASE_2A_1.md),
  [debug report](EDITORIAL_DEBUG.md), [comparison](EDITORIAL_COMPARISON.md), and review ZIP.

**Stop for manual review before Phase 2B.** No live publication changes.

## Phase 2B — only after review

Connect a small, reviewed set of real source candidates to the agreed editorial
policy, establish trustworthy labels and real presentation costs, and evaluate
the resulting reading experience. Follow the [approved Phase 2B plan](PHASE_2B.md),
starting with its source-roster audit and freeze. Resolve the questions in
PHASE_2A_1.md first.
No implicit authorization for prose rewriting, a UI, AI, delivery, or a scheduler.

## Post-Phase-2B source generalization

The current eight sources are a controlled Phase 2B test pack, not the intended multi-user source universe. After Phase 2B is validated, source-pool construction should become an explicit deterministic stage before story selection:

1. a baseline layer for competent general and public-interest coverage;
2. a geographic layer for local, national, and regional coverage;
3. personal-interest packs for fields such as literature, pop culture, robotics, biomedical research, Formula 1, and economics.

Interests should activate specialist pools in addition to baseline and eligible geographic coverage. A user with no explicit interests must still receive a useful general morning edition and should not need to identify publishers manually.

A future source registry/catalog may record source ID, feed URL, language, geography, scope, topics, content mode, source health/usability, timestamp quality, reuse/access policy, and enabled status. Language-aware eligibility and deterministic pool construction should precede story selection. A database may become appropriate when scale, health history, or per-user eligibility requires it; Phase 2B does not introduce one.

Future framing work should preserve source plurality so common facts, disputed claims, omissions, and source-specific framing can be compared. It should not pretend that one numeric bias score is objective.

## Phase 3 — differentiation

Only after the base habit is proven:

- arXiv and PubMed metadata/abstract adapters;
- weekly literature-review layout with DOI/citation metadata;
- story clustering and inspectable internal selection explanations (never reader-facing ranking text);
- brief/standard/deep presentation choices, with provenance and without an engagement loop;
- import adapters for an existing Miniflux/FreshRSS/Wallabag instance.

## Later, only with evidence

Broader reader/client compatibility, multiple profiles/schedules, local embeddings, optional LLM ranking, and a configuration UI. Multi-user hosting, auth, billing, queues, cloud databases, and remote LOQ workers require actual external users or measured compute pressure.

Delivery and personal automation have no assigned Phase 2 work: systemd/cron,
retention, Kindle email, Kobo cloud adapters, and static OPDS 1.2 remain later,
separately approved capabilities. Publication core stays independent of transport.

A custom Kobo/Kindle downloader is later still: build it only if KOReader catalog sync cannot provide an acceptable daily pull workflow. First specify and publish a tested compatibility matrix; never make jailbreak installation part of the core application's setup.

## Stop/reconsider gates

- If Calibre Fetch News provides an equally pleasant issue with less effort, contribute recipes/themes there instead.
- If extraction failures dominate, narrow supported sources to full-content feeds rather than building a crawler.
- If delivery support burden exceeds publication work, remain a local EPUB generator and document device workflows.
- Before any hosted full-text product, obtain publisher permissions/licences and professional legal review.
