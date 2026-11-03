# Ka’agu publication history

The daily command must use the same shared history for every morning:

```bash
PYTHONPATH=src python -m ereader_digest.kaagu build \
  --profile config/alpha-prishtina.toml \
  --category tech --category ai --category science --category linux_oss \
  --category kosovo --category china --category space --supplemental \
  --history output/kaagu/history.json \
  --output "output/kaagu/$(TZ=Europe/Belgrade date +%F)/kaagu.epub"
```

Run from the Ka’agu worktree with Python dependencies available. If using the original worktree's virtual environment, substitute `/home/drind/Projects/e-reader_app/.venv/bin/python` for `python`; `PYTHONPATH=src` still selects the Ka’agu source tree.

An explicit `--history` is used for both reading and writing. Without it, the default remains `history.json` beside the EPUB. A missing/empty history produces a warning distinguishing an established publication workflow from a first or deliberately new history. Corrupt, unrelated, or unreadable history is refused before collection.

A live build records history only after the EPUB and reports succeed. Writes are locked, checked against the state read for publication, backed up, and atomically replaced. The ledger identifies a publication by issue date and edition ID; identical registration is a no-op, conflicting artifacts are refused. Source fingerprints retain their existing continuity semantics. Receipts retain artifact hashes and component IDs, not article text. Their edition timestamp is the preserved build timestamp, **not a measured delivery/read time**.

## Delivered review editions

Replay never advances history. If a review EPUB is actually delivered/read as an edition, the operator must explicitly register it:

```bash
PYTHONPATH=src python -m ereader_digest.kaagu register-publication \
  --edition output/kaagu/YYYY-MM-DD/review/kaagu.epub \
  --date YYYY-MM-DD --history output/kaagu/history.json --dry-run
```

Inspect the preview, then remove `--dry-run` to register. The EPUB must have its matching `presentation.json` and `diagnostics.json` beside it and an accessible checksummed source snapshot with frozen history input. Registration validates EPUB identity/date/article order, reports, selected/component identities, source checksums, and captured fingerprint evidence. It does not select another lineup, regenerate the EPUB, fetch data, or infer identity from titles.

When a preserved reference lock exists, pass `--reference-lock PATH` for additional original-artifact checksum verification. For initial migration only, `--prior-history PATH` preserves validated legacy continuity state in a missing/empty canonical history. Register actual issues chronologically. Later same-day legacy evidence is retained only when the selected content signatures are identical; a conflicting later version is refused. Never register a hypothetical audit replay as a delivered edition.

History, lock files, backups, publication receipts, captures, and reader logs remain local under ignored `output/`. Preserve snapshots and their `history-input.json` files. The mutable canonical history can be backed up independently without editing those inputs.

## October 10 experiment finding

Morning #1 exposed a read/write path mismatch and a delivered review missing from history, allowing three unchanged preprints to repeat. Repairing publication state does not address the separate observations: heavy arXiv concentration, acquisition-order ties, information-value substitution imbalance, or procedural follow-ups under new Kagi identities without shared source URLs. Those remain experiment findings; ranking, providers, event matching, and presentation are unchanged. No quotas or diversity bonuses were added.
