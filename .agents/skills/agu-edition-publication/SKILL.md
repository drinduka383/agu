---
name: agu-edition-publication
description: Use when changing story continuity, material-update handling, finite edition composition, reading-time costs, or EPUB rendering in agu.
---

# Edition and EPUB path

Keep the canonical publication boundary: compose ordered `EditionItem` values into an `Edition`, then use the existing EPUB builder. Inspect `models.py`, `continuity.py`, `morning.py` or `kaagu/composition.py` for the active path before editing; native agu and Ka’agu have separate composition entry points.

Continuity suppresses unchanged previously read stories and admits material updates with new information first. Keep identity/history evidence distinct from ranking. Estimate cost from the exact reader-visible text and blocks that will be rendered; the target is soft, the maximum is hard, and underfill is acceptable.

Reuse `epub.py` and keep internal diagnostics out of reader-facing content. Preserve semantic headings, dates, links, and supported offline assets. Focus verification on `tests/test_morning.py`, `tests/kaagu/test_kaagu.py`, and `tests/test_epub.py`; EPUBCheck is the external publication validator when available.
