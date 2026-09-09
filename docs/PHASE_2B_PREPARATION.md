# Phase 2B Step 3 — candidate preparation and reviewed story mapping

Recorded 2026-09-08. This completes the approved Step 3 pass over the single frozen Step 2 snapshot. No live source request, reader-profile inspection, editorial selection, or EPUB generation was performed.

## Frozen inputs and reviewed files

- Snapshot: `var/phase-2b/snapshot-2026-09-08T071500Z/`
- Snapshot ID: `2e4e40f282d6e58d7f5cf9c63333f757cf5f9f9ee337f57c99371730e0f69691`
- Reviewed annotations: [`config/phase-2b-annotations.toml`](../config/phase-2b-annotations.toml)
- Reviewed event and representative map: [`config/phase-2b-events.toml`](../config/phase-2b-events.toml)
- Private prepared output: `var/phase-2b/prepared-2026-09-08T071500Z/`
- Prepared-set SHA-256: `97f5c2e6d4efe4e024affc6c2b6da13e6b2c1c4f450797ef40650d42654cbd2f`

Annotation truth and event mappings were frozen without examining a primary-profile result. The annotation file records topic, primary family, affected location, scope, importance, broader consequences, confidence, utility, explicit context relationships, unresolved fields, and short evidence notes independently of reader preference.

## Preparation result

| Measure | Result |
|---|---:|
| Frozen source documents | 51 |
| Prepared source documents | 51 |
| Rejected documents | 0 |
| Resulting Stories | 48 |
| Multi-document Story groups | 2 |
| Multi-source Story groups | 1 |
| Stories with `needs_review` | 13 |
| Documents eligible as credible `standard` treatments | 25 |
| Automatically selector-ready Stories | 17 |
| Too-short / typical / unusually-long documents | 26 / 21 / 4 |

There were no body rejections, so there are no rejection reasons in this pass. The preparation path still rejects empty/unusable bodies explicitly and records `unusable_body` rather than inventing publication text.

The event map now declares `grouping_policy = "explicit_reviewed_only"`. Its two multi-document groups carry `mapping_kind = "reviewed_same_event"` plus a frozen evidence reason:

1. Three BBC/Balkan Insight documents about Ratko Mladić's September 7 funeral in Belgrade. The final Balkan Insight summary is the explicit publication representative; the live blog and BBC teaser remain provenance.
2. Two KALLXO documents containing separate participant/family accounts of the same Prishtina Mall incident involving Besart Ahmeti and members of the Aliu family. The more complete frozen family account is the explicit publication representative.

A separate Bosnia-Serbia embassy-staff withdrawal Story has an explicit context relationship to the funeral Story. Other same-weekend or same-conflict documents remain separate. Future same-event grouping must remain explicit and reviewed; title similarity does not merge Stories.

## Publication text and cost

Every prepared document preserves source identity, canonical URL, title, author, timestamp and precision, language, feed categories, and feed provenance. Six explicitly approved KALLXO documents remove only their trailing syndication footer from publication text; the frozen snapshot body and checksum remain unchanged. No linked page was fetched and no text was translated, summarized, rewritten, padded, or truncated.

Each Story retains one costed `standard` option so the measured cost always corresponds to its exact representative text:

```text
ceil(publication-document word count × 60 / 220) seconds
```

Treatment credibility is recorded separately. A document under 100 words is `too_short`; a document over 1,000 words is `unusually_long`. A teaser-only document or any document under 100 words is not eligible as a credible Standard treatment. It remains available as candidate/provenance text with its truthful cost, but a Story using it as representative receives explicit automatic-selection blocks. Long documents retain their complete text and truthful cost and are reported, not truncated or automatically excluded.

ScienceDaily remains summary-only by policy, eLife remains abstract-only, and KALLXO remains Albanian. Source-specific access and reuse constraints are retained with each prepared document.

## Unresolved review markers

Thirteen Stories retain one or more explicit `needs_review` fields. Six are eLife abstracts whose date-only intervals cross an exact snapshot boundary; no publication time was invented, and they are automatically ineligible. A date-only candidate can receive `date_interval_inside` only when its complete one-day interval lies inside the frozen window. The normalized interval start is not an asserted publication time. The seven non-eLife markers were re-reviewed against the frozen title, feed text, URL, categories, and provenance; none had enough evidence to resolve location, confidence, topic/importance/utility, broader-consequence, or legal-outcome uncertainty without guessing.

## Deterministic replay

Preparation re-verifies the frozen snapshot before loading candidates. The same snapshot, annotation TOML, event-map TOML, and code produced byte-identical:

- `documents.jsonl`
- `stories.jsonl`
- `rejections.jsonl`
- `manifest.json`

The corrected replay produced deterministic output and prepared-set SHA-256 `97f5c2e6d4efe4e024affc6c2b6da13e6b2c1c4f450797ef40650d42654cbd2f`. The exact six-document correction and before/after costs are recorded in `PHASE_2B_PUBLICATION.md`.

Multi-document provenance remains separate from the chosen publication document. This leaves later work enough source plurality to compare common facts, disputed claims, framing, and omissions without introducing a numeric bias score or exposing internal analysis in the publication.

## Review gate

No primary or comparison profile has been loaded against these Stories. Phase 2A.1 scoring and admission policy are unchanged.

**Stop for review.** Phase 2B Step 4, editorial selection, has not begun.
