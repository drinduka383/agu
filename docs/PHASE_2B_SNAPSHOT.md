# Phase 2B Step 2 — frozen real morning snapshot

Recorded 2026-09-08 after review of the frozen eight-source roster. This completes Phase 2B Step 2 only.

## Capture boundary

- Fixed cutoff: `2026-09-08T07:15:00Z`
- Inclusive window start: `2026-09-07T07:15:00Z`
- Window length: 24 hours
- Private snapshot path: `var/phase-2b/snapshot-2026-09-08T071500Z/`
- Snapshot ID: `2e4e40f282d6e58d7f5cf9c63333f757cf5f9f9ee337f57c99371730e0f69691`
- Frozen normalized-candidate SHA-256: `1e5cc5f03ec11cb9221f0d1f024e5079b917f7fec6191a5bfb0f5829595a0377`
- Manifest SHA-256 at final review: `c7378440ff51e727cc54223ae69fae632fe6975e8d856886a9959a6a8513ae86`

The capture used exactly [`config/phase-2b-sources.toml`](../config/phase-2b-sources.toml). All eight feed requests succeeded with HTTP 200 and no parser warning. No replacement source was introduced.

## Bounded snapshot implementation

`ereader_digest.phase2b_snapshot` fetches only the roster feed URLs. It does not request article links. Feed responses are limited to 5 MB each, fetched with concurrency three, and stored with the exact roster bytes under ignored `var/`.

The private snapshot contains:

- the exact frozen roster copy;
- eight raw feed response bodies;
- deterministic normalized candidate JSON Lines;
- deterministic exclusion JSON Lines;
- a manifest containing boundaries, provenance, counts, response metadata, software versions, and SHA-256 checksums.

Normalization preserves stable identity, source, canonical URL, title, author where available, publication timestamp and precision, feed categories, selected feed body, body hash, and raw-feed provenance. Exact timestamps use the inclusive bounds directly. Date-only values are represented as one-day intervals, not asserted publication times. Only an interval wholly inside the window receives `date_interval_inside`; an interval crossing either boundary remains `date_overlap_uncertain` and ineligible for automatic selection. Entries wholly outside the window or without a usable title, URL, timestamp, or feed body are rejected. Exact URL and same-publisher fingerprint duplicates are removed. This step does not prepare linked-page text, group same-event reports, annotate stories, or invoke the editorial selector.

## Capture result

The fixed window naturally produced 51 candidates. This is above the plan's rough 20–40 aim; the roster and window were not changed and no volume target was forced.

| Frozen source | Candidates |
|---|---:|
| BBC News — World | 17 |
| Global Voices | 2 |
| KALLXO.com | 10 |
| Balkan Insight | 8 |
| MIT News — Robotics | 0 |
| eLife — Recent research | 6 |
| ScienceDaily — Top Science | 0 |
| Motorsport Week — Formula 1 | 8 |
| **Total** | **51** |

The feeds contained 313 entries in total. Of the 262 excluded entries, 261 were wholly before the window and one KALLXO entry was after the fixed cutoff. The six eLife candidates have date-only timestamps: four dated September 7 and two dated September 8 cross an exact window boundary and remain explicitly unresolved and ineligible for automatic selection. MIT Robotics and ScienceDaily had no entries inside this particular window. No entry was excluded for malformed identity, missing metadata, unusable body, or exact duplication.

## Replay verification

Replay reparsed only the frozen roster and eight stored feed files. It verified artifact and raw-feed checksums, normalized UTC window metadata, snapshot identity, per-source derived metadata, aggregate counts, and byte-identical candidate and exclusion output.

Capture software recorded in the manifest:

- Python 3.14.7
- feedparser 6.0.14

Synthetic local tests cover exact and date-only boundary handling, feed-content policy, missing-field exclusions, exact deduplication, source failure recording, redirect safety, path-safe source IDs, artifact and source-metadata tampering, checksum rejection, normalized cutoff identity, and byte-identical replay. The full automated test suite passed after capture.

The network capture ran once. Before commit, date-only handling and replay integrity were hardened; normalized artifacts and the manifest were regenerated locally from the same frozen feed bytes without another live request.

## Privacy and review gate

The raw feeds, normalized rows, exclusions, roster copy, replay output, and manifest remain under Git-ignored `var/`. Only aggregate evidence and hashes are committed.

At the Step 2 gate, no real stories had been annotated, no primary-profile winners had been inspected, the editorial selector had not been run, and no EPUB had been produced from this pool.

Step 3 was subsequently approved and completed in the [candidate preparation and reviewed story mapping report](PHASE_2B_PREPARATION.md).
