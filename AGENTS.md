# Agent handoff

## Project

agu is a finite personalized morning edition for e-readers.

## Delivery laptop handoff

Read [the current delivery handoff](docs/DELIVERY_HANDOFF.md) before resuming wireless work. It records the actual Clara BW tests, unresolved native Sync/TLS failure, private-state migration boundaries and next diagnostic. Older claims of no physical testing are historical. No successful stock Sync delivery is established.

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
- deterministic private-alpha ReaderProfile and canonical renderer foundation

Current approved phase: **bounded private alpha**

**Current priority override:** The user has authorized self-hosted wireless delivery and profile-to-delivery setup on the delivery branch. Prefer ordinary stock Kobo Sync, preserve normal Kobo purchases, and retain the free self-hosted path regardless of optional commercial licensing. Do not change editorial algorithms or native agu/main. Physical device settings still require explicit approval. See [self-hosted Kobo setup](docs/SELF_HOSTED_KOBO_SETUP.md). The earlier delivery deferrals below are historical and do not block this authorized work.

Current authorization: **Implement the first coherent bounded discovery/editorial vertical slice**, per the explicit 2026-09-12 user assignment and [Product thesis](docs/PRODUCT_THESIS.md). This supersedes the prior stop-before-DiscoveryPlan gate.

Preserve canonical ReaderProfile and Edition/EPUB and the frozen Sep 8/Sep 9 controls. Credential-free heterogeneous discovery, replayable snapshots, deterministic treatment, continuity, diagnostics and optional bounded images are authorized. Delivery, deployment, accounts, onboarding UI and ML remain outside scope.

**Current product source of truth:** [Product thesis](docs/PRODUCT_THESIS.md). Historical Phase 2B documents and fixtures remain frozen experimental controls, not current discovery doctrine.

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
