# Phase 2A — editorial-personalization prototype

Historical record of the original policy and its original validation, retained
for comparison. **Superseded by [Phase 2A.1](PHASE_2A_1.md).** The current debug
report, tests, runner, and review packaging implement the revised policy; old
scores, allocations, test counts, and ZIP commands below describe Phase 2A only.

Recorded 2026-09-06. The question is: **can the system choose the best finite
morning read for one reader and one attention budget?** This experiment makes
the policy and its tradeoffs reviewable; it does not establish automatic editorial
judgment on real news. Phase 2B has not started.

## Inspected starting state

Git HEAD was `de07399` (Phase 1). The working tree already contained uncommitted
Phase 1.5/1.6 semantic extraction, morning presentation, lead-image support,
documentation, fixtures, and older review bundles. Those changes were preserved.
The starting suite passed 60 tests with three EPUBCheck tests skipped until the
existing validation JAR was enabled.

`pipeline.py` already separates orchestration from the CLI. Its live selector
accepts normalized `Item` records, applies source priority and a count ceiling,
then prepares extraction, images, morning presentation, `Edition`, and EPUB.
Phase 2A does not change that pipeline, sanitizer, images, SQLite schema, renderer,
or live feed configuration. The new work is left in the existing working tree;
it does not commit or relabel the earlier uncommitted changes.

## Minimum model changes

- Keep `Item` as the normalized source document, including original cleaned text.
- Add `ReaderProfile`: target reading minutes, location, interests with importance
  1/2/3, and optional preferred-source IDs/nearby-region labels. Neither the
  profile nor selector imposes a source-count ceiling.
- Add `Story`: event ID/title, one or more source `Item` records, topics,
  locations, impact scope, public importance, confidence, and supplied costed
  presentation options. An exact event ID is explicitly annotated; no semantic
  clustering or keyword classifier is claimed. The earliest report time defines
  freshness, so copying a report cannot make an old event new.
- Add `PresentationOption`: brief/standard/deep plus estimated seconds. It says
  what reading cost an editorial treatment would have; it does not contain or
  generate an abridged article.
- Add `EditionItem`: selected story, section, depth, and seconds. Its position in
  the returned tuple is its order. Section currently uses the first annotated
  topic, without a fixed section template or source grouping requirement.

`editorial.select_edition(candidates, profile, now=...)` is a pure callable
function. Its result carries ordered edition choices and a separate assessment
list for diagnostics. `editorial_demo.py` handles the fixture/CLI/report. No
services, repository layers, dependency injection, plugins, or new dependencies
were introduced. The Ponytail guidance kept the change to plain records,
functions, standard-library TOML, and a small integer-budget optimizer.

The existing `Edition.items: tuple[Item, ...]` renderer boundary is intentionally
preserved during this experiment. Before real editorial publication, migrate
that boundary deliberately to selected `EditionItem` treatments with actual
renderable text and measured costs. Do not silently cast a full article into a
brief. Debug scores and profile data never enter publication prose.

## Inputs and annotation provenance

The supplied profile is the requested 12-minute Kosovo reader, with world=2,
technology=3, science=2, robotics=3, prosthetics=3, BCI=3, embedded systems=3,
and Formula 1=2. Optional `nearby_regions = ["Balkans"]` is explicit demo metadata,
not an external geolocation lookup. `lab-notes` and `hardware-notes` are fictional
preferred sources used to exercise preference behavior.

The fixture contains **22 fictional source reports covering 20 events**, including
two reports each of the earthquake and prosthetics trial. Publisher IDs, URLs,
synopses, dates, labels, and presentation costs are authored test inputs. They
are not real news, publisher articles, generated summaries, or outputs of a
classifier. Their short scenario synopses are not the prose behind the estimated
presentation durations. No network, extra feeds, or external service is used.

Fixture label definitions:

| Input | Meaning |
|---|---|
| Public importance 0 | Routine/promotional/incidental; no substantial new consequence |
| Public importance 1 | Useful niche or lower-consequence development |
| Public importance 2 | Substantial development with meaningful consequences |
| Public importance 3 | Exceptional or urgent event with major public consequences |
| Confidence 0 | Unattributed/unsupported claim |
| Confidence 1 | Weak or insufficiently supported reporting |
| Confidence 2 | Attributable evidence or methods; important uncertainties remain |
| Confidence 3 | Strong support/corroboration in the fictional scenario |
| Scope | Local, regional, or global consequences; distinct from the event's location |
| Presentation seconds | Authored cost of a proposed responsible treatment, not measured generated text |

Confidence is one bounded assessment of the story's evidence. It is not a learned
source reputation or an inference that two syndications corroborate each other.
Conflicting annotations for the same event fail rather than being silently merged.

## Deterministic policy v1

Six signals remain separate in the report:

```text
score = 8 × public_importance
      + 4 × strongest_matched_interest
      + geographic_relevance
      + freshness
      + preferred_source_bonus
      + confidence
```

Geography is +6 for an exact reader-location label, +3 for an explicitly supplied
nearby-region label, −4 for a routine distant-local event, and otherwise zero.
A major California earthquake and an internationally relevant Silicon Valley
technology story are not penalized for being outside Kosovo. A routine California
fire-department drill is. Matching is case-insensitive; there is no implicit
country/region ontology.

Freshness contributes 3/2/1 within 6/12/24 hours, with a hard inclusive 24-hour
window and rejection of future timestamps. Confidence below 2 or score below 24
fails eligibility. Preferred sources add at most 2 points per story; multiple
favorite reports cannot stack. Personal interest uses the strongest matched
1/2/3 value, so many overlapping tags do not inflate a story's score. Duplicate
event reports are merged once, retain provenance, and contribute no vote bonus.

Eligible importance-3 stories with global impact **or a direct reader-location
match** receive public-interest priority regardless of personal interests.
The optimizer first maximizes coverage of those stories, then total editorial
value, within the hard time budget. If there is too much essential news or no
supplied option fits, the debug report exposes the omission and the budget still
holds. This is a transparent prototype rule, not a guarantee of viewpoint balance.

For each story the optimizer chooses no treatment or one supplied treatment.
Its value is `score × depth_value`, where brief=5, standard=10, and deep=13.
These are internal heuristic units, not percentages or user preference scales.
The diminishing increment for deep reads avoids treating length itself as value.
The optimizer compares complete allocations; it does not append ranked articles
until a word limit is reached. Equal outcomes use less time, then stable IDs and
depths. It never pads an edition or reserves a fixed number of sections/articles.

The dynamic program has a cost proportional to stories × budget seconds ×
available depths, with at most budget+1 reachable cost states. It has no source
limit, but very large candidate sets need profiling before declaring Pi capacity.

## Observed 12-minute choices

The first trial of the policy protected global events only. It rejected Kosovo's
water restrictions in favor of engineering stories, exposing the weakness of a
location bonus alone. The water-restriction scenario is now explicitly annotated
as urgent importance 3, and the public-interest rule covers direct-local as well
as global events. There is no Kosovo- or water-specific branch in the selector.

The final allocation uses **720/720 seconds**, with five distinct stories:

| Order | Story | Depth | Time |
|---:|---|---|---:|
| 1 | Kosovo drinking-water restrictions | standard | 2:30 |
| 2 | Major California earthquake with wider consequences | brief | 2:00 |
| 3 | Open tactile gripper controller | standard | 2:30 |
| 4 | Prosthetic-hand tactile-feedback trial | standard | 3:00 |
| 5 | Developer-tool credential-exposure fix | standard | 2:00 |

The selected public-health and earthquake topics have **zero personal-interest
match**. The routine California drill, low-value favorite-source merchandise,
nearby café promotion, rumor, stale report, future-dated item, and incidental
galaxy image fail editorial gates. The embedded processor, Formula 1 change,
BCI preprint, Balkan rail link, battery result, tariff agreement, and long robot
control guide are eligible but lose on budget allocation. They are not silently
discarded by a geographic filter or a source quota.

See [EDITORIAL_DEBUG.md](EDITORIAL_DEBUG.md) for every candidate, annotation,
individual signal, final rank, chosen depth, rejection reason, and cumulative
budget. The 12-minute scenario fits exactly because these authored costs permit
it; exact filling is not an objective or a guarantee.

## What the experiment supports, and what it does not

The architecture can express multiple documents per event, changing edition
shapes, independent public and personal relevance, and a real time ceiling.
Future RSS/API/read-later inputs can still normalize to `Item`; a later reviewed
annotation stage can supply `Story`. Richer optional scoring can replace signal
production without changing the budget or transport boundary. No AI is needed
to run the present experiment.

The current choices look defensible as a first policy, but optimizing this formula
is not proof of the best morning read. Manual review should resolve:

1. Is a two-minute earthquake brief enough on this major-news day, or should its
   minimum responsible depth be higher? Only a supplied adequate treatment
   should be selectable; the selector must not invent a summary to fit.
2. Is the public-interest rule too strong when many major events compete? It
   maximizes their count before personal value and may heavily compress the day.
3. Are the engineering omissions sensible? At **20 minutes**, the same optimizer
   drops the prosthetics trial and instead fits other standard treatments. A
   larger budget improves the policy objective, not necessarily a superset of
   the previous edition. No stability rule has been added to hide that tradeoff.
4. Is the score floor too severe for quiet mornings or specialist-only interests?
   It intentionally leaves incidental items out, but needs broader human testing.
5. Where should reliable importance, confidence, locality, and event IDs come
   from on real sources? This fixture supplies them; Phase 2A does not solve that.

There is no broader semantic redundancy/diversity model, no source independence
analysis, and no demonstrated reading-time calibration. A list of many adjacent
technical stories may still score well. These are visible limits for Phase 2B
discussion, not reasons to add embeddings, tracking, or a recommendation engine now.

## Validation

- Full suite: **97 passed, no skips**, in 14.15 seconds on this machine. This
  includes 34 new editorial checks and all 63 existing checks, including the
  three EPUBCheck 5.3.0 cases for basic, structured, and image-bearing EPUBs.
- `pip check`: no broken requirements. New runtime/development dependencies: **0**.
  Existing dependency licences remain documented in ARCHITECTURE.md.
- Identical report under repeated runs, shuffled candidates, and equivalent
  timezone offsets. Empty/low-value sets remain empty; oversized treatments are
  not truncated. Conflicting events/documents, malformed profile values, invalid
  costs, and naive timestamps fail clearly.
- Both public-interest stories survive an empty interest list. Changing to an
  F1/world profile changes the personal selections while retaining public duty.
  Favorite-source lists and interest maps with 1,000 entries are accepted.
- At 8/12/20 minutes the main fixture uses 480/720/1,200 seconds without exceeding
  budget. A controlled quiet subset selects two deep treatments and uses only
  510 of 720 seconds. No fixed template or minimum count is imposed.
- A small competing fixture matches exhaustive enumeration and beats greedy
  rank-first selection. Equal-value ties use stable IDs.
- The runner forbids network access in its regression test, retains source prose,
  and recreates the checked-in debug report byte for byte. The existing live
  pipeline tests still pass; no new personalized EPUB is claimed.
- Whole offline command: **0.77 seconds**, **57,000 KiB peak RSS** on this machine,
  including Python/package imports. This is not a Raspberry Pi measurement.

## Reproduce and review

From the project root after the README setup:

```bash
.venv/bin/python -m ereader_digest.editorial_demo
EPUBCHECK_JAR=/path/to/epubcheck.jar .venv/bin/pytest
python3 scripts/build_review_bundle.py
unzip -t review/phase-2a-review.zip
```

The explicit review allowlist includes current source, tests/fixtures, two safe
demo configs, documentation, this report, the editorial debug report, packaging
script, and SHA-256 manifest. It excludes environments, caches, private config,
databases, Git metadata, generated EPUBs, and earlier review bundles. The useful
Phase 2A artifact is the inspectable reading plan, not a misleading shortened EPUB.

Output: `review/phase-2a-review.zip`, with adjacent
`review/phase-2a-review-contents.txt`. The packaging command verifies ZIP CRC,
membership, and all included bytes before atomic replacement.

**Stop for manual editorial review.** No delivery, OPDS, device clients, UI,
accounts, hosting, AI, schedulers, learning, behavior tracking, or prose rewriting
was added. The next phase remains a separate decision.
