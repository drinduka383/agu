# Risk register

Research snapshot: 2026-09-04. This identifies issues; it is not legal advice.

## Technical

| Risk | Early policy |
|---|---|
| Web extraction changes, malformed feeds, bot defenses | Prefer feed content; per-source opt-in extraction; timeout/size/concurrency limits; fixture tests; skip failures |
| Paywalls/authentication | Never bypass; no credentialed scraping in MVP; use publisher/API access explicitly granted to the user |
| Duplicate or unstable metadata | Layer GUID, canonical URL, and content fingerprint; persist identity; deterministic tie-breaks |
| Timezones/missing dates | Store UTC; explicit publication timezone; separate fetched/published times; documented fallback |
| Unsafe/unbounded HTML and images | Sanitize allowlist, remove active/remote content, constrain downloads and dimensions, package self-contained resources |
| Invalid or reader-specific EPUB | EPUBCheck every build in tests; smoke-test Calibre plus real target devices and Kindle conversion |
| Gateway/provider changes | Keep local EPUB; thin adapters; current capability checks; never let delivery failure delete output |
| Email rejection/rate limits | Conservative size/frequency, approved sender, stable IDs, bounded retry; no guarantee because Amazon publishes no API/SLA |
| Pi resource/storage pressure | Short-lived process, concurrency 3, conditional HTTP, measure memory, retention later; LOQ only for measured heavy work |
| Source failure and observability | Per-source outcomes, final run summary, non-zero only when no usable issue or invalid output; secrets redacted |
| SSRF/path traversal in future hosted mode | Hosted mode requires URL/IP egress policy and tenant isolation; not needed for trusted local config but validate schemes/paths now |
| Kobo firmware/homebrew drift | Support exact tested model/firmware/launcher/KOReader tuples; NickelMenu currently excludes firmware 5.x; keep USB/stock delivery available |
| Kindle jailbreak fragmentation | Separate currently jailbreakable, already-jailbroken known-good, and unsupported firmware states; version the compatibility matrix; never promise universal support |
| OTA removes/breaks homebrew | Document verified OTA-block state and hotfix, keep migration guidance device-specific, and require revalidation before an upgrade |
| Unattended device sync drains battery or corrupts files | Prefer user-triggered KOReader OPDS sync; if later automated, run on wake/Wi-Fi with backoff, temporary download, size/hash check, atomic rename, and bounded retention |
| Homebrew supply-chain/device damage | Link to upstream signed/checksummed releases where available; do not mirror jailbreak packages; pin/test versions; warn that packages execute with high privilege |

## Content and legal

- Public availability and RSS publication do **not** automatically grant permission to redistribute complete text or images. WIPO's general guidance notes that using publicly available website text normally still requires permission or an applicable exception ([WIPO copyright FAQ](https://www.wipo.int/en/web/copyright/faq-copyright)).
- Private personal copying may be lower risk than operating a hosted service, but exceptions differ by country and source contract. Do not encode “personal use is always legal” as a product assumption.
- An open-source program that fetches user-chosen URLs is distinct from distributing copyrighted article bodies. Keep fixtures authored, public-domain, or permissively licensed; ship no publisher content.
- A hosted service that fetches, stores, and sends full articles to users performs additional reproduction/distribution/communication acts and materially raises copyright, database-right, press-publisher-right, privacy, and contract risk. Obtain jurisdiction-specific legal advice and publisher licences before launch.
- EU text-and-data-mining exceptions concern analysis under conditions including lawful access and possible rights reservation; they are not a blanket right to republish readable copies. See [Directive (EU) 2019/790](https://eur-lex.europa.eu/eli/dir/2019/790/oj?locale=en). Drin's university status does not automatically turn a personal newspaper or commercial service into covered scientific research.
- Respect source Terms of Service, API terms, feed-specific terms, copyright notices, rate limits, and robots preferences. RFC 9309 says robots rules are not access authorization ([RFC 9309](https://www.rfc-editor.org/rfc/rfc9309.html)); that means robots permission is neither copyright permission nor a right to bypass access control.
- Never bypass paywalls, DRM, CAPTCHAs, login controls, or technical protection measures. Do not ingest private newsletters into a shared/public digest without permission.
- Academic metadata/abstract availability is not the same as a paper's reuse licence. Record the work's licence when APIs provide it; link to the lawful copy. Full-text inclusion should be limited to clearly compatible licences or user-supplied documents.
- Minimize retention: generated private issues and temporary article bodies should remain under user control, with deletion/retention settings before any hosted mode. Reading interests and source lists are personal data; a hosted EU product would need a GDPR assessment, lawful basis, security controls, deletion/export, processor agreements, and a privacy notice.

## Licensing

- Prefer permissive runtime dependencies. Record exact SPDX licences and required notices in releases; audit transitive dependencies on every upgrade.
- EbookLib is AGPL-3.0 and Calibre is GPL-3.0. Both allow commercial use, but copyleft obligations can constrain distribution/integration. Keep Calibre an optional external executable and avoid EbookLib in the core unless the project's own licensing decision deliberately accepts AGPL.
- Trafilatura is Apache-2.0 only from version 1.8 onward; older releases were GPLv3+. Pin the permitted range and preserve Apache licence/NOTICE obligations.
- AGPL services such as FreshRSS/KOReader may be used as separate integrations. Copying/modifying/linking their code into a hosted product requires specific licence review; network use of a modified AGPL program can trigger source-offer duties.
- A distributed KOReader plugin is likely a derivative/in-process extension and should use an AGPL-compatible licence unless counsel establishes otherwise. NickelMenu is MIT; Kindle KPM/hotfix tooling is GPL-3.0. Do not bundle third-party homebrew or jailbreak payloads without a per-artifact licence, provenance, checksum, and redistribution review.
- Software licences do not grant rights to publisher content, trademarks, or third-party service APIs. Service Terms of Service may restrict automation or commercial use independently.

## Product

| Risk | Decision gate |
|---|---|
| Commodity feature | Do not proceed beyond MVP unless the finite morning-edition experience is materially calmer and more useful than Calibre/KindleEar; research-aware selection can strengthen it later |
| Article-count thinking defeats the product | Phase 2A.1 uses a time target with no minimum fill or story quota and a small quality-gated overrun; validate real presentation costs before connecting it to publication |
| Extraction support burden | Support full-content feeds well; allow explicit recipes/policies later rather than promise “any website” |
| Device fragmentation | Sell/describe the artifact first; maintain a tested delivery matrix, not universal push claims |
| Low daily reading value | Review the morning reading experience manually; do not add behavior tracking or engagement optimization |
| AI obscures value/privacy | Keep it optional and off; deterministic baseline remains supported |
| Premature SaaS cost/legal exposure | No accounts, billing, public ingestion, or cloud database until external demand and legal review |
| Enthusiast support overwhelms core | Support known-good configurations and upstream KOReader/OPDS first; custom device clients need demonstrated unattended-sync demand and a named maintainer |

## Legal-review triggers

Seek qualified advice before: serving anyone else's full text; charging for content aggregation; storing authenticated/paywalled/newsletter content; training models or sharing embeddings derived from source text; launching across jurisdictions; or negotiating publisher/API licences.

## Phase 2A.1 editorial limits

- Importance, confidence, geography, utility applicability, broader consequences,
  event grouping, and presentation costs are authored fixture labels. Selection does not validate those labels
  or prove automatic judgement on live news. Do not infer importance from a
  publisher's self-description or the presence of a fashionable keyword.
- Global scope alone no longer grants public priority: importance-3 needs an
  explicit broader consequence or direct geographic utility. These labels still
  need trustworthy provenance; a false wider-impact claim can dominate an edition.
  Public priority cannot override confidence, admission, marginal floor, or ceiling.
- The small topic hierarchy and utility annotations are conservative editorial
  judgments, not a complete taxonomy or an automatic relevance classifier.
  Unknown topics use broad specificity; missing utility can reject a useful story.
  Utility level and applicability must be reviewed, not backfilled to force choices.
- Family saturation is soft but deliberately strong. The primary topic selects
  a family; mislabeled/overly broad families can suppress distinct useful stories.
  Exact-ID deduplication still does not understand semantic overlap, source
  independence, viewpoint balance, or novelty beyond simple topic labels.
- Stable greedy expansion sacrifices global optimality. Near-budget fit can
  change the selection suffix across budgets; the three-profile fixture has no
  churn, but this is not a universal guarantee. Scores, floors, time penalty and
  tie-breaks remain heuristics; a numeric tie is not an editorial verdict.
- Sparse pools can substantially underfill, especially at 20 minutes. Do not
  lower admission standards merely to fill space. The bounded 5%/60-second overrun
  applies to estimated time only; actual reading duration is not guaranteed.
- Brief/standard/deep costs are planning estimates, not existing abridged texts.
  A renderer must never publish a full article while budgeting it as a brief.
  Reading speed, comprehension, image-viewing time, and transition costs remain
  uncalibrated; the old EPUB estimate is deliberately unchanged.
- Geographic matching uses explicit text labels and optional nearby-region
  aliases, not geocoding. Distant local stories normally fail admission unless
  broader consequences, direct utility, or useful selected-story context apply.
  Source preference is a capped bonus, not a subscription.
- Profile and diagnostic reports can reveal interests and location. This fixture
  profile is safe demo data; future real profiles/reports should remain local and
  be excluded from review bundles. There are no new services or runtime dependencies.
