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

Current approved phase: **Phase 2B**

Current review gate: **The calibrated policy passes review. Step 5 publication-document resolution is next, but has not begun.**

The one-pass Phase 2A.2 calibration used the unchanged snapshot, annotations, event mappings, profiles, costs, and exact 18-Story readiness gate. The deterministic report is in `docs/PHASE_2B_SELECTION.md`; rationale and human review are in `docs/PHASE_2A_2.md`. Do not tune again against this fixture or generate an EPUB without starting the separately approved Step 5 work.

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
