---
name: agu-native-discovery
description: Use when changing or auditing agu's native source discovery, provider adapters, collection snapshots, normalization, or offline replay. Do not use for Ka’agu's isolated Kagi adapter.
---

# Native agu discovery

Keep native discovery on its own path. The current product reference is `docs/PRODUCT_THESIS.md`; use `AGENTS.md` and `docs/ARCHITECTURE.md` for repository constraints and module boundaries. Historical Phase 2B material is a frozen control, not current discovery policy.

Trace the flow through `discovery.py` and `morning.py`: ReaderProfile/DiscoveryPlan, bounded provider collection, persisted replayable snapshot, normalized stories, inspectable decisions, then the canonical Edition/EPUB path. Keep HTTP/provider details out of domain models and keep Ka’agu out of native discovery.

Preserve raw evidence and diagnostics needed for deterministic replay. Replay must not make provider calls. Keep requests bounded and failures local to the affected source; never log credentials. Underfill is valid, and discovery categories are recall inputs rather than edition quotas.

Read the callers and focused tests before changing shared boundaries. Start with `tests/test_discovery.py` and `tests/test_morning.py`; use `make check` when the requested verification warrants the full repository gate.
