---
name: kaagu-morning-board-temp
description: Use when preparing a Ka’agu daily edition information board, recording Kobo reading feedback, or comparing morning-quality experiment results without changing editorial behavior.
---

# Temporary Ka’agu morning information board

Removable local workflow for the current morning experiment. Work on `experiment/kaagu`; never access `cool` or restore the native agu stash. Read `docs/KAAGU_10_MORNING_EXPERIMENT.md` and `docs/KAAGU_PUBLICATION_HISTORY.md` for maintained commands and history rules.

## Build or inspect

Only run a live build when the user requests a new morning edition. Use the documented canonical profile, seven Kagi categories, all supplemental providers, and explicit shared `output/kaagu/history.json`. Resolve the Kosovo-local calendar date. Inspect that date's output first: reuse a complete existing edition; never recapture an immutable snapshot or advance history twice. A missing shared history in an established workflow is a recovery warning, not permission to fabricate prior publications. Replay remains offline and does not publish or register automatically.

For a board-only or feedback request, read existing artifacts without rebuilding. Never change profile, acquisition, ranking, composition, presentation, images, or continuity to improve the board's results.

## Local board

Create/update one ignored `output/kaagu/YYYY-MM-DD/morning-board.md` from that edition's actual diagnostics, presentation report, and EPUB identity. Preserve existing reader notes. Keep it separate from immutable capture data; do not publish this board through the phone-download route.

Use this compact shape, marking unknown values explicitly:

- **Edition:** local issue date, build timestamp/timezone, exact EPUB path, edition ID and checksum.
- **Freshness:** Kagi batch ID/time, capture time, direct-provider capture time; distinguish yesterday's Kagi batch from today's issue.
- **Health:** each provider/category success, failure, empty or missing state; request/raw/normalized/gate counts when recorded. A valid EPUB is not proof of healthy acquisition.
- **Reading:** ordered titles and provider/source type; exact seconds per story and total, story count, image count, source destinations. Soft target 660 seconds; hard maximum 720 seconds.
- **Continuity:** exact history path, publication/registration status, repeat/material-update warnings. Include the diagnostics and presentation paths.
- **Warnings:** degraded sources, freshness, metadata, repetition or delivery problems supported by artifacts. Separate observations from suspected causes.
- **Reader feedback (unfilled until provided):** rating /10; worthwhile stories; uninformative stories; repeated information; missed consequential developments; source problems; formatting problems; stories worth sharing or reading further.
- **Follow-up:** classify each observed defect as acquisition, metadata, relevance, editorial treatment, composition, presentation, continuity/state, or delivery. Record a concrete question/evidence for later debugging; do not tune algorithms here.

Append/update the matching morning in ignored `output/kaagu/10-morning-log.md` without duplicating entries or overwriting feedback. Link to the board. Do not invent a rating, generalize one day's reaction into a ranking rule, or claim a suspected root cause is proven.

Report a short board summary and the local board path to the reader. Publishing a phone link uses `kaagu-phone-download-temp`; it exposes the EPUB only. These skills do not grant permission to commit, push, schedule timers, or send data to external services.

Delete this skill directory when the experiment is replaced. Boards and feedback remain private local records; skill removal must not delete them.
