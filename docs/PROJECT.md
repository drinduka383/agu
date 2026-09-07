# Project discovery

Research snapshot: 2026-09-04. Project name: **agu** (adopted after Phase 2A.1).

## North star

**agu is a finite, personalized morning edition for your e-reader.** It should feel like a finite newspaper or morning briefing: useful during coffee, breakfast, a commute, or a café morning, then finished. Its attention philosophy is “enough information for now,” without an infinite feed, engagement loop, or notification treadmill. Quiet automatic delivery remains a future capability, not part of the current prototype.

Morning is the flagship, not a permanent domain restriction. The core object is an `Edition`, so later profiles could represent a lunch brief, evening review, weekend edition, research review, topic or hobby digest, or custom publication. Phase 1 implements only one local morning-first edition.

## Decision

Build the project as a **programmable edition engine**, not as another RSS reader. Calibre and KindleEar already solve “feeds to Kindle” broadly. The useful gap is a small, deterministic, local-first pipeline that selects before publication and produces a calm, finite, cross-device issue. Research-aware and explainable selection is an important future differentiator, not the product's only identity.

The first milestone is worth building because it is small and tests the real differentiator: whether the generated newspaper is pleasant enough to read repeatedly. Stop if three weeks of personal use do not beat Calibre Fetch News for Drin's workflow.

## Primary experience

The intended reader inputs are morning time available, location, and interests
with importance 1/2/3. Following a writer, publisher, company, feed, or research
source may improve relevance but does not reserve space. The finite budget is
authoritative. Personalization should be felt in the choices; scoring and
“shown because you like…” explanations stay out of the newspaper.

Current local publication path:

1. Edit a TOML file containing three feeds and priorities.
2. Run one command for a UTC interval (the default is the previous 24 hours).
3. Receive one finite, dated morning-edition EPUB grouped by source, with failures summarized at the end.
4. Open it locally in Calibre or another reader. Delivery is deliberately post-MVP.

Phase 2A.1 separately tests admission and marginal editorial composition at
8/12/20 minutes with fictional, annotated candidates and three reader profiles.
See [the report](PHASE_2A_1.md). It does not replace this path.

## Goals

- Deterministic RSS/Atom ingestion, normalization, deduplication, selection, and EPUB 3 output.
- Local-first execution on Linux and Raspberry Pi-class hardware.
- A core pipeline with no knowledge of accounts, billing, cloud vendors, or devices.
- Failure isolation per source and enough recorded state to rerun safely.
- Explicit provenance: source name, canonical link, author/date when known.
- A lightweight reading-time estimate and edition model that do not lock future composition to article counts.

## Non-goals for the MVP

- AI, web UI, login, multi-tenancy, queues, plugins, containers, scheduling UI, automatic delivery, arbitrary-site crawling, research APIs, and remote LOQ workers.
- Perfect extraction from every website or bypassing paywalls/anti-bot controls.
- A permanent full-text news archive.
- Attention-budget optimization or brief/standard/deep editorial rewriting.

## Principles

- EPUB is the product artifact; Kindle and Kobo are replaceable delivery adapters.
- Prefer feed-provided full content. Fetch linked pages only when configured and permitted.
- Store operational metadata by default, not an indefinite copy of every article.
- One process, one SQLite database, one configuration file, one output directory.
- Cron/systemd timers schedule the command; the application does not own a scheduler.
- A source failure degrades the issue rather than aborting it.
- Dates are stored in UTC and rendered in the configured publication timezone.
- `max_items` remains a legacy MVP safety ceiling. The Phase 2A.1 prototype instead
  admits substantively important/relevant/contextual stories, then assembles a
  finite time-budgeted plan. Underfill is valid; strong contributions may justify
  a small bounded overrun. No source-count limit defines the product.

## Success question

After the MVP, evaluate one thing: **Does this finite morning edition make reaching for the e-reader more useful than reaching for the phone?** Hosted-product work is unjustified until repeated use answers yes.
