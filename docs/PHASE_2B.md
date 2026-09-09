# Phase 2B — real-source personalized edition trial

## Purpose

Phase 2B is the smallest credible experiment that connects the existing deterministic editorial selector to a real publication candidate pool.

The goal is to produce one real personalized EPUB from a frozen morning candidate pool using reviewed metadata and the existing Phase 2A.1 selector.

This phase is meant to prove:

```text
real sources
→ trustworthy candidate preparation
→ reviewed story metadata
→ real reading costs
→ existing editorial selection
→ ordered personalized EPUB
```

It does **not** attempt autonomous news judgment.

It does **not** introduce AI ranking, rewriting, summarization, accounts, hosted infrastructure, scheduling, delivery automation, billing, or a web interface.

The editorial policy from Phase 2A.1 should remain frozen initially. If real data exposes failures, record them before tuning weights.

## Product principles to preserve

agu is:

- a finite personalized morning edition for e-readers;
- morning-first, not necessarily morning-only forever;
- offline-first;
- publication-first;
- intended to feel complete and finite;
- designed around an attention budget rather than an infinite feed.

The reader should roughly provide:

1. how much reading time they have;
2. their interests;
3. how important those interests are.

Current preferred importance model:

- 1 = some interest
- 2 = important
- 3 = very important

Personalization must not become engagement optimization. The reader should not see explanations such as “because you like robotics” or internal editorial score reasoning.

A story can earn inclusion because it is:

- materially important;
- materially reader-relevant;
- materially useful;
- materially important to the reader's geography or practical context;
- useful for composition/context.

Public-interest stories can surface without explicit topic matches. A dramatic event somewhere in the world is not automatically globally important.

Broader-importance overrides should require genuine broader consequence, such as:

- cross-border consequences;
- major economic effects;
- major geopolitical effects;
- widespread safety implications;
- historic significance;
- major science/technology significance;
- substantial international consequence.

Favorite/followed sources are relevance boosts, never guarantees.

No filler should be added merely to hit a reading-time target. Underfilling is preferable to filler.

Longer editions should generally preserve stronger shorter-edition stories when sensible, but strict subset continuity is not required.

Soft topic saturation should remain. Multiple strong stories from the same broad family may still appear, but marginal value should fall as the edition becomes saturated.

No hard publication-category quotas should be introduced.

## Phase 2B Step 1 — source-roster audit and freeze

**Status:** completed 2026-09-08. See the [source audit and freeze](PHASE_2B_SOURCES.md) and canonical roster in [`config/phase-2b-sources.toml`](../config/phase-2b-sources.toml).

The roster was selected before candidate capture, annotation, editorial selection, or personalized EPUB generation. Stop for roster review before Step 2.

Target approximately eight complementary RSS/Atom sources:

- 2 general/world news;
- 2 Kosovo/Balkan/public-service;
- 2 engineering/robotics/biomedical research;
- 1 general science/technology;
- 1 Formula 1.

These counts are discovery guidance only. They are not publication quotas, architectural limits, hard category constraints, or guaranteed source counts forever.

Prefer RSS/Atom first. Add at most one structured/public endpoint only if a concrete coverage gap cannot reasonably be filled through feeds.

Existing example feeds such as Python Blog, Raspberry Pi News, and NASA do not provide sufficient editorial coverage for the real personalized trial.

Source selection must be frozen **before** looking at which stories would be most attractive to the primary reader profile. This avoids source-selection overfitting.

Do not replace synthetic favorite-source IDs with real favorites based on attractive outcomes.

Choose sources based on:

- coverage;
- reliability;
- freshness;
- feed usability;
- reasonable private-prototype accessibility.

For each serious source candidate, evaluate:

- current feed availability;
- update freshness/frequency;
- feed reliability;
- full-content vs abstract vs teaser;
- whether linked-page extraction would be technically usable;
- whether linked-page extraction appears reasonably permissible for a private personal prototype;
- timestamp quality;
- language;
- duplication/overlap with other sources;
- relevance to its intended coverage role.

Record:

- selected sources;
- why each selected source earned its place;
- serious rejected candidates;
- why each rejected candidate was rejected;
- unresolved technical/access/licensing uncertainties.

The final roster should be reproducible through configuration/documentation.

Do not build a public redistribution model around publisher full text. This phase is a private personal prototype. Use accessible/permitted source content conservatively. Future redistribution/public product licensing is a separate product/legal question.

## Phase 2B Step 2 — frozen real morning snapshot

Do not implement this until the frozen source roster has been reviewed and Step 2 is explicitly approved. Then capture one reproducible morning candidate pool.

Use:

- a fixed cutoff timestamp;
- the preceding 24-hour window.

Aim for roughly 20–40 usable candidates if naturally available. Do not force volume. Do not widen the window merely to hit a target candidate count.

Store enough bounded local snapshot data so the exact candidate pool can be replayed deterministically. The snapshot should preserve enough information for reproducibility, including relevant fetched content, timestamps, identities, and reviewed annotations.

Do not commit publisher full article bodies into public repository fixtures. Private local snapshot content should remain private/ignored where appropriate.

Frozen replay should produce identical editorial choices and ideally identical EPUB bytes for the same inputs.

## Candidate preparation

Phase 2B needs a candidate-preparation layer between live source ingestion and the editorial selector.

The intended flow becomes:

```text
fetch
→ normalize/deduplicate
→ prepare readable publication text
→ annotate/group stories
→ measure actual reading cost
→ editorial selection
→ ordered publication
→ EPUB
```

The current live pipeline selects by count before full extraction. The personalized Phase 2B path must **not** allow `max_items` or source priority to silently pre-shortlist candidates before editorial selection.

Readable content and credible reading cost need to be established before the editorial selector chooses the final edition.

Candidate preparation should:

- reject unusable bodies;
- reject or flag uncertain timestamps for review;
- preserve source;
- preserve canonical URL;
- preserve title;
- preserve author where available;
- preserve publication time;
- retain feed categories/tags where available;
- deduplicate exact identities;
- prepare actual readable publication text;
- measure reading cost from that prepared text;
- construct the existing `Story` abstraction;
- preserve the truthful cost of each representative document and record credible Standard-treatment eligibility separately.

Do not assume `source_items[0]` is always the publication document. Use an explicit Story ID → publication-document mapping.

## Story grouping and deduplication

Phase 2B should distinguish documents from stories. Multiple reports can describe one `Story`. Provenance should be retained.

Exact duplicate handling may use:

- canonical URL identity;
- publisher identity;
- normalized fingerprints.

Same-event different-report grouping should initially use a manually reviewed event-ID mapping.

Similar titles should only flag possible duplicates. Do not automatically merge stories based solely on title similarity. The two Step 3 multi-document mappings are frozen as explicit `reviewed_same_event` entries; future same-event grouping must use the same reviewed mechanism.

Repeated reports must not:

- multiply importance;
- refresh event age;
- increase confidence merely through repetition.

One representative publication document should be chosen per selected story.

## Annotation policy

Real-source metadata must remain conservative and reviewable.

Use one TOML annotations file keyed by stable identities. Include short internal evidence notes for review.

Missing required judgments should result in **needs review** rather than guessed values.

### Topic annotations

- Use feed categories where useful.
- Use unambiguous phrases.
- Manually review ambiguity.
- Preserve topic specificity.
- Do not allow broad topic ancestry to dominate narrow explicit interests.

### Primary family

Explicitly annotate the story's broad family. This matters for soft saturation/diminishing returns.

### Location

Annotate the place affected by the event. Do not use publisher headquarters/location as story location.

### Importance

Use reviewed evidence. Do not infer importance from dramatic wording alone.

### Broader consequences

Require explicit reviewed evidence. Do not simply mark something global because it sounds large.

### Confidence

Reflect quality/strength of evidence for the story metadata. Do not use publisher reputation alone as confidence.

### Utility

Represent practical/professional/intellectual applicability. Do not infer solely from topic keywords.

### Context links

Use only explicit relationships. Do not invent a contextual graph.

## Reading cost

The selector must use the cost of the actual text that will be published.

Never budget a “Brief” treatment and then publish the full article. This is a hard Phase 2B constraint.

Use prepared readable publication text first, then derive reading time. Target approximately 220 words per minute. Use seconds internally where practical.

Do not round each article aggressively before selection. Round only edition-level display values when appropriate.

Include captions and a documented image allowance if those materially affect reading time.

Brief/Standard/Deep remain future treatment abstractions. Phase 2B keeps one exact source-text cost per Story, but Standard-treatment credibility is separate: teaser-only or under-100-word representatives are automatically blocked, while over-1,000-word texts are reported without truncation or hidden cost changes.

Do not invent shorter treatment costs if no shorter transformed text exists. Do not truncate an article and label it a Brief merely to make the budget fit.

If full articles make the edition sparse, treat that as evidence for Phase 2C rather than hiding the problem.

## Prose and presentation

Use cleaned source prose. Do not rewrite or summarize source prose in Phase 2B. Transformation belongs to a later phase.

Preserve the established morning presentation behavior:

- calm typography;
- restrained emphasis;
- restrained links;
- one subtle Read original link per story;
- embedded lead images conservatively;
- block code omitted from the default morning edition;
- inline code retained where appropriate;
- cleanup of trailing site chrome;
- captions handled cleanly;
- compact Kobo-friendly navigation.

Do not regress the current TOC/layout decisions.

Preferred TOC direction:

- subtle italic date above Contents;
- bold section/category headings;
- normal article titles;
- increased vertical spacing between article titles;
- no unnecessary numbering;
- no unnecessary bullets if spacing works better.

The renderer should eventually accept explicit editorial ordering/sections rather than regrouping by publisher.

For Phase 2B:

- preserve editorial story order;
- if metadata naturally yields roughly 2–4 coherent sections, use them;
- do not force weak sections;
- a single “Morning edition” section is acceptable if no meaningful grouping exists.

Do not introduce publication quotas by section.

## Primary profile

Keep the existing primary-reader profile from Phase 2A.1 conceptually unchanged. Do not tune it to make the real edition look better.

Key reader interests include the previously established mix around areas such as:

- robotics;
- prosthetics;
- BCI/HMI;
- engineering;
- relevant science/technology;
- Formula 1;
- Kosovo/Balkan practical/public context.

The exact canonical profile values already present in the Phase 2A.1 implementation should remain the source of truth unless explicitly changed later.

Use the same candidate pool across synthetic/comparison profiles. Annotation meanings must remain constant between profiles. Profile differences should change selection, not source annotation truth.

## Editorial policy freeze

Freeze Phase 2A.1 scoring and admission behavior for the first real-source trial. The first Step 4 run exposed bounded failures; the one-pass Phase 2A.2 calibration is documented in [`PHASE_2A_2.md`](PHASE_2A_2.md).

Do not immediately tune weights because a real story looks surprising. Instead record:

- false positives;
- false negatives;
- over-saturation;
- under-saturation;
- poor importance handling;
- weak geographic judgment;
- weak utility judgment;
- continuity failures;
- budget pathologies.

Only after reviewing those failures should Phase 2A.1 policy changes be considered. That review produced the single Phase 2A.2 calibration; the frozen source and annotation fixture remained unchanged.

## Acceptance criteria for Phase 2B

The first Phase 2B personalized trial should satisfy:

- one frozen real 24-hour snapshot;
- primary profile unchanged;
- selected stories have reviewed metadata;
- selected stories have provenance;
- selected stories have renderable prepared text;
- selector cost corresponds to published text;
- no duplicate event appears twice;
- editorial ordering is preserved in EPUB;
- synthetic/comparison profiles produce meaningfully different selections from the same pool where appropriate;
- no internal editorial score explanations appear in the publication;
- no filler is added merely to hit the time target;
- underfill is reported rather than hidden;
- maximum budget overrun follows existing Phase 2A.1 policy: approximately 5%, capped at one minute;
- clear failure with zero selected stories must not overwrite a previously valid edition;
- frozen replay reproduces selection deterministically;
- failure of individual feeds remains graceful;
- validation remains clean;
- EPUBCheck passes;
- physical Kobo review is performed before advancing.

A technically valid nearly-empty EPUB should not be presented as editorial success.

## Physical review

Before considering Phase 2B complete:

- validate with `make check`;
- validate the sample EPUB with EPUBCheck;
- inspect navigation in Calibre or equivalent;
- read the resulting edition on a physical Kobo.

Review:

- layout;
- completeness;
- relevance;
- ordering;
- actual reading time;
- whether the edition feels finite;
- whether any source article feels like filler;
- whether source/grouping choices feel natural;
- whether images help or distract;
- whether provenance is sufficient without encouraging escape back to the web.

## Known risks

Track, do not hide:

- incomplete feed bodies;
- teaser-only feeds;
- publisher extraction/access limits;
- uncertain redistribution rights;
- weak Kosovo/local RSS coverage;
- multilingual source handling;
- timestamp ambiguity;
- annotation bias;
- missed duplicate events;
- over-saturation of reader-favorite topics;
- public-interest false positives;
- full articles consuming too much of the attention budget;
- source coverage overlap;
- unstable feeds.

## Smallest implementation sequence

Approved intended Phase 2B sequence:

1. audit and freeze source roster;
2. capture one frozen morning candidate pool;
3. prepare candidate documents, freeze reviewed annotation/event mappings, choose publication representatives, and measure exact text costs;
4. run the existing selector for primary and comparison profiles;
5. resolve selected `Story` → publication document explicitly;
6. produce editorially ordered EPUB;
7. run validation;
8. produce review handoff;
9. stop for physical Kobo review.

Do not jump ahead merely because later steps seem easy.

**Current stop:** The bounded Phase 2A.2 calibration and exact frozen-fixture rerun are complete. The policy review gate passes, as documented in [`PHASE_2A_2.md`](PHASE_2A_2.md), and [`PHASE_2B_SELECTION.md`](PHASE_2B_SELECTION.md) contains the updated deterministic choices. Step 5 publication-document resolution is next, but it has not begun and no personalized EPUB has been generated.
