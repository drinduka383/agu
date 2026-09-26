"""Isolated Kagi adapter and orchestration for the Ka’agu experiment."""

from .adapter import (
    KagiCorpus,
    canonical_source_url,
    capture_selected_images,
    capture_snapshot,
    image_cache_diagnostic,
    load_snapshot,
    merge_category_duplicates,
    normalize_story,
    stories_needing_images,
)

__all__ = [
    "KagiCorpus",
    "canonical_source_url",
    "capture_selected_images",
    "capture_snapshot",
    "image_cache_diagnostic",
    "load_snapshot",
    "merge_category_duplicates",
    "normalize_story",
    "stories_needing_images",
]
