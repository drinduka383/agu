from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from ereader_digest.phase2b_prepare import (
    KALLXO_SYNDICATION_FOOTER,
    PreparationError,
    _publication_text,
    prepare_rows,
    write_prepared,
)


SNAPSHOT_ID = "snapshot-test"
CUTOFF = "2026-09-08T07:15:00Z"
WINDOW_START = "2026-09-07T07:15:00Z"


def _row(candidate_id, source_id, title, body, published, **extra):
    return {
        "id": candidate_id,
        "source_id": source_id,
        "source_name": source_id,
        "source_item_id": candidate_id,
        "canonical_url": f"https://example.test/{candidate_id}",
        "title": title,
        "author": None,
        "published_at": published,
        "published_raw": published,
        "published_precision": extra.pop("published_precision", "second"),
        "source_language": extra.pop("source_language", "en"),
        "entry_language": None,
        "categories": ["fixture"],
        "body_kind": extra.pop("body_kind", "summary"),
        "body_html": body,
        "body_sha256": hashlib.sha256(body.encode()).hexdigest(),
        "provenance": {"feed_url": f"https://feeds.test/{source_id}", "feed_sha256": "f" * 64, "entry_index": 0},
        **extra,
    }


def _review_data():
    annotations = {
        "version": 1,
        "snapshot_id": SNAPSHOT_ID,
        "annotations": [
            {
                "story_id": "regional-water-policy",
                "topics": ["world", "water_policy"],
                "primary_family": "world",
                "locations": ["Kosovo"],
                "scope": "local",
                "public_importance": 2,
                "broader_consequences": [],
                "confidence": 2,
                "utility_level": 3,
                "utility_kinds": ["practical"],
                "utility_topics": [],
                "utility_locations": ["Kosovo"],
                "utility_tools": [],
                "context_for": [],
                "needs_review": [],
                "evidence_note": "Both documents describe the same reviewed local water restriction.",
            },
            {
                "story_id": "elife-neural-interface",
                "topics": ["bci", "neuroscience"],
                "primary_family": "engineering",
                "locations": [],
                "scope": "global",
                "public_importance": 1,
                "broader_consequences": [],
                "confidence": 2,
                "utility_level": 2,
                "utility_kinds": ["professional", "intellectual"],
                "utility_topics": ["bci"],
                "utility_locations": [],
                "utility_tools": [],
                "context_for": [],
                "needs_review": ["publication_time"],
                "evidence_note": "The abstract supports the research tags; publication time is date-only.",
            },
        ],
    }
    events = {
        "grouping_policy": "explicit_reviewed_only",
        "version": 1,
        "snapshot_id": SNAPSHOT_ID,
        "events": [
            {
                "id": "regional-water-policy",
                "documents": ["bbc", "global"],
                "representative_document": "global",
                "representative_reason": "The frozen Global Voices document is the more complete approved feed text.",
                "mapping_kind": "reviewed_same_event",
                "mapping_reason": "Two reviewed documents describe the same water restriction.",
            },
            {
                "id": "elife-neural-interface",
                "documents": ["elife"],
                "representative_document": "elife",
                "representative_reason": "Only frozen source document for this research item.",
            },
        ],
    }
    return annotations, events


def _rows():
    long_body = "<p>" + "word " * 221 + "</p>"
    return [
        _row("bbc", "bbc-world", "Water rule", "<p>Short teaser</p>", "2026-09-08T06:00:00Z"),
        _row("global", "global-voices", "Water rule explained", long_body, "2026-09-08T05:00:00Z", body_kind="content"),
        _row(
            "elife", "elife-recent", "Neural interface study", "<p>" + "abstract " * 120 + "</p>",
            "2026-09-08T00:00:00Z", published_precision="date",
            published_interval_end="2026-09-09T00:00:00Z",
            window_membership="date_overlap_uncertain",
        ),
    ]


def test_preparation_preserves_exact_text_costs_and_explicit_representative():
    annotations, events = _review_data()
    result = prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    assert len(result.documents) == 3
    assert len(result.stories) == 2
    assert result.rejections == ()
    assert result.needs_review_count == 1
    assert sum(value.selector_ready for value in result.stories) == 1
    water = next(value for value in result.stories if value.story.id == "regional-water-policy")
    assert water.representative_document_id == "global"
    assert water.event_mapping_kind == "reviewed_same_event"
    assert water.event_mapping_reason == "Two reviewed documents describe the same water restriction."
    assert water.reading_seconds == 61
    assert water.story.title == "Water rule explained"
    assert water.story.published_at.isoformat() == "2026-09-08T05:00:00+00:00"
    assert {item.source_id for item in water.story.source_items} == {"bbc-world", "global-voices"}
    document = next(value for value in result.documents if value.id == "global")
    assert document.publication_text == _rows()[1]["body_html"]
    assert document.usage_constraints == ("feed-full-content", "cc-by-attribution-required")
    elife = next(value for value in result.documents if value.id == "elife")
    assert elife.published_precision == "date"
    assert elife.window_membership == "date_overlap_uncertain"
    elife_story = next(value for value in result.stories if value.story.id == "elife-neural-interface")
    assert elife_story.needs_review == ("publication_time",)
    assert elife_story.automatic_selection_blocks == ("date_interval_crosses_window",)
    assert not elife_story.selector_ready


def test_kallxo_syndication_footer_removal_is_exact_and_bounded():
    title = "Moti për sot"
    canonical_url = "https://kallxo.com/lajm/moti-per-sot-655/"
    body = "<p>" + "fjalë " * 89 + "</p>" + (
        f'<p>The post <a href="{canonical_url}">{title}</a> appeared first on '
        '<a href="https://kallxo.com">Raporto Korrupsionin! KALLXO.com</a>.</p>'
    )
    row = {
        "id": "402bf2d86c3fa88d769a68c6e977d3d621ecc74a865c52903301e57233166646",
        "source_id": "kallxo",
        "canonical_url": canonical_url,
        "title": title,
    }

    cleaned = _publication_text(row, body)

    assert cleaned == "<p>" + "fjalë " * 89 + "</p>"
    assert KALLXO_SYNDICATION_FOOTER.search(cleaned) is None
    assert _publication_text({**row, "id": "unreviewed-document"}, body) == body


def test_prepared_serialization_is_deterministic(tmp_path):
    annotations, events = _review_data()
    first = prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)
    second = prepare_rows(list(reversed(_rows())), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    assert first.prepared_sha256 == second.prepared_sha256
    write_prepared(first, tmp_path / "first")
    write_prepared(second, tmp_path / "second")
    for name in ("documents.jsonl", "stories.jsonl", "rejections.jsonl", "manifest.json"):
        assert (tmp_path / "first" / name).read_bytes() == (tmp_path / "second" / name).read_bytes()


def test_rejects_unusable_body_with_explicit_reason():
    annotations, events = _review_data()
    rows = _rows()
    rows[2]["body_html"] = "<p> </p>"
    rows[2]["body_sha256"] = hashlib.sha256(rows[2]["body_html"].encode()).hexdigest()

    result = prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    assert result.rejections == (
        {"candidate_id": "elife", "reason": "unusable_body"},
        {"candidate_id": "elife-neural-interface", "reason": "story_contains_rejected_document"},
    )
    assert {story.story.id for story in result.stories} == {"regional-water-policy"}


def test_event_map_requires_exact_coverage_and_distinct_sources():
    annotations, events = _review_data()
    events["events"][0]["documents"] = ["bbc"]
    events["events"][0]["representative_document"] = "bbc"
    events["events"][0].pop("mapping_kind")
    events["events"][0].pop("mapping_reason")
    with pytest.raises(PreparationError, match="assign every frozen candidate exactly once"):
        prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    annotations, events = _review_data()
    rows = _rows()
    rows[1]["source_id"] = "bbc-world"
    rows[1]["source_item_id"] = "bbc"
    rows[1]["body_kind"] = "summary"
    with pytest.raises(PreparationError, match="duplicate publisher identity"):
        prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)


def test_review_files_must_match_snapshot_and_context_references():
    annotations, events = _review_data()
    annotations["snapshot_id"] = "other"
    with pytest.raises(PreparationError, match="do not match"):
        prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    annotations, events = _review_data()
    annotations["annotations"][0]["context_for"] = ["missing-story"]
    with pytest.raises(PreparationError, match="unknown context"):
        prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)


def test_date_only_overlap_requires_explicit_review_marker():
    annotations, events = _review_data()
    annotations["annotations"][1]["needs_review"] = []
    with pytest.raises(PreparationError, match="flag date-only publication time"):
        prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)


def test_source_text_mode_and_language_policies_are_enforced():
    annotations, events = _review_data()
    rows = _rows()
    rows[0]["body_kind"] = "content"
    with pytest.raises(PreparationError, match="frozen text policy"):
        prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    rows = _rows()
    rows[0]["source_id"] = "kallxo"
    rows[0]["body_kind"] = "content"
    rows[0]["source_language"] = "en"
    with pytest.raises(PreparationError, match="source-language policy"):
        prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)


def test_body_checksum_precedes_unusable_rejection():
    annotations, events = _review_data()
    rows = _rows()
    rows[2]["body_html"] = "<p> </p>"
    with pytest.raises(PreparationError, match="body checksum mismatch"):
        prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)


def test_timestamps_must_be_timezone_aware():
    annotations, events = _review_data()
    rows = _rows()
    rows[0]["published_at"] = "2026-09-08T06:00:00"
    with pytest.raises(PreparationError, match="must include a timezone"):
        prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)


def test_duplicate_identity_across_stories_is_rejected():
    annotations, events = _review_data()
    rows = _rows()
    rows[2]["canonical_url"] = rows[0]["canonical_url"]
    with pytest.raises(PreparationError, match="duplicate canonical identity"):
        prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)


def test_teaser_and_length_policy_preserves_cost_but_blocks_standard_treatment():
    annotations, events = _review_data()
    events["events"][0]["representative_document"] = "bbc"
    events["events"][0]["representative_reason"] = "Use the teaser to exercise publication suitability."

    result = prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    teaser = next(value for value in result.documents if value.id == "bbc")
    story = next(value for value in result.stories if value.story.id == "regional-water-policy")
    assert teaser.word_count == 2
    assert teaser.reading_seconds == 1
    assert teaser.publication_length_class == "too_short"
    assert not teaser.standard_treatment_eligible
    assert teaser.standard_treatment_reasons == ("feed_teaser_only", "under_100_words")
    assert story.reading_seconds == 1
    assert story.automatic_selection_blocks == ("feed_teaser_only", "under_100_words")
    assert not story.selector_ready


def test_unusually_long_text_is_reported_without_changing_truthful_cost_or_eligibility():
    annotations, events = _review_data()
    rows = _rows()
    rows[1]["body_html"] = "<p>" + "word " * 1001 + "</p>"
    rows[1]["body_sha256"] = hashlib.sha256(rows[1]["body_html"].encode()).hexdigest()

    result = prepare_rows(rows, annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)

    document = next(value for value in result.documents if value.id == "global")
    assert document.word_count == 1001
    assert document.reading_seconds == 273
    assert document.publication_length_class == "unusually_long"
    assert document.standard_treatment_eligible
    assert document.standard_treatment_reasons == ()


def test_date_only_interval_inside_window_is_eligible_without_inventing_precision():
    annotations, events = _review_data()
    annotations["annotations"] = [annotations["annotations"][1]]
    annotations["annotations"][0]["needs_review"] = []
    events["events"] = [events["events"][1]]
    row = _rows()[2]
    row["published_at"] = "2026-09-07T00:00:00Z"
    row["published_raw"] = "2026-09-07"
    row["published_interval_end"] = "2026-09-08T00:00:00Z"
    row["window_membership"] = "date_interval_inside"

    result = prepare_rows(
        [row], annotations, events, SNAPSHOT_ID,
        "2026-09-07T00:00:00Z", "2026-09-08T00:00:00Z",
    )

    document = result.documents[0]
    story = result.stories[0]
    assert document.published_precision == "date"
    assert document.published_interval_end == "2026-09-08T00:00:00Z"
    assert document.window_membership == "date_interval_inside"
    assert story.automatic_selection_blocks == ()
    assert story.selector_ready


def test_multi_document_event_requires_explicit_reviewed_mapping():
    annotations, events = _review_data()
    events["events"][0].pop("mapping_kind")
    events["events"][0].pop("mapping_reason")

    with pytest.raises(PreparationError, match="explicit reviewed same-event mapping"):
        prepare_rows(_rows(), annotations, events, SNAPSHOT_ID, WINDOW_START, CUTOFF)
