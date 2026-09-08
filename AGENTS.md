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
- Phase 2B Step 1 — source-roster audit and freeze

Current approved phase: **Phase 2B**

Current review gate: **Step 1 is complete; stop before Step 2 until explicitly approved.**

The frozen roster is in `config/phase-2b-sources.toml`. Do not capture the real morning snapshot, annotate real stories, or inspect primary-profile winners before Step 2 approval.

## Canonical docs

- [README](README.md)
- [Project](docs/PROJECT.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Phase 2A.1](docs/PHASE_2A_1.md)
- [Phase 2B](docs/PHASE_2B.md)
- [Phase 2B source audit](docs/PHASE_2B_SOURCES.md)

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
