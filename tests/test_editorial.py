from dataclasses import fields, replace
from datetime import timedelta, timezone
import json
from pathlib import Path
import random
import socket

import pytest

from ereader_digest.config import load_reader_profile
from ereader_digest.editorial import (
    DEPTH_VALUE, MIN_MARGINAL, assess_story, budget_ceiling, marginal_actions,
    merge_stories, rejection_reason, select_edition, validate_profile,
)
from ereader_digest.editorial_demo import load_candidates, main, render_report
from ereader_digest.models import EditionItem, PresentationOption

FIXTURE = Path("tests/fixtures/editorial-candidates.toml")
PROFILE = Path("config/editorial-example.toml")


@pytest.fixture
def experiment():
    now, candidates = load_candidates(FIXTURE)
    return now, candidates, load_reader_profile(PROFILE)


def _selection(result):
    return tuple((item.story.id, item.presentation_depth, item.estimated_reading_seconds)
                 for item in result.items)


def test_profile_and_controlled_selection(experiment):
    now, candidates, profile = experiment
    assert profile.target_reading_minutes == 12 and profile.location == "Kosovo"
    assert profile.interests == {
        "world": 2, "technology": 3, "science": 2, "robotics": 3,
        "prosthetics": 3, "bci": 3, "embedded_systems": 3, "formula_1": 2,
    }
    assert len(candidates) == 22
    result = select_edition(candidates, profile, now=now)
    assert len(result.ranking) == 20 and result.used_seconds == 720
    # Intentional editorial acceptance snapshot, for the human review to challenge.
    assert _selection(result) == (
        ("kosovo-water", "standard", 150),
        ("california-earthquake", "brief", 120),
        ("robotics-grip", "standard", 150),
        ("f1-safety", "brief", 60),
        ("science-battery", "standard", 150),
        ("balkan-rail", "brief", 90),
    )
    rows = {row.story.id: row for row in result.ranking}
    assert rows["favorite-merch"].signals.preferred_source == 1
    assert rows["favorite-merch"].exclusion is not None
    assert rows["california-training"].signals.geography == 0
    assert rows["california-earthquake"].signals.personal_interest == 2  # broad world ancestor
    assert rows["kosovo-water"].signals.reader_utility == 3
    assert rows["robotics-rumor"].exclusion.startswith("insufficient")
    assert rows["future-launch"].exclusion.startswith("future")
    assert rows["old-robotics"].exclusion.startswith("outside")


@pytest.mark.parametrize("level", [0, 4, 10, True, 2.0, "3"])
def test_profile_rejects_invalid_importance(level, tmp_path):
    text = PROFILE.read_text().replace("robotics = 3", f"robotics = {json.dumps(level)}")
    path = tmp_path / "profile.toml"
    path.write_text(text)
    with pytest.raises(ValueError, match="importance"):
        load_reader_profile(path)


@pytest.mark.parametrize("field,value", [
    ("target_reading_minutes", 0), ("target_reading_minutes", True),
    ("location", " "), ("preferred_sources", "one"), ("nearby_regions", [3]),
    ("tools", "developer-tool"), ("tools", [False]),
])
def test_profile_boundary_validation(experiment, field, value):
    with pytest.raises(ValueError):
        validate_profile(replace(experiment[2], **{field: value}))


def test_topic_normalization_and_ambiguous_profile_labels(experiment):
    now, candidates, profile = experiment
    with pytest.raises(ValueError, match="unique"):
        validate_profile(replace(profile, interests={"robotics": 1, " Robotics ": 3}))
    story = next(story for story in candidates if story.id == "robotics-grip")
    normalized = replace(profile, interests={" Robotics ": 3}, location=" kosovo ")
    assert assess_story(story, normalized, now).signals.personal_interest == 3


def test_unknown_profile_keys_are_not_silently_ignored(tmp_path):
    path = tmp_path / "typo.toml"
    path.write_text('location = "Kosovo"\ntarget_reading_minute = 12\n')
    with pytest.raises(ValueError, match="unknown"):
        load_reader_profile(path)


def test_no_source_or_interest_count_limit(experiment):
    now, candidates, profile = experiment
    expanded = replace(profile, preferred_sources=tuple(f"publisher-{n}" for n in range(1000)),
                       interests={**profile.interests, **{f"topic_{n}": 1 for n in range(1000)}})
    validate_profile(expanded)
    assert select_edition(candidates, expanded, now=now).used_seconds <= budget_ceiling(expanded)


def test_public_interest_survives_empty_interests(experiment):
    now, candidates, profile = experiment
    result = select_edition(candidates, replace(profile, interests={}, preferred_sources=()), now=now)
    assert {"california-earthquake", "kosovo-water"} <= {item.story.id for item in result.items}
    assert result.used_seconds <= result.ceiling_seconds


def test_changing_interests_changes_the_edition_without_changing_public_duty(experiment):
    now, candidates, profile = experiment
    changed = replace(profile, interests={"formula_1": 3, "world": 2}, preferred_sources=())
    result = select_edition(candidates, changed, now=now)
    ids = {item.story.id for item in result.items}
    assert {"california-earthquake", "kosovo-water", "f1-safety"} <= ids
    assert "robotics-grip" not in ids


def test_equal_value_ties_choose_stable_id_regardless_of_input_order(experiment):
    now, candidates, profile = experiment
    story = next(story for story in candidates if story.id == "robotics-grip")
    options = (PresentationOption("standard", 600),)
    first = replace(story, id="alpha", options=options)
    second = replace(story, id="beta", options=options,
                     source_items=(replace(story.source_items[0], key="beta-report"),))
    for order in ((first, second), (second, first)):
        result = select_edition(order, profile, now=now)
        assert _selection(result) == (("alpha", "standard", 600),)


def test_location_changes_relevance_without_blocking_global_technology(experiment):
    now, candidates, profile = experiment
    stories = {story.id: story for story in merge_stories(candidates)}
    elsewhere = replace(profile, location="California", nearby_regions=())
    assert assess_story(stories["california-training"], elsewhere, now).signals.geography == 3
    assert assess_story(stories["kosovo-water"], elsewhere, now).public_interest_priority is False
    assert assess_story(stories["balkan-rail"], profile, now).signals.geography == 2
    assert assess_story(stories["tech-security"], profile, now).signals.geography == 0
    assert assess_story(stories["tech-security"], profile, now).exclusion is not None
    assert assess_story(stories["robotics-grip"], elsewhere, now).exclusion is None


def test_duplicate_reports_do_not_multiply_score_or_refresh_event(experiment):
    now, candidates, profile = experiment
    merged = {story.id: story for story in merge_stories(candidates)}
    original = merged["california-earthquake"]
    duplicate = replace(original, source_items=(replace(
        original.source_items[0], key="new-report", source_id="new-source", published_at=now,
    ),))
    result = select_edition((*candidates, duplicate, duplicate), profile, now=now)
    baseline = select_edition(candidates, profile, now=now)
    assert _selection(result) == _selection(baseline)
    row = next(row for row in result.ranking if row.story.id == original.id)
    assert row.story.published_at == original.published_at
    assert len(row.story.source_items) == 3
    assert row.signals == assess_story(original, profile, now).signals


def test_more_interest_tags_and_favorite_reports_do_not_stack(experiment):
    now, candidates, profile = experiment
    story = next(story for story in candidates if story.id == "robotics-grip")
    extra = replace(story, topics=(*story.topics, "bci", "prosthetics"))
    first, more = (assess_story(candidate, profile, now).signals for candidate in (story, extra))
    assert first.score == more.score and first.topic_relevance == more.topic_relevance
    second = replace(story.source_items[0], key="another", source_id="hardware-notes")
    assert assess_story(replace(story, source_items=(*story.source_items, second)), profile, now).signals == assess_story(story, profile, now).signals


def test_conflicting_annotations_and_document_ownership_fail(experiment):
    _, candidates, _ = experiment
    story = candidates[0]
    with pytest.raises(ValueError, match="conflicting annotations"):
        merge_stories((story, replace(story, public_importance=0)))
    with pytest.raises(ValueError, match="multiple candidate"):
        merge_stories((story, replace(story, id="another-event")))


def test_input_permutations_and_timezone_offsets_leave_report_identical(experiment):
    now, candidates, profile = experiment
    expected = render_report(select_edition(candidates, profile, now=now))
    shuffled = list(candidates)
    random.Random(7).shuffle(shuffled)
    assert render_report(select_edition(tuple(shuffled), profile, now=now)) == expected
    offset_now = now.astimezone(timezone(timedelta(hours=2)))
    assert render_report(select_edition(candidates, profile, now=offset_now)) == expected


def test_window_boundaries_and_naive_timestamp_rejection(experiment):
    now, candidates, profile = experiment
    story = candidates[0]
    for age, allowed in [(0, True), (86400, True), (86401, False), (-1, False)]:
        changed = replace(story, source_items=(replace(story.source_items[0], published_at=now - timedelta(seconds=age)),))
        result = select_edition((changed,), profile, now=now)
        assert bool(result.items) is allowed
    with pytest.raises(ValueError, match="timezone-aware"):
        select_edition(candidates, profile, now=now.replace(tzinfo=None))
    invalid = replace(story, source_items=(replace(story.source_items[0], published_at=now.replace(tzinfo=None)),))
    with pytest.raises(ValueError, match="timezone-aware"):
        select_edition((invalid,), profile, now=now)


@pytest.mark.parametrize("seconds", [0, -1, True, 30.5])
def test_invalid_presentation_costs_fail(experiment, seconds):
    now, candidates, profile = experiment
    with pytest.raises(ValueError, match="positive integer"):
        select_edition((replace(candidates[0], options=(PresentationOption("brief", seconds),)),), profile, now=now)


def test_no_padding_and_no_forced_truncation(experiment):
    now, candidates, profile = experiment
    assert not select_edition((), profile, now=now).items
    poor = tuple(story for story in candidates if story.id in {"favorite-merch", "school-sports"})
    assert select_edition(poor, profile, now=now).used_seconds == 0
    long = replace(next(story for story in candidates if story.id == "robotics-grip"),
                   options=(PresentationOption("deep", 900),))
    result = select_edition((long,), profile, now=now)
    assert not result.items and "exceed the target plus bounded tolerance" in render_report(result)


def test_major_event_overload_stays_inside_tolerance_and_is_reported(experiment):
    now, candidates, profile = experiment
    result = select_edition(candidates, replace(profile, target_reading_minutes=2), now=now)
    assert result.used_seconds <= result.ceiling_seconds
    selected = {item.story.id for item in result.items}
    assert len(selected & {"california-earthquake", "kosovo-water"}) == 1
    assert "exceed the target plus bounded tolerance" in render_report(result)


def test_quiet_day_can_include_two_engineering_stories_without_padding(experiment):
    now, candidates, profile = experiment
    quiet = tuple(story for story in candidates if story.id in {"robotics-grip", "prosthetic-feedback"})
    result = select_edition(quiet, profile, now=now)
    assert result.used_seconds < profile.target_reading_minutes * 60
    assert {item.story.id for item in result.items} == {"robotics-grip", "prosthetic-feedback"}
    assert result.used_seconds == 330  # weaker depth upgrades do not justify filling 12 minutes
    assert sum(action.extra_seconds for action in result.trace) == result.used_seconds


@pytest.mark.parametrize("profile_path", [PROFILE, Path("config/editorial-developer.toml"), Path("config/editorial-regional.toml")])
def test_budget_continuity_and_invariants_across_profiles(experiment, profile_path):
    now, candidates, _ = experiment
    profile = load_reader_profile(profile_path)
    results = [select_edition(candidates, replace(profile, target_reading_minutes=minutes), now=now)
               for minutes in (8, 12, 20)]
    for minutes, result in zip((8, 12, 20), results):
        assert result.ceiling_seconds == minutes * 60 + min(60, minutes * 3)
        assert result.used_seconds <= result.ceiling_seconds
        assert len({item.story.id for item in result.items}) == len(result.items)
        chosen = {item.story.id: item for item in result.items}
        assert all(row.exclusion is None for row in result.ranking if row.story.id in chosen)
        assert sum(action.extra_seconds for action in result.trace) == result.used_seconds
        for item in result.items:
            assert PresentationOption(item.presentation_depth, item.estimated_reading_seconds) in item.story.options
    # Observed regression property of this pool, NOT a universal subset constraint.
    for left, right in zip(results, results[1:]):
        old = {item.story.id: item for item in left.items}
        new = {item.story.id: item for item in right.items}
        assert old.keys() <= new.keys()
        assert all(DEPTH_VALUE[new[key].presentation_depth] >= DEPTH_VALUE[item.presentation_depth]
                   for key, item in old.items())


def test_repeated_offline_runner_produces_exact_review_report(experiment, tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("editorial experiment attempted network access")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    output = tmp_path / "debug.md"
    assert main(["--output", str(output)]) == 0
    first = output.read_bytes()
    comparison = (tmp_path / "EDITORIAL_COMPARISON.md").read_bytes()
    assert main(["--output", str(output)]) == 0
    assert output.read_bytes() == first == Path("docs/EDITORIAL_DEBUG.md").read_bytes()
    assert (tmp_path / "EDITORIAL_COMPARISON.md").read_bytes() == comparison == Path("docs/EDITORIAL_COMPARISON.md").read_bytes()
    assert b"22 source reports" in first and b"REJECTED" in first
    # Publication-facing choices have no profile, reasons, scores, or signal fields.
    assert {field.name for field in fields(EditionItem)} == {
        "story", "section", "presentation_depth", "estimated_reading_seconds",
    }
    now, candidates, profile = experiment
    original = tuple(item.body_xhtml for story in candidates for item in story.source_items)
    select_edition(candidates, profile, now=now)
    assert tuple(item.body_xhtml for story in candidates for item in story.source_items) == original


@pytest.mark.parametrize("story_id", ["favorite-merch", "galaxy-photo", "kosovo-festival", "california-training"])
def test_freshness_and_favorites_cannot_buy_admission(experiment, story_id):
    now, candidates, profile = experiment
    story = next(story for story in candidates if story.id == story_id)
    fresh = replace(story, source_items=(replace(story.source_items[0], published_at=now),))
    favored = replace(profile, preferred_sources=(fresh.source_items[0].source_id,))
    row = assess_story(fresh, favored, now)
    assert row.signals.freshness == 2 and row.signals.preferred_source == 1
    assert row.admission == "rejected" and row.exclusion
    assert not select_edition((fresh,), favored, now=now).items


def test_scope_or_drama_without_consequences_is_not_global_priority(experiment):
    now, candidates, profile = experiment
    quake = next(story for story in candidates if story.id == "california-earthquake")
    for scope in ("local", "global"):
        dramatic = replace(quake, scope=scope, broader_consequences=())
        row = assess_story(dramatic, profile, now)
        assert row.signals.public_importance == 3
        assert row.exclusion and not row.public_interest_priority
        # A material wider consequence, not a place name or scope label, changes admission.
        consequential = replace(dramatic, broader_consequences=("widespread_safety",), locations=("Distant place",))
        row = assess_story(consequential, profile, now)
        assert row.admission == "important" and row.public_interest_priority


def test_geographic_utility_generalizes_to_arbitrary_places(experiment):
    now, candidates, profile = experiment
    water = next(story for story in candidates if story.id == "kosovo-water")
    renamed = replace(water, locations=("Home region",), utility_locations=("Home region",))
    local = replace(profile, location=" home REGION ", interests={}, nearby_regions=())
    row = assess_story(renamed, local, now)
    assert row.signals.reader_utility == 3 and row.public_interest_priority
    distant = assess_story(renamed, replace(local, location="Elsewhere"), now)
    assert distant.signals.reader_utility == 0 and distant.exclusion


def test_narrow_topics_outweigh_broad_ancestors_without_tag_stacking(experiment):
    now, candidates, profile = experiment
    robot = next(story for story in candidates if story.id == "robotics-grip")
    broad = assess_story(robot, replace(profile, interests={"technology": 3}), now).signals
    narrow = assess_story(robot, replace(profile, interests={"robotics": 3}), now).signals
    assert (broad.personal_interest, broad.specificity, broad.topic_relevance) == (3, 1, 3)
    assert (narrow.personal_interest, narrow.specificity, narrow.topic_relevance) == (3, 3, 9)
    unknown = replace(robot, topics=("unregistered_topic",), utility_topics=())
    row = assess_story(unknown, replace(profile, interests={"unregistered_topic": 3}), now)
    assert row.signals.specificity == 1 and row.signals.reader_utility == 0
    assert row.exclusion  # unknown labels cannot invent specificity or applicability


def test_topic_relevance_and_reader_utility_are_distinct(experiment):
    now, candidates, profile = experiment
    stories = {story.id: story for story in merge_stories(candidates)}
    robot = stories["robotics-grip"]
    without_utility = replace(robot, utility_topics=())
    original = assess_story(robot, profile, now)
    generic = assess_story(without_utility, profile, now)
    assert original.signals.topic_relevance == generic.signals.topic_relevance == 9
    assert original.signals.reader_utility == 3 and generic.signals.reader_utility == 0
    patch = stories["tech-security"]
    owner = replace(profile, tools=("Developer-Tool",))
    assert assess_story(patch, profile, now).exclusion
    assert assess_story(patch, owner, now).admission == "reader-relevant"
    assert assess_story(patch, owner, now).signals.reader_utility == 3
    assert assess_story(patch, owner, now).signals.topic_relevance == 3


def test_requested_preferences_follow_signals_not_story_ids(experiment):
    now, candidates, profile = experiment
    stories = {story.id: story for story in merge_stories(candidates)}
    patch = assess_story(stories["tech-security"], profile, now)
    for story_id in ("bci-wireless", "f1-safety", "balkan-rail"):
        row = assess_story(stories[story_id], profile, now)
        assert row.exclusion is None and row.signals.reader_utility >= 2
        assert row.signals.score > patch.signals.score
    # Rename IDs and titles; the policy must not branch on the fixture's story names.
    original = merge_stories(candidates)
    id_map = {story.id: f"event-{n:02}" for n, story in enumerate(original)}
    renamed = tuple(replace(story, id=id_map[story.id], title="Anonymous event") for story in original)
    before = select_edition(original, profile, now=now)
    after = select_edition(renamed, profile, now=now)
    assert {id_map[item.story.id] for item in before.items} == {item.story.id for item in after.items}


def test_saturation_is_soft_and_new_dimensions_have_marginal_value(experiment):
    now, candidates, profile = experiment
    stories = {story.id: story for story in merge_stories(candidates)}
    robot = stories["robotics-grip"]
    prosthetic = stories["prosthetic-feedback"]
    bci = assess_story(stories["bci-wireless"], profile, now)
    chosen = {robot.id: EditionItem(robot, "robotics", "standard", 150)}
    first = marginal_actions(bci, {})[0]
    second = marginal_actions(bci, chosen)[0]
    third = marginal_actions(bci, {**chosen, prosthetic.id: EditionItem(prosthetic, "prosthetics", "standard", 180)})[0]
    assert first.value > second.value >= MIN_MARGINAL > third.value
    assert first.saturation_adjustment == 0 > second.saturation_adjustment > third.saturation_adjustment
    sport = marginal_actions(assess_story(stories["f1-safety"], profile, now), chosen)[0]
    assert sport.diversity_adjustment == 30 and sport.saturation_adjustment == 0
    assert sport.value > second.value
    # No topic quota: unusually useful, affordable third coverage can still earn space.
    strong = replace(stories["bci-wireless"], public_importance=3, confidence=3,
                     broader_consequences=("major_science_technology",),
                     options=(PresentationOption("standard", 60),))
    action = marginal_actions(assess_story(strong, profile, now), {
        **chosen, prosthetic.id: EditionItem(prosthetic, "prosthetics", "standard", 180),
    })[0]
    assert action.value >= MIN_MARGINAL
    strong_pool = tuple(replace(story, public_importance=3, confidence=3,
                                broader_consequences=("major_science_technology",),
                                options=(PresentationOption("standard", 60),))
                        for story in (robot, prosthetic, strong))
    assert len(select_edition(strong_pool, profile, now=now).items) == 3


def test_context_only_requires_a_selected_target_and_cannot_bootstrap_cycles(experiment):
    now, candidates, profile = experiment
    robot = next(story for story in candidates if story.id == "robotics-grip")
    context = replace(robot, id="context", title="Useful explanatory context", topics=("background",),
                      public_importance=0, utility_level=2, utility_topics=(),
                      source_items=(replace(robot.source_items[0], key="context-document"),),
                      context_for=(robot.id,), options=(PresentationOption("brief", 60),))
    row = assess_story(context, profile, now)
    assert row.admission == "context-only" and row.exclusion is None
    alone = select_edition((context,), profile, now=now)
    assert not alone.items and "context target was not selected" in rejection_reason(row, alone)
    paired = select_edition((context, robot), profile, now=now)
    assert [item.story.id for item in paired.items] == [robot.id, context.id]
    assert next(action for action in paired.trace if action.story_id == context.id).context_adjustment == 60
    other = replace(context, id="other", context_for=(context.id,),
                    source_items=(replace(context.source_items[0], key="other-document"),))
    cycle = (replace(context, context_for=(other.id,)), other)
    assert not select_edition(cycle, profile, now=now).items


@pytest.mark.parametrize("story_id,seconds,selected", [
    ("robotics-grip", 615, True),  # strong small overrun
    ("robotics-grip", 630, True),  # exact 5% ceiling
    ("robotics-grip", 631, False),
    ("f1-safety", 600, True),
    ("f1-safety", 615, False),  # sufficient within target, insufficient to justify overrun
])
def test_small_overrun_requires_quality_and_respects_ceiling(experiment, story_id, seconds, selected):
    now, candidates, profile = experiment
    story = next(story for story in candidates if story.id == story_id)
    story = replace(story, options=(PresentationOption("standard", seconds),))
    profile = replace(profile, target_reading_minutes=10)
    result = select_edition((story,), profile, now=now)
    assert bool(result.items) is selected
    assert result.used_seconds <= 630
    if story_id == "f1-safety" and seconds > 600:
        assert "overrun would require a stronger" in rejection_reason(result.ranking[0], result)


def test_twenty_minutes_is_a_ceiling_not_a_fill_quota(experiment):
    now, candidates, profile = experiment
    result = select_edition(candidates, replace(profile, target_reading_minutes=20), now=now)
    assert result.used_seconds == 17 * 60
    assert "bci-wireless" in {item.story.id for item in result.items}
    assert "tech-security" not in {item.story.id for item in result.items}
    rejected = [row for row in result.ranking if row.story.id not in {item.story.id for item in result.items}]
    assert all(row.exclusion or "insufficient marginal" in rejection_reason(row, result) for row in rejected)


def test_synthetic_readers_have_distinct_sensible_editions(experiment):
    now, candidates, _ = experiment
    developer = select_edition(candidates, load_reader_profile(Path("config/editorial-developer.toml")), now=now)
    regional = select_edition(candidates, load_reader_profile(Path("config/editorial-regional.toml")), now=now)
    assert {item.story.id for item in developer.items} == {"california-earthquake", "tech-security", "science-battery"}
    assert {item.story.id for item in regional.items} == {"california-earthquake", "balkan-rail", "f1-safety", "science-battery"}
    assert any(item.presentation_depth == "deep" for item in developer.items)
    assert developer.used_seconds == 600 and regional.used_seconds == 540


@pytest.mark.parametrize("changes", [
    {"utility_level": True}, {"utility_level": 4}, {"utility_tools": "tool"},
    {"broader_consequences": ("dramatic_headline",)}, {"context_for": (False,)},
    {"options": (PresentationOption("brief", 60), PresentationOption("standard", 60))},
])
def test_new_annotation_boundaries_are_validated(experiment, changes):
    now, candidates, profile = experiment
    with pytest.raises(ValueError):
        select_edition((replace(candidates[0], **changes),), profile, now=now)
