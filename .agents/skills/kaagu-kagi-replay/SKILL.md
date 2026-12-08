---
name: kaagu-kagi-replay
description: Use when building, auditing, or changing agu's Kagi News adapter, rich-story normalization, captured corpus replay, or selected-image cache.
---

# Kagi News adapter and replay

Keep Kagi-specific behavior isolated inside `src/ereader_digest/kagi.py`; do not route it through `discovery.py` or linked-page extraction.

Use the Kagi category index's supplied identifiers and filenames. A live build captures complete raw responses with checksums (`kind: "kaagu-kagi-batch"`); an offline replay validates and reads that snapshot without Kagi or image network calls. Do not fetch publisher pages. Preserve upstream provenance and rich structured content as source-neutral `Story` blocks; merge cross-category duplicates using canonical source URL overlap (`merge_category_duplicates`), not cluster numbers or headline equality.

After unified composition in `src/ereader_digest/unified.py`, capture only selected Kagi-supplied image candidates (`capture_selected_images`), validate and cache them with provenance/checksum in `image-cache/manifest.json`, and allow image failure to leave the story publishable.

Run builds via `agu build --config agu.toml` and offline snapshot replays via `agu replay output/YYYY-MM-DD/snapshot --config agu.toml`.
