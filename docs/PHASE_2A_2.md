# Phase 2A.2 - bounded real-data editorial calibration

Recorded 2026-09-09 after review of the first frozen Phase 2B Step 4 run. This is one bounded policy calibration against the exact same fixture, not a new data collection or iterative fit.

## Frozen boundary

Unchanged inputs:

- source roster and 24-hour snapshot;
- snapshot ID `2e4e40f282d6e58d7f5cf9c63333f757cf5f9f9ee337f57c99371730e0f69691`;
- prepared-set SHA-256 `8232cd31137001dffc2fdc3d2dd3c264b36339266265a8028ff19b117544ceae`;
- all 48 reviewed Stories and the exact 18-Story selector-ready gate;
- annotations, event mappings, representatives, publication text, profiles, budgets, and reading costs.

No publisher body is committed. No source, window, annotation, profile, or publication text changed.

## Policy changes

Admission, signals, and marginal composition remain separate.

1. A level-3 match to a registered specificity-3 topic can establish `reader-relevant` admission when the Story has at least slight authored substantive utility, without requiring that utility to match a separate applicability label. Broad specificity-1 interests, level-2 narrow interests, and utility-0 trivial items do not gain this path. Confidence, age, duplicate handling, and other exclusions still apply.
2. `Story.utility_kinds` preserves the reviewed practical/professional/intellectual distinction. For practical utility at level 2 or 3, an exact or nearby match in the Story's affected locations can establish location utility when the detailed utility locations name subregions. Utility level 0 or 1 does not receive this fallback.
3. Same-family saturation is softened from division by `1 + 2n` to division by `1 + n`, where `n` is already-selected same-family coverage. Diminishing value remains and there is no quota.
4. Marginal time cost remains explicit but scales with the edition target: `floor(0.4 * extra_seconds * (8 minutes / max(8 minutes, target))^2)`. Larger editions can carry worthwhile full-length material without treating its length as equally scarce as in an 8-minute edition.
5. The normal marginal floor remains 50. It relaxes to 40 only while a 12-minute-or-longer edition has at least four target minutes unused, and to 30 only while a 20-minute-or-longer edition has at least eight target minutes unused. Once that substantial spare capacity is gone, the floor returns to 50. The bounded overrun rule still uses the strict 8-minute reference value and requires 100.

Favorite-source, public-importance, geography, broader-consequence, and absolute budget-ceiling rules are unchanged.

## Focused tests

The test suite now verifies:

- strong registered specific interest can establish admission;
- weak or broad interest cannot do so automatically;
- direct practical local utility can establish admission;
- nearby ordinary crime does not gain admission from location alone;
- 8/12/20-minute editions expand across multiple worthwhile admitted stories;
- a 20-minute edition still underfills when a long admitted candidate remains below the quality floor;
- same-family marginal values diminish without becoming a quota;
- strict overrun quality, distant-local rejection, low-confidence rejection, favorite-source limits, public priority, deterministic ordering, and existing synthetic-profile behavior remain covered.

## Frozen real-fixture before and after

| Profile | Budget | Before | After |
|---|---:|---:|---:|
| Primary | 8 | 3 stories, 4:13 | 3 stories, 4:13 |
| Primary | 12 | 3 stories, 4:13 | 5 stories, 11:48 |
| Primary | 20 | 3 stories, 4:13 | 6 stories, 16:00 |
| Developer | 8 | 1 story, 2:37 | 1 story, 2:37 |
| Developer | 12 | 1 story, 2:37 | 1 story, 2:37 |
| Developer | 20 | 1 story, 2:37 | 2 stories, 6:43 |
| Regional | 8 | 1 story, 2:37 | 3 stories, 6:27 |
| Regional | 12 | 1 story, 2:37 | 4 stories, 8:33 |
| Regional | 20 | 1 story, 2:37 | 6 stories, 14:48 |

The complete deterministic order and rejection reasons are in [`PHASE_2B_SELECTION.md`](PHASE_2B_SELECTION.md).

## Human review

### Primary

The planned Kosovo outage is now `reader-relevant`. It is not selected at 8 minutes because the 5:57 full treatment cannot fit after the stronger public-interest and compact local items within the 8:24 ceiling. It is selected at 12 and 20 minutes. The editions expand 4:13 -> 11:48 -> 16:00 without continuity loss. The additional social-housing and police-accountability reports already passed reviewed admission and are not obvious filler.

### Regional

The Formula 1-heavy profile now selects two F1 reports at 8 minutes, three at 12, and four at 20. Same-family value declines at each addition. The regional results are materially different from the developer results at every budget.

### Developer

The 8- and 12-minute editions remain sparse. The ready pool contains no science or technology-family Story and its only engineering-family Story is Kosovo-specific practical information. The sparse result is therefore attributable to the frozen usable pool rather than the corrected explicit-interest admission path. At 20 minutes, a second materially important world report enters under the relaxed large-budget floor.

### Global checks

- The distant Kazakhstan local story remains rejected.
- The Ferizaj threat/firearm report and Kosovo visitor drowning remain rejected.
- The low-confidence F1 ratings feature remains rejected.
- No continuity loss occurs across the canonical budgets.
- Every 20-minute run still underfills; the selector does not fill at all costs.
- Saturation remains visible: the regional profile does not take all seven ready F1 reports.

## Review gate

**A. The calibrated policy is credible enough to proceed to Step 5 publication-document resolution and the first personalized EPUB.**

This checkpoint does not begin Step 5. Further policy tuning is deferred; any new failure must be reviewed separately rather than tuned again against this same fixture in this run.
