from dataclasses import replace
from pathlib import Path

import pytest

from ereader_digest.config import load_reader_profile
from ereader_digest.editorial import merge_stories
from ereader_digest.editorial_demo import load_candidates
from ereader_digest.phase2b_prepare import PreparationResult, PreparedStory
from ereader_digest.phase2b_select import (
    BUDGETS, SelectionError, load_canonical_profiles, render_report, run_selections,
    selector_ready_stories,
)


def _preparation():
    now, candidates = load_candidates(Path("tests/fixtures/editorial-candidates.toml"))
    ready = []
    for story in merge_stories(candidates)[:17]:
        ready.append(PreparedStory(
            story=story,
            primary_family="world",
            document_ids=tuple(item.key for item in story.source_items),
            representative_document_id=story.source_items[0].key,
            representative_reason="test",
            event_mapping_kind="single_document",
            event_mapping_reason=None,
            utility_kinds=(),
            needs_review=(),
            automatic_selection_blocks=(),
            evidence_note="test",
        ))
    blocked = []
    for index in range(31):
        value = ready[index % len(ready)]
        blocked.append(replace(
            value,
            story=replace(value.story, id=f"blocked-{index}"),
            automatic_selection_blocks=("blocked",),
        ))
    return PreparationResult(
        snapshot_id="snapshot", documents=(), stories=tuple(ready + blocked), rejections=(),
        needs_review_count=0, prepared_sha256="prepared",
    ), now


def test_canonical_profiles_are_the_frozen_three():
    profiles = load_canonical_profiles()
    assert tuple(name for name, _ in profiles) == ("primary", "developer", "regional")
    assert profiles[0][1] == load_reader_profile("config/editorial-example.toml")


def test_readiness_gate_requires_exact_frozen_population():
    preparation, _ = _preparation()
    assert len(selector_ready_stories(preparation)) == 17
    with pytest.raises(SelectionError, match="48 frozen Stories"):
        selector_ready_stories(replace(preparation, stories=preparation.stories[:-1]))


def test_readiness_gate_runs_before_selector(monkeypatch):
    preparation, now = _preparation()
    first = replace(preparation.stories[0], automatic_selection_blocks=("blocked",))
    preparation = replace(preparation, stories=(first,) + preparation.stories[1:])
    called = False

    def forbidden(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("selector must not run")

    monkeypatch.setattr("ereader_digest.phase2b_select.select_edition", forbidden)
    with pytest.raises(SelectionError, match="exactly 17 selector-ready"):
        run_selections(preparation, load_canonical_profiles(), now=now)
    assert not called


def test_runs_all_profiles_and_budgets_after_gate():
    preparation, now = _preparation()
    selection = run_selections(preparation, load_canonical_profiles(), now=now)
    assert len(selection.runs) == 9
    assert tuple(run.result.profile.target_reading_minutes for run in selection.runs) == BUDGETS * 3
    assert all(len(run.result.ranking) == 17 for run in selection.runs)
    report = render_report(selection)
    assert report == render_report(selection)
    assert "Deterministic failure analysis" in report
    assert "PHASE_2B_PUBLICATION.md" in report
