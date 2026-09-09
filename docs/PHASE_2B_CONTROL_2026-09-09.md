# Sep 9 Phase 2B historical control edition

This control uses the existing full-source Standard method for `2026-09-08T07:15:00Z` through `2026-09-09T07:15:00Z`. It does not modify Sep 8, add sources, recalibrate selection, change the primary 12-minute profile, or introduce a treatment layer.

## Capture

Snapshot: `var/phase-2b-control/snapshot-2026-09-09T071500Z/`

Snapshot ID: `698d9f01347f1ec9560a2a786174ad56161322bd6c2556eb4b6d13a629e4b638`

All eight approved sources returned HTTP 200 with no source failures.

| Source | Feed entries | Candidates |
|---|---:|---:|
| BBC World | 27 | 12 |
| Global Voices | 15 | 1 |
| KALLXO | 11 | 5 |
| Balkan Insight | 90 | 10 |
| MIT News Robotics | 50 | 0 |
| eLife Recent | 100 | 10 |
| ScienceDaily Top Science | 60 | 7 |
| Motorsport Week F1 | 10 | 6 |
| **Total** | **363** | **51** |

The 312 exclusions were 293 before-window and 19 after-cutoff entries.

## Preparation and readiness

Separate reviewed annotations and event mappings are stored in `config/phase-2b-control-2026-09-09-annotations.toml` and `config/phase-2b-control-2026-09-09-events.toml`.

All 51 documents map to 51 single-document Stories. Existing publication cleanup removes confirmed syndication footers, empty related chrome, and image-only captions before cost measurement. No editorial prose is rewritten or summarized.

Prepared-set SHA-256: `be253a910247788c813a6112e68e4510f99cf82e2e220bfe3af46f600bf5f3e6`

- Prepared Stories: 51
- Selector-ready Stories: 12
- Stories with review markers: 11
- Rejections: 0

Non-ready documents are blocked normally by teaser-only, under-100-word, or date-window rules.

## Primary 12-minute selection

| Order | Story | Words | Cost |
|---:|---|---:|---:|
| 1 | Radoniq Lake hotel and restaurant closed | 275 | 1:15 |
| 2 | Pal Lekaj €53 million retrial verdict expected | 648 | 2:57 |
| 3 | Kosovo planned power outages for Sep 9 | 902 | 4:06 |
| 4 | Liam Lawson retained while Isack Hadjar remains out | 242 | 1:06 |
| 5 | Red Bull response to FIA ADUO findings | 318 | 1:27 |
|  | **Total** | **2,385** | **10:51** |

The edition underfills the target by 1:09. No filler was added.

## OpenAI / Navier–Stokes benchmark

The expected OpenAI/Navier–Stokes story was not discoverable. `Navier` and `Stokes` occur in none of the eight stored raw feeds, candidates, or exclusions. The only `OpenAI` occurrence is a GPT-5.2 link inside an unrelated MIT robotics article dated July 13, 2026, excluded before the window. MIT News Robotics produced zero candidates.

The benchmark therefore never entered the candidate pool, received no annotation, was not selector-ready, and could not be ranked or selected. This is a source-coverage miss.

Other engineering/AI/science material included the BBC Arm chief's AI-cancer prediction and Meta child-safety report, both blocked as teaser-only/short; ScienceDaily's quantum-gravity observation, blocked under 100 words; and eLife research including cell-free protein synthesis and neuroscience, blocked by date-only publication-time uncertainty. The unchanged full-source method also favored two short F1 items while the highly ranked 604-word Kosovo PISA science-education article did not enter the final assembly, exposing the existing treatment/cost limitation without changing policy.

## Publication and validation

EPUB: `output/agu-phase-2b-control-edition-2026-09-09.epub`

EPUB SHA-256: `d382de4a1c30480ab517412329e496f58536c8755dc404424efb6c379f2d0193`

The repeated build is byte-identical. Archive inspection confirms two source sections, all five titles in selector order, five renderer-provided original-source links, no syndication chrome, and no internal editorial diagnostics. EPUBCheck 5.3.0 reports 0 fatals, 0 errors, 0 warnings, and 0 infos. Full validation passes 172 tests, wheel build, and installed `agu` and compatibility CLI smoke tests; the wheel used the already-installed build dependency because validation ran without network access.

**Stop:** This control does not authorize the new treatment layer, automation, Pi deployment, delivery, or another calibration pass.
