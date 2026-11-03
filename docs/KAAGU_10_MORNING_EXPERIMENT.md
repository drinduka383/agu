# Ka’agu: ten-morning reliability experiment

Use the positive October 9 reference in [KAAGU_POSITIVE_REFERENCE_2026-10-09.md](KAAGU_POSITIVE_REFERENCE_2026-10-09.md) as a comparison point, not as a lineup to reproduce. Mornings #1–#3 used the previous source roster; later runs use the ERIC query repair and PLOS feeds recorded in [the coverage audit](KAAGU_EDITORIAL_EVIDENCE.md). Keep profile weights, editorial scoring, continuity, presentation, and time limits fixed, and note the source-roster transition when comparing mornings.

## Capture one morning

Run from the Ka’agu worktree root on `experiment/kaagu`. This uses the configured seven-category Kagi corpus plus arXiv, PubMed, ERIC, MIT Robotics, PLOS Biology, and PLOS Computational Biology. `--supplemental` is important: it loads the bounded provider configuration and captures those sources with Kagi.

```bash
RUN_DATE="$(TZ=Europe/Belgrade date +%F)"
PYTHONPATH=src python -m ereader_digest.kaagu build \
  --profile config/alpha-prishtina.toml \
  --category tech \
  --category ai \
  --category science \
  --category linux_oss \
  --category kosovo \
  --category china \
  --category space \
  --supplemental \
  --output "output/kaagu/${RUN_DATE}/kaagu.epub" \
  --history output/kaagu/history.json
```

The default capture path is `output/kaagu/${RUN_DATE}/snapshot/`. The command writes the canonical `kaagu.epub`, `presentation.json`, and `diagnostics.json` beside that snapshot. Keep the snapshot, its manifests/checksums, captured history input, image cache, and shared `output/kaagu/history.json`; those are required to reproduce the run. The EPUB and two reports are derived outputs. ERIC abstracts retain any supplied abstractor and rights/license metadata; an absent item license is recorded as unknown, not as permission. PLOS abstracts retain author, journal, DOI and feed license metadata with a visible attribution; the general publisher default is marked as subject to article-specific exceptions. These feeds do not acquire full articles or images.

The build refuses to recapture into an existing snapshot directory. For a rerun of an already captured morning, replay that snapshot to a separate output path instead of editing or replacing the capture:

```bash
PYTHONPATH=src python -m ereader_digest.kaagu replay \
  --snapshot "output/kaagu/${RUN_DATE}/snapshot" \
  --history-input "output/kaagu/${RUN_DATE}/snapshot/history-input.json" \
  --profile config/alpha-prishtina.toml \
  --output "output/kaagu/${RUN_DATE}/replay/kaagu.epub"
```

Replay is offline and does not advance continuity history. A new live morning reads and writes the same shared `--history` file. If a review edition is actually delivered/read, register it explicitly as described in [Publication history](KAAGU_PUBLICATION_HISTORY.md). The command examples require a Python environment with project dependencies; that document includes the existing shared-venv invocation.

## Check each run

In `diagnostics.json` and `presentation.json`, record:

- run/edition date and generated-at or capture timestamps
- Kagi batch ID and timestamp, separately from the supplemental capture time
- each provider's status, request count, record count, failures, and warnings
- selected story count, ordered titles and source types, exact reading seconds, and any underfill
- the EPUB and diagnostics paths

An empty provider is different from a failed or missing provider. A published EPUB can still be a degraded run. Do not describe yesterday's Kagi batch as today's reporting: the local issue date follows its configured date basis, while the report exposes each provider's actual capture time. Before Kagi publishes its next daily batch, its newest stories may legitimately be from the previous date.

No recurring timer is installed. For the experiment, run the command manually each morning. If scheduling is useful later, a user-level cron job or systemd timer can invoke the same command; choose a time with the Kagi refresh cadence in mind and review provider freshness before treating the issue as complete.

## Reader evaluation

The local, git-ignored `output/kaagu/10-morning-log.md` is the private place to record feedback. It is not uploaded or sent anywhere. For each morning, note:

- overall rating out of 10
- genuinely interesting stories
- uninformative stories
- repeated information
- missed consequential developments
- source/credibility problems
- formatting problems
- stories worth sharing or reading further

Classify an observed defect as acquisition, source metadata, candidate relevance, editorial treatment, composition, presentation, or delivery. Keep feedback descriptive; do not change the profile or ranking during the ten-day measurement period.
