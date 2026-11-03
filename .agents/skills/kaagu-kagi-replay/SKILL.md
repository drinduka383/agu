---
name: kaagu-kagi-replay
description: Use when building, auditing, or changing Ka’agu's Kagi adapter, rich-story normalization, captured corpus replay, personalized ranking, or selected-image cache.
---

# Ka’agu Kagi adapter and replay

Ka’agu delegates discovery/acquisition to Kagi and then uses agu's story, continuity, Edition, and EPUB abstractions. Keep Kagi-specific behavior inside `src/ereader_digest/kaagu/adapter.py`, `composition.py`, and `cli.py`; do not route it through native discovery, providers, enrichment, Google News resolution, or treatment. The canonical product intent is in `docs/PRODUCT_THESIS.md`.

Use the Kagi category index's supplied identifiers and filenames. A live build captures complete raw responses with checksums; an offline replay validates and reads that snapshot without Kagi or image network calls. Do not fetch publisher pages. Preserve upstream provenance and rich structured content as source-neutral Story blocks; use strong canonical source evidence for within-corpus duplicate handling, not cluster numbers or headline equality.

Apply the existing ReaderProfile to normalized stories before finite composition. Keep gate, fit evidence, personalized ordering, continuity, presentation, and cost diagnostics inspectable. Capture only selected Kagi-supplied image candidates after composition; validate and cache them with provenance/checksum, and allow image failure to leave the story publishable.

The CLI is `python -m ereader_digest.kaagu build --profile PROFILE --category CATEGORY_ID --output FILE` (repeat `--category` as needed), or `python -m ereader_digest.kaagu replay --snapshot DIR --profile PROFILE --output FILE` for offline reconstruction. Start with `tests/kaagu/test_kaagu.py`; do not refresh category/story feeds when the task is explicitly snapshot-only.
