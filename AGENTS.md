# Agent handoff

## Project

agu is a finite personalized morning edition for e-readers.

## Current state

Completed:

- Phase 1
- Phase 1.5
- Phase 1.6
- Phase 2A
- Phase 2A.1
- Phase 2A.2 - bounded real-data editorial calibration
- validation and review-handoff automation
- Phase 2B Step 1 - source-roster audit and freeze
- Phase 2B Step 2 - frozen real morning snapshot
- Phase 2B Step 3 - candidate preparation, reviewed annotations, and event mapping
- Phase 2B review-resolution checkpoint - publication suitability, date intervals, and frozen reviewed event mappings
- Phase 2B Step 4 - selector-ready gate and frozen real-source editorial selection
- Phase 2B policy calibration and exact frozen-fixture rerun
- Phase 2B Step 5 development publication
- Sep 9 Phase 2B historical control edition

Current approved phase: **Phase 2B**

Current review gate: **The Sep 9 old-method control edition is complete. Stop before treatment-layer work, automation, or deployment.**

The bounded publication-preparation correction removes six confirmed KALLXO syndication footers without changing source prose or policy. The corrected fixture has 17 selector-ready Stories. Selection is in `docs/PHASE_2B_SELECTION.md`; publication resolution and validation are in `docs/PHASE_2B_PUBLICATION.md`. Stop before automation or deployment and perform physical Kobo review next.

## Canonical docs

- [README](README.md)
- [Project](docs/PROJECT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Phase 2A.1 historical policy](docs/PHASE_2A_1.md)
- [Phase 2A.2 calibration](docs/PHASE_2A_2.md)
- [Phase 2B](docs/PHASE_2B.md)
- [Phase 2B source audit](docs/PHASE_2B_SOURCES.md)
- [Phase 2B frozen snapshot](docs/PHASE_2B_SNAPSHOT.md)
- [Phase 2B candidate preparation](docs/PHASE_2B_PREPARATION.md)
- [Phase 2B editorial selection](docs/PHASE_2B_SELECTION.md)
- [Phase 2B development publication](docs/PHASE_2B_PUBLICATION.md)
- [Sep 9 Phase 2B control edition](docs/PHASE_2B_CONTROL_2026-09-09.md)

## Key commands

```bash
make check
make handoff PHASE=<name>
```

## Key rules

- Git and repository docs are canonical; do not infer current state from stale historical phase wording.
- Keep the live publication path and editorial abstractions conceptually distinct.
- Add no filler merely to hit the attention budget; underfill is valid.
- Do not introduce engagement optimization.
- No AI/rewrite layer, delivery, UI, scheduler, accounts, or billing work is approved yet.
- Keep Phase 2A.2 policy frozen after this one bounded calibration; record new failures before considering another change.
- Selector cost must match the actual published text.
- Do not alter the frozen Phase 2B fixture while evaluating policy.
- Stop at documented review gates.
