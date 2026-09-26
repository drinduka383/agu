---
name: agu-reader-profile
description: Use when changing the canonical ReaderProfile schema, configuration, interest semantics, or profile-based relevance and ranking in agu or Ka’agu.
---

# ReaderProfile and relevance

`ReaderProfile` is the shared source of reader preferences. Inspect `models.py`, `profile.py`, the profile loader in `config.py`, and the canonical TOML profile before changing its semantics. Do not add reader-name-specific rules or create a separate Ka’agu personality model.

Keep native discovery relevance and Ka’agu's source-neutral projection separate where their evidence or scoring inputs differ. Reuse profile meaning, not native provider snapshots. Evaluate rich story evidence when available; distinguish specific interests from broad ones, and keep matches and ordering explainable. Kagi categories are corpus inputs, never profile weights or quotas.

Preserve the relevance gate unless the task explicitly changes it. Make ranking deterministic, avoid letting broad mentions outweigh strong specific evidence, and do not force a topic or edition size. Check `tests/test_profile.py`, `tests/test_config.py`, and `tests/kaagu/test_kaagu.py` according to the changed path.
