# Existing projects and differentiation

Research snapshot: 2026-09-04. “Maintained” means visible recent releases/activity at review time, not a warranty.

| Project | Already solves | Missing relative to this idea | Reuse/integrate | Maintenance / licence |
|---|---|---|---|---|
| [Calibre Fetch News](https://manual.calibre-ebook.com/news.html) | Mature recipes, web/feed collection, EPUB conversion, scheduling and device workflows | A focused finite-edition/attention-budget experience; lightweight Pi dependency footprint | Benchmark first; use CLI externally for comparison/optional conversion, or contribute a recipe if enough | Active (9.x docs in 2026); GPL-3.0. Commercial use allowed, redistribution/source obligations apply |
| [KindleEar](https://github.com/cdhigh/KindleEar) | RSS/Calibre recipes, EPUB/MOBI, schedules, email delivery, multi-user web app, integrations and optional AI | Device-neutral local edition composition and research-aware deterministic selection are not its center | Mine requirements and test output; do not copy code without preserving MIT notice | Substantial project, latest prominent release noted 2024; MIT |
| [RSSPub](https://github.com/harshit181/RSSPub) | Daily newspaper EPUB from RSS/read-later content with images and UI | Long-term maturity and research curation remain unclear | Compare generated reading experience | Recent repository activity observed; verify licence before any code reuse |
| FreshRSS | Robust self-hosted feed collection, scraping, tagging, APIs, multi-user UI | Publication-quality EPUB and delivery | Future optional input via API; do not bundle | Active releases; AGPL-3.0 ([project](https://github.com/FreshRSS/FreshRSS)) |
| Miniflux | Efficient feed fetch/state, filters, API, integrations; very small runtime | EPUB newspaper generation | Best future external aggregator integration; not needed for three feeds | Active; Apache-2.0 ([project](https://github.com/miniflux/v2)) |
| [wallabag](https://wallabag.org/) | Self-hosted read-later extraction/archive, API and EPUB export | Scheduled multi-source newspaper and ranking | Future saved-URL source; KOReader already integrates | Active 2.6.x; MIT for current project—verify release files/dependencies when embedding or distributing |
| Calibre-Web | Library UI, OPDS, Send-to-Kindle, community Kobo sync | Content ingestion/ranking/digest generation | Optional later library/delivery endpoint | Active community variants; GPL-3.0; Kobo sync replaces device API endpoint and is an enthusiast setup |
| [KOReader](https://github.com/koreader/koreader) | Excellent cross-device reader, EPUB, OPDS, Calibre and Wallabag integrations | Stock-device experience and digest creation | Treat OPDS as a later delivery target | Very active; AGPL-3.0 |

## Is it worth building?

**Not as a generic RSS-to-Kindle service.** Calibre and KindleEar already cover that, and newer small projects repeat it. Competing on “three feeds become an emailed EPUB” would create maintenance work without a meaningful product.

It is worth a constrained MVP as a personal tool and product experiment if the thesis is narrower:

> A local-first programmable morning-edition engine that produces one finite, device-neutral publication from general or research-aware profiles—not another inbox or feed reader.

## Meaningful differentiation

1. A finite morning ritual with an explicit attention budget and no inbox/engagement loop.
2. Deterministic, inspectable selection with separate internal signals, useful before AI and private by default. Ranking explanations belong in development diagnostics, not in the newspaper.
3. One issue that can later mix news with arXiv/PubMed/DOI-aware literature while preserving abstracts, authors, identifiers, and citations.
4. EPUB-first presentation and provenance tested across Kindle conversion, stock Kobo, KOReader, and generic readers.
5. A composable local pipeline that can fetch directly or consume an existing feed/read-later service instead of replacing one.

The differentiator is finite editorial composition; research-aware selection is the strongest specialized extension. Delivery plumbing, feed readers, Calibre recipes, and device libraries should be integrated where useful rather than rebuilt.
