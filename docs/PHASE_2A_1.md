# Phase 2A.1 — admission and marginal editorial composition

This document records the original synthetic-fixture policy. Current calibrated behavior is documented in [Phase 2A.2](PHASE_2A_2.md).

Recorded 2026-09-07. **Phase 2B has not started.** This refines the offline policy,
not the real publication pipeline. The product remains a programmable personal
morning edition: enough information for now, not an RSS inbox or generic news dump.

## Starting state and scope

Git still has only `de07399` (Phase 1). Later publication improvements and Phase 2A
were uncommitted working-tree changes. On resumption, partial Phase 2A.1 code,
tests and generated diagnostics were already present; documentation still
described Phase 2A. They were verified and completed, not discarded.

Comparison against `review/phase-2a-review.zip` confirms that only `models.py`,
`config.py`, `editorial.py`, and `editorial_demo.py` changed within source code.
The live pipeline, EPUB renderer, extraction, storage, source config and
dependency file are byte-identical to that bundle. Earlier unrelated work and
review bundles remain intact. No commit was created.

The same 20 fictional events / 22 source reports are reused. The clock remains
2026-09-06 06:00 UTC. Event IDs, synopses, report identities, dates, importance,
confidence, scope, locations and treatment costs are unchanged. Added annotations
describe utility applicability and broader consequences; two topic labels now
identify software security and transportation more precisely. No new live
sources or rewritten prose were introduced.

## What changed

The old policy combined eligibility with a scalar score and independently
optimized every budget. The revised flow is:

```text
explicitly grouped Story candidates
    -> substantive admission + inspectable signals
    -> marginal additions/depth upgrades against the current edition
    -> ordered EditionItem plans + separate development trace
```

`Item` remains the source document. `Story` gains consequence labels,
`utility_level`, utility applicability lists (topics, places, tools), and optional
`context_for` event IDs. `ReaderProfile` gains only optional declared `tools`;
no occupation classifier or Drin-specific logic is added. `EditionItem` and the
live `Edition` boundary remain unchanged. The selector uses ordinary functions
and a small topic dictionary, with no framework or new dependency.

### 1. Admission is separate from ranking

First reject future events, events older than the inclusive 24-hour window, or
confidence below 2. An otherwise valid candidate normally needs one of:

- **Importance:** importance at least 2, with an explicit broader consequence
  or exact/nearby geographic relevance.
- **Reader relevance:** topic relevance at least 6 plus some applicable utility,
  or applicable reader utility at least 2.
- **Context:** utility level at least 2 and an explicit relationship to another
  story. Context-only candidates cannot enter until a related story is selected.
  Missing targets and context cycles cannot bootstrap an edition.

Distant local events fail unless they have broader consequences, direct utility
at least 2, or useful context for a selected story. Freshness and favorite-source
status never buy admission. Geography alone does not make a café promotion useful.

Public-interest priority requires importance 3 plus either a broader consequence
or exact geographic relevance with utility at least 2. A `global` scope label is
not proof. Consequence labels are cross-border, geopolitical/economic, historic
scale, widespread safety, or major science/technology. They are assertions that
need evidence, not automatically detected facts. Priority affects initial entry;
depth upgrades compete normally. It cannot override admission, minimum marginal
value, available responsible treatments, or the absolute time ceiling.

### 2. Specificity and utility are distinct

The small hierarchy gives broad topics specificity 1 and explicit narrower topics
specificity 3. For example, robotics → engineering → technology; BCI, prosthetics
and embedded systems share the engineering composition family. Software security
belongs to technology; Formula 1 to sport; transportation has a mobility family.
Only the strongest interest match counts, including ancestors. Thus technology=3
gives topic relevance 3, while robotics=3 gives 9. More tags cannot stack scores.
Unknown topics conservatively have specificity 1; the dictionary is not a classifier.

Utility is separately authored: 0 none, 1 slight, 2 meaningful, 3 direct/actionable
or strongly intellectually useful. It applies only through explicit utility
topics, utility locations, or declared tools. Use the maximum applicable channel,
not a sum. Topic applicability is capped by interest importance and by 1 for broad
topics. Location utility is capped at 3 for exact and 2 for nearby matches. A
declared affected tool can supply direct utility even without a narrow interest.

For this fixture, reproducible robotics/BCI methods are utility 3 to their explicit
interests; clinical-trial and processor context are utility 2. Water restrictions
have direct location utility 3; rail has regional/transportation utility 2. The
security advisory has utility 3 for its affected tool or software-security interest,
not for everyone who likes technology. These are inspectable editorial judgments,
not an inferred professional profile. The battery result's major-technical-impact
label is also a test assumption requiring review, not established by its title.

### 3. Marginal assembly, not whole-budget score maximization

The standalone base remains small and inspectable:

```text
base = 4×importance + 2×topic_relevance + 3×reader_utility
     + 2×geography + freshness + favorite + confidence
```

Geography is 3 exact, 2 explicitly nearby, otherwise 0. Freshness is 2/1/0 within
6/12/24 hours. Favorite is at most 1 per story, regardless of report count.
Confidence remains 0–3, with the admission floor above. Standalone rank sorts
admitted before rejected, public priority, base, event time, then ID. It is not
the final reading order.

Every addition or upgrade competes by marginal value:

```text
gross = base × added depth units             # brief=6, standard=10, deep=12
after saturation = floor(gross / (1 + 2×other selected stories in this family))
novelty = 30 for a new family; else 10 for a new explicitly matched narrow topic
context = 30×utility_level when adding useful context for a selected story
time cost = floor(0.4×additional reading seconds)
marginal = after saturation + novelty + context − time cost
```

Novelty/context bonuses apply to additions, not upgrades. A second engineering
story gets less marginal credit than the first; a third less again. This is not
a quota: tests demonstrate three unusually strong related stories can enter.
The first annotated topic defines a composition family; secondary tags do not
create extra diversity credit. Exact event IDs deduplicate reports before this
stage, without a corroboration/vote bonus or refreshed event age.

New stories start at their least-cost supplied responsible treatment. Afterwards,
all deeper supplied options can compete with additions. An action must earn at
least 50 marginal units. Among feasible actions, substantive public priority
comes first, then marginal value, lower extra time, stable ID and depth. Upgrades
preserve reading position; stories are never evicted within a run. No category
percentages, story-count objective, forced summary, or fill objective exists.

The target permits up to 5% overrun, capped at 60 seconds, only when the action
earns at least 100 marginal units. At 12 minutes the absolute ceiling is 12:36.
These are heuristic policy units, not measured reader preferences. The greedy
scan favors an inspectable agenda and continuity over global numeric optimality.
Budget affects fit, not story scoring. Near-boundary fallback choices can still
change a suffix across budgets; subset continuity is not enforced.

## Controlled results

All results are plans, not shortened articles or personalized EPUBs.

| Primary reader's story | 8-minute target | 12-minute target | 20-minute target |
|---|---|---|---|
| Kosovo water restrictions | standard 2:30 | standard 2:30 | standard 2:30 |
| California earthquake with broader consequences | brief 2:00 | brief 2:00 | brief 2:00 |
| Tactile robotics controller | standard 2:30 | standard 2:30 | standard 2:30 |
| Formula 1 safety change | brief 1:00 | brief 1:00 | standard 2:00 |
| Replicated battery result | — | standard 2:30 | standard 2:30 |
| Balkan rail restoration | — | brief 1:30 | standard 2:30 |
| BCI preprint | — | — | standard 3:00 |
| Prosthetic-hand feedback trial | — | — | — |
| Developer-tool fix | — | — | — |
| **Total** | **8:00 / 4 stories** | **12:00 / 6 stories** | **17:00 / 7 stories** |

Water earns direct practical priority; the earthquake earns broader-consequence
priority, not a geography exemption based on drama. Robotics earns strong specific
and intellectual relevance. Sport and regional transport add useful dimensions
instead of a second nearby engineering topic. Engineering uses 2:30 of the
12-minute edition, versus 5:30 in Phase 2A. This is an outcome, not a percentage rule.

The generic security patch fails primary-reader admission despite freshness and
broad technology interest: utility is 0 and specificity 1. BCI/F1/rail pass via
specific utility or regional importance. BCI remains budget-excluded at 12 minutes;
preference over the patch does not guarantee inclusion. At 20 minutes, BCI and
prosthetics tie at entry margin 64 after one engineering story; stable ID chooses
BCI. This tie is not an editorial finding of superiority and is an explicit
sensitivity for manual review. After BCI enters, further engineering treatments
and weaker depth upgrades fall below the marginal floor, leaving three minutes unused.

### Synthetic readers

| Profile | 8-minute used | 12-minute used | 20-minute used | Selected dimensions |
|---|---:|---:|---:|---|
| Kosovo engineering/interests | 8:00 | 12:00 | 17:00 | local safety, global impact, engineering, sport, science, regional mobility |
| California software-security practitioner | 8:00 | 10:00 | 10:00 | earthquake, affected developer tool, science |
| Slovenia transport/science/F1 reader | 8:00 | 9:00 | 9:00 | global impact, regional rail, sport, science |

The California profile declares the affected tool and software_security=3, so
the patch earns admission and a standard treatment. The Slovenia profile favors
regional rail/F1 rather than engineering. All three profiles retain every shorter
edition story without reducing depth as budgets grow. The sparse pool leaves
the two synthetic 20-minute editions substantially underfilled; it does not
manufacture relevance to fill them. These counterexamples test generality, not
prove broad product validity or robustness across news cycles.

See [EDITORIAL_DEBUG.md](EDITORIAL_DEBUG.md) for the primary 12-minute audit and
[EDITORIAL_COMPARISON.md](EDITORIAL_COMPARISON.md) for all nine complete runs.
Every candidate has admission, signal values, rank, saturation/diversity/context,
time cost, marginal value and decision. Selected rows show the last successful
action at its actual selection point; rejected rows show counterfactual entry
against the completed edition. The trace distinguishes additions from upgrades.
Hypothetical positive margin cannot rescue an inadmissible candidate.

## Validation and limitations

- Complete suite: **124 passed, no skips**, including all 63 prior publication
  checks and 61 editorial checks. EPUBCheck 5.3.0 validates the three existing
  basic/structured/image-bearing EPUB fixtures. No new personalized EPUB is claimed.
- Policy tests cover admission independent of freshness/favorites; arbitrary-place
  geography; broader-impact evidence; narrow versus broad interests; separate
  tool utility; soft saturation; context dependencies/cycles; small-overrun quality
  and ceiling boundaries; underfill; and observed continuity across three profiles.
- Deterministic snapshots, shuffled input, timezone/window boundaries, explicit
  duplicate ownership, invalid annotations/profiles/costs, source-count independence,
  unchanged prose and byte-identical offline reports remain checked.
- `pip check`: no broken requirements. New runtime/development dependencies: **0**.
  Existing license decisions remain in ARCHITECTURE.md; no new licensing decision.
- Full offline report command: **0.78 seconds**, **57,792 KiB peak RSS** here,
  including imports and all nine comparison runs. Not a Raspberry Pi measurement.

The main remaining uncertainty is annotation quality. Real sources do not yet
supply trustworthy utility, broader consequences, family labels, event grouping,
or responsible presentation costs. The context mechanism is unit-tested with
synthetic related stories; no relationships were invented in the existing pool.
Treating missing utility conservatively can omit genuinely useful specialist
content. Primary-family labels can over-penalize distinct science/engineering
stories; the saturation strength, marginal floor, depth values and tie-breaks
require human review. They are not statistically learned or calibrated.

The implementation is a small-pool greedy scan, not a scalability claim or an
optimal allocation solver. No semantic clustering, source-independence assessment,
geocoding, viewpoint balancing, behavior tracking, or real reading-time calibration
is present. Large pools need profiling, not a low architectural source-count cap.

The architecture remains suitable: sources normalize to `Item`, reviewed
annotation/grouping supplies `Story`, and composition yields `EditionItem`.
Publication must eventually render real supplied treatments with measured costs;
it must not pass a full article through as a budgeted brief. Richer optional
signals can be tested at this boundary later without coupling delivery or UI.

## Reproduce and review

From the repository root after the README setup:

```bash
.venv/bin/python -m ereader_digest.editorial_demo
EPUBCHECK_JAR=/path/to/epubcheck.jar .venv/bin/pytest
.venv/bin/python scripts/build_review_bundle.py
unzip -t review/phase-2a.1-review.zip
```

The runner writes the primary debug report and an adjacent comparison report.
`--synthetic-profile` can be repeated to supply other local test profiles.
The normal review ZIP includes source, tests/fixtures, four safe demo configs,
docs, these reports, packaging script and SHA-256 manifest. It excludes
environments, caches, secrets/private config, databases, logs, generated EPUBs,
Git metadata and stale review bundles. ZIP CRC, membership and included bytes
are checked before atomic replacement; an adjacent contents listing is generated.

**Stop for manual review.** No Phase 2B integration, new live sources, APIs, AI,
UI, delivery, OPDS, prose rewriting or additional infrastructure was added.
