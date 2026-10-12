# Workspace layout

Use two Git worktrees: `~/Projects/e-reader_app` on `main` for native agu and `~/Projects/e-reader_app-kaagu` on `experiment/kaagu` for the Kagi experiment. Both are the same Git repository and share the canonical `Story`, `Edition`, continuity, ReaderProfile, and EPUB infrastructure. Native discovery stays on `main`; Ka’agu’s adapter, composition, and CLI live under `src/ereader_digest/kaagu/`.

Ka’agu captures one morning under `output/kaagu/YYYY-MM-DD/`: `snapshot/` holds immutable raw Kagi responses, manifests/checksums, captured history input, and the image cache; keep these for deterministic replay. A build with `--supplemental` also stores arXiv, PubMed, ERIC, MIT Robotics, PLOS Biology, and PLOS Computational Biology responses under `snapshot/supplemental/`; `combined_manifest.json` pins both sets of checksums. Their bounded queries/feed URLs are in `config/kaagu-supplemental.toml`. Replays automatically include direct-source records when that manifest exists and make no network requests. `history.json` is continuity state and should also be preserved. `kaagu.epub`, `presentation.json`, and `diagnostics.json` are reproducible build outputs and may be replaced or regenerated.

The positive October 9 Kobo reference is recorded in [its checksum note](KAAGU_POSITIVE_REFERENCE_2026-10-09.md). The controlled ten-morning workflow, freshness checks, and private reader-feedback template are in the [Ka’agu reliability experiment guide](KAAGU_10_MORNING_EXPERIMENT.md).

Create the worktree’s environment once, then replay offline:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

```bash
PYTHONPATH=src .venv/bin/kaagu replay \
  --snapshot output/kaagu/2026-09-25/snapshot \
  --history-input output/kaagu/2026-09-25/snapshot/history-input.json \
  --profile config/alpha-prishtina.toml \
  --output /tmp/kaagu.epub
```

The root-level untracked `cool` path is unrelated user data; do not inspect, move, stage, delete, or modify it.
