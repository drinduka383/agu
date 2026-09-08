# Phase 2B Step 3 — candidate preparation and reviewed story mapping

Recorded 2026-09-08. This completes the approved Step 3 pass over the single frozen Step 2 snapshot. No live source request, reader-profile inspection, editorial selection, or EPUB generation was performed.

## Frozen inputs and reviewed files

- Snapshot: `var/phase-2b/snapshot-2026-09-08T071500Z/`
- Snapshot ID: `2e4e40f282d6e58d7f5cf9c63333f757cf5f9f9ee337f57c99371730e0f69691`
- Reviewed annotations: [`config/phase-2b-annotations.toml`](../config/phase-2b-annotations.toml)
- Reviewed event and representative map: [`config/phase-2b-events.toml`](../config/phase-2b-events.toml)
- Private prepared output: `var/phase-2b/prepared-2026-09-08T071500Z/`
- Prepared-set SHA-256: `db8b4d7f0fe4507deefb3343ab9f238df4705a614704ac25f7f74c1382d9b88b`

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
| Stories with no unresolved reviewed field | 35 |

There were no body rejections, so there are no rejection reasons in this pass. The preparation path still rejects empty/unusable bodies explicitly and records `unusable_body` rather than inventing publication text.

The two conservative manual event groups are:

1. Three BBC/Balkan Insight documents about Ratko Mladić's September 7 funeral in Belgrade. The final Balkan Insight summary is the explicit publication representative; the live blog and BBC teaser remain provenance.
2. Two KALLXO documents containing separate participant/family accounts of the same Prishtina Mall incident involving Besart Ahmeti and members of the Aliu family. The more complete frozen family account is the explicit publication representative.

A separate Bosnia–Serbia embassy-staff withdrawal Story has an explicit context relationship to the funeral Story. Other same-weekend or same-conflict documents remain separate where the supplied evidence did not establish one event.

## Publication text and cost

Every prepared document preserves the exact frozen `body_html`, body checksum, source identity, canonical URL, title, author, timestamp and precision, language, feed categories, and feed provenance. No linked page was fetched and no text was translated, summarized, rewritten, padded, or truncated.

Each Story has one `standard` presentation option. In this trial, `standard` means the complete approved frozen publication document selected explicitly for that Story. Its reading cost is:

```text
ceil(publication-document word count × 60 / 220) seconds
```

The selector-facing cost therefore corresponds to the exact representative text. ScienceDaily remains summary-only by policy, eLife remains abstract-only, and KALLXO remains Albanian. Source-specific access and reuse constraints are retained with each prepared document.

## Unresolved review markers

Thirteen Stories carry one or more explicit `needs_review` fields and are marked not selector-ready. Six are eLife abstracts whose date-only values overlap the exact snapshot boundary; no publication time was invented. Other markers cover genuinely ambiguous location, confidence, topic/importance/utility, broader-consequence, or legal-outcome judgments. These markers are preserved rather than replaced with profile-friendly guesses.

## Deterministic replay

Preparation re-verifies the frozen snapshot before loading candidates. The same snapshot, annotation TOML, event-map TOML, and code produced byte-identical:

- `documents.jsonl`
- `stories.jsonl`
- `rejections.jsonl`
- `manifest.json`

A replay was run with socket connection functions blocked and completed without network access. It reproduced prepared-set SHA-256 `db8b4d7f0fe4507deefb3343ab9f238df4705a614704ac25f7f74c1382d9b88b`.

Multi-document provenance remains separate from the chosen publication document. This leaves later work enough source plurality to compare common facts, disputed claims, framing, and omissions without introducing a numeric bias score or exposing internal analysis in the publication.

## Review gate

No primary or comparison profile has been loaded against these Stories. Phase 2A.1 scoring and admission policy are unchanged.

**Stop for review.** Phase 2B Step 4, editorial selection, has not begun.
