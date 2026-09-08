# Phase 2B Step 1 — source-roster audit and freeze

Recorded 2026-09-08. This completes Phase 2B Step 1 only. The roster is frozen in [`config/phase-2b-sources.toml`](../config/phase-2b-sources.toml).

At this Step 1 gate, no morning snapshot had been captured, no real stories had been annotated, no primary-profile winners had been inspected, and the selector had not been run. Step 2 was subsequently approved and completed in the [frozen snapshot report](PHASE_2B_SNAPSHOT.md).

## Method

The audit made bounded requests to publisher-provided RSS/Atom feeds and mechanically chosen sample links. It recorded only aggregate feed properties and extraction viability; it did not retain article bodies or form a candidate pool.

Checks covered HTTP/feed availability, parseability, entry counts, timestamps, recent-update cadence, language, feed body depth, bounded linked-page extraction, overlap, coverage role, and readily visible access/reuse terms. Observations are a point-in-time source audit, not a guarantee that feeds or terms will remain unchanged.

## Frozen roster

The order below is documentary, not editorial rank, source priority, or a publication quota.

| Role | Source and feed | Audit evidence | Why selected |
|---|---|---|---|
| General/world | [BBC News — World](https://feeds.bbci.co.uk/news/world/rss.xml) | RSS 2.0; HTTP 200; 25/25 entries timestamped; newest item 17 minutes old at audit; English; headline/teaser feed; two bounded linked pages extracted cleanly at about 1,000–1,700 words. | Supplies timely broad hard-news coverage missing from the specialist sources. The feed is reliable and fresh; linked-page use remains gated by the access review below. |
| General/world | [Global Voices](https://globalvoices.org/feed/) | RSS 2.0; HTTP 200; 15/15 entries timestamped; newest item about 3 hours old; English; full feed bodies of roughly 760–1,500 words in the sample; ETag present. | Adds complementary civic and under-represented regional reporting. Full feed content and an explicit CC BY attribution policy make it unusually usable for a private edition. |
| Kosovo/public service | [KALLXO.com](https://kallxo.com/feed/) | RSS 2.0; HTTP 200; 11/11 entries timestamped; newest item about 2 minutes old; Albanian; substantial/full feed bodies of roughly 200–900 words in the sample; ETag present. | Provides high-frequency Kosovo reporting and public-service/investigative coverage. It is the strongest observed local feed despite the multilingual handling requirement. |
| Balkan regional | [Balkan Insight](https://balkaninsight.com/feed/) | RSS 2.0; HTTP 200; 90/90 entries timestamped; newest item about 6 hours old; English; short teaser bodies; two bounded linked pages extracted cleanly at about 870–1,090 words; ETag and Last-Modified present. | Adds English-language regional context beyond Kosovo. Possible BIRN/KALLXO overlap is explicit and must be handled by event grouping rather than source exclusion after the freeze. |
| Engineering/robotics | [MIT News — Robotics](https://news.mit.edu/topic/mitrobotics-rss.xml) | Official RSS 2.0 topic feed; HTTP 200; 50/50 entries timestamped; latest item 3 days old; English; full feed bodies of roughly 540–1,735 words in the sample; ETag present. | Supplies specific robotics and engineering reporting with publication-ready source prose. Cadence is intermittent but the topical precision complements the daily general sources. |
| Biomedical/life-sciences research | [eLife — Recent research](https://elifesciences.org/rss/recent.xml) | RSS 2.0; HTTP 200; 100/100 entries dated; current-day newest entry; English; abstracts around 170–275 words in the sample; ETag present. | Provides fresh primary research and biomedical/life-sciences breadth under an explicit CC BY policy. Feed abstracts are the initial usable text; full papers are not suitable default morning treatments. |
| General science/technology | [ScienceDaily — Top Science](https://www.sciencedaily.com/rss/top/science.xml) | RSS 2.0; HTTP 200; 60/60 entries timestamped; newest item within 24 hours; English; summaries around 40–80 words; two linked pages technically extracted at about 870–1,025 words. | Provides broad, frequent science and technology coverage that the existing NASA example cannot supply alone. Use is limited to the provided RSS summary until the rights question below is resolved. |
| Formula 1 | [Motorsport Week — Formula 1](https://www.motorsportweek.com/series/single-seater/formula-1/feed/) | RSS 2.0; HTTP 200; 10/10 entries timestamped; newest item about 3.5 hours old; English; substantial/full feed bodies around 350–700 words; ETag present. | Supplies current F1-specific reporting with usable feed bodies, avoiding the access failures and explicit reproduction restriction found in competing candidates. |

All selected sources use RSS or Atom. No structured/public endpoint is needed for this roster.

## Serious rejected candidates

| Candidate | Audit result | Reason rejected |
|---|---|---|
| The Guardian — World | Very fresh RSS; all 45 entries timestamped; summaries around 65–180 words; linked extraction worked. | Current terms permit personal RSS use but explicitly restrict automated collection/scraping of site content. The teaser feed does not justify that linked-page uncertainty when BBC plus Global Voices covers the role. |
| UN News | Healthy RSS; 30/30 entries timestamped; fresh; linked pages extracted cleanly; personal non-commercial downloading is permitted by published terms. | Reliable but institutionally narrow and substantially overlaps the selected world/public-interest coverage; it is not a replacement for a broad newsroom. |
| The Conversation — Global/Science | Atom feeds with full bodies and CC BY-ND republication terms; timestamps are sound. The checked science feed had no entry newer than 3 days and the global feed retained a long, uneven tail. | Excellent accessibility but insufficiently dependable inside a fixed 24-hour morning window for this small roster. Reconsider later as a supplementary analysis source. |
| Prishtina Insight | Healthy English RSS with full bodies; 5 entries spanning 5 days; linked extraction worked. | Low daily volume and high organizational/story overlap with KALLXO and Balkan Insight. |
| Telegrafi | Healthy Albanian RSS; 30 timestamped entries in roughly 2 hours; long feed summaries. | High volume but a broader fast-news mix, with less specific public-service value and substantial overlap with KALLXO. |
| Kosovo 2.0 English | The advertised `/en/feed/` path returned HTML rather than a parseable feed and produced zero entries. | Not currently usable as RSS/Atom. |
| MIT News — School of Engineering | Healthy full-content RSS; 50 timestamped entries; latest item 3 days old. | Considerable overlap with the selected MIT robotics feed plus broader school/campus material; source diversity is more useful than a second MIT feed. |
| NIBIB News | Official RSS endpoint responded and exposed 759 items, but none had a parseable publication timestamp. | Cannot support the fixed 24-hour window without guessing dates. |
| eLife Digests | Official RSS responded correctly. | Latest item was from 2025; use current eLife abstracts instead. |
| NASA Science | Healthy, fresh, mostly full-content RSS. | Too narrow for the sole general science/technology role, and the approved plan already records that the existing NASA example does not provide sufficient trial coverage. |
| Science News | Healthy RSS with 20 timestamped entries, but newest item was 3 days old and the feed was teaser-only; linked extraction worked. | Uneven 24-hour coverage, and current terms expressly restrict robots/offline readers. |
| ScienceDaily biomedical-engineering feed | The previously published topic URL returned 404. | Endpoint unavailable; the broader current Top Science feed was selected instead. |
| NIH News Releases | Feed request returned HTTP 403. | Not reliably accessible to the current private client. |
| Imperial College London News RSS | Audited RSS URL returned 404. | Endpoint unavailable. |
| RaceFans | Healthy, fresh RSS with 20 timestamped entries; teaser-only; bounded page extraction worked. | Site policy explicitly says it does not permit free reproduction of its content; poor fit for publication text. |
| Autosport F1 | Healthy, fresh RSS with 50 timestamped summaries. | Both sampled linked pages returned HTTP 403, so the teaser feed cannot provide credible publication text. |
| F1Technical.net | Healthy, fresh RSS with 15 timestamped entries. | Teaser-only and narrower technical coverage than the selected general F1 source. |
| FIA News | Healthy RSS with 10 timestamped entries and substantial summaries. | Broad motorsport/organizational coverage rather than a dependable F1 news feed. |

## Access and licensing review

This is a private personal prototype, not a redistribution decision. Public feed availability is not permission to redistribute publisher text or images.

- **Global Voices:** its [attribution policy](https://globalvoices.org/about/global-voices-attribution-policy/) states that original Global Voices content is CC BY. Attribute author and source, link the original and license, and treat third-party media separately.
- **MIT News:** its [terms of use](https://news.mit.edu/terms-of-use) offer RSS syndication and specify headline/byline/source/link and “Reprinted with permission of MIT News” attribution. Image rights are separate and often CC BY-NC-ND or require permission.
- **eLife:** its [terms](https://elifesciences.org/terms) state that journal content is generally CC BY unless an item says otherwise. Preserve article-level licence and attribution data.
- **ScienceDaily:** its [terms](https://www.sciencedaily.com/terms.htm) describe RSS as headlines and brief summaries, require use as supplied and attribution, and prohibit full-story republication without permission. The frozen policy therefore uses RSS summary text only; linked-page extraction is not approved.
- **BBC News, KALLXO, Balkan Insight and Motorsport Week:** no sufficiently clear feed-specific permission for republishing full readable text was established in this audit. Feed consumption for the private prototype is plausible, but linked extraction or full-text inclusion must be reviewed before Step 2 uses it.
- **Images:** do not infer image reuse rights from article/feed rights. Continue the existing conservative publisher-host and credit handling, and omit an image where permission is unclear.

## Unresolved uncertainties

1. Whether BBC and Balkan Insight linked-page text may be used in a private generated EPUB under their current terms. Without that approval, their teaser feeds may be too short for publication.
2. Whether KALLXO and Motorsport Week feed bodies may be retained in the private snapshot and republished into a personal EPUB; no clear feed-specific reuse statement was located.
3. Albanian-language handling for KALLXO. Its feed declares English metadata while sampled article prose is Albanian; Phase 2B has no translation layer and must preserve source language honestly.
4. Duplicate-event overlap among KALLXO, Balkan Insight and other BIRN properties. Manual event-ID review remains required.
5. ScienceDaily summaries may be too short to serve as credible Standard treatments. Do not silently switch to extracted full text; record this as a source failure if the summaries are inadequate.
6. eLife provides date-only publication values and abstracts, while full papers are far too long for default morning use. Candidate preparation must preserve that timestamp precision and assess whether the abstract is a credible publication document.
7. MIT News republication attribution requirements need to fit the established discreet-provenance presentation without being omitted.
8. Feed availability and terms can change. If a selected feed fails before snapshot capture, return to the roster review rather than silently substituting another source.

## Freeze decision and next gate

The canonical IDs and feed URLs are the eight entries in `config/phase-2b-sources.toml`.

- No source priority or favorite-source meaning is assigned by the file.
- No source count becomes an architectural or publication quota.
- No structured endpoint is included.
- The roster must not be changed based on attractive primary-profile outcomes.
- Any pre-snapshot replacement requires an explicit audit amendment and review.

This was the Step 1 review gate. Phase 2B Step 2 was subsequently approved and completed; see the [frozen snapshot report](PHASE_2B_SNAPSHOT.md).
