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
- validation and review-handoff automation
- Phase 2B Step 1 - source-roster audit and freeze
- Phase 2B Step 2 - frozen real morning snapshot
- Phase 2B Step 3 - candidate preparation, reviewed annotations, and event mapping
- Phase 2B review-resolution checkpoint - publication suitability, date intervals, and frozen reviewed event mappings
- Phase 2B Step 4 - selector-ready gate and frozen real-source editorial selection

Current approved phase: **Phase 2B**

Current review gate: **Step 4 is complete; stop before Step 5 publication-document resolution until explicitly approved.**

The unchanged Phase 2A.1 selector ran against exactly 18 selector-ready Stories for the three canonical profiles at 8, 12, and 20 minutes. The deterministic report is in `docs/PHASE_2B_SELECTION.md`. It records severe underfill, no budget expansion, and identical developer/regional selections. Do not tune policy or generate an EPUB before review.

## Canonical docs

- [README](README.md)
- [Project](docs/PROJECT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Phase 2A.1](docs/PHASE_2A_1.md)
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
- Keep Phase 2A.1 scoring frozen during the first real-source trial; record failures before tuning.
- Selector cost must match the actual published text.
- Freeze the source roster before inspecting primary-profile winners.
- Stop at documented review gates.
