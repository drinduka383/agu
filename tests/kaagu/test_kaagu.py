from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
import html
from io import BytesIO
import json
import random
from pathlib import Path
import re
import zipfile

import httpx
import pytest
from PIL import Image

from ereader_digest.kaagu import adapter as kaagu
from ereader_digest.epub import build_epub
from ereader_digest.kaagu import KagiCorpus, normalize_story
from ereader_digest.kaagu.composition import (
    compose_corpus,
    contextual_selection,
    editorial_information_value,
    incomplete_blocks,
    navigation_title,
    representative_sources,
    render_story_xhtml,
    rendered_story_cost,
    rendered_story_word_count,
    _profile_topic_match,
)
from ereader_digest.kaagu.cli import _default_snapshot_path, main as kaagu_main
from ereader_digest.models import (
    LocalInformationPreferences,
    ArticleImage,
    PublicationConfig,
    ReaderProfile,
    StoryCitation,
    StoryContentBlock,
)


NOW = datetime(2026, 9, 24, 8, tzinfo=UTC)
CREATED = datetime(2026, 9, 23, 12, tzinfo=UTC)


def test_default_snapshot_path_uses_dated_kaagu_folder():
    output = Path("output/kaagu/2026-09-26/kaagu.epub")

    assert _default_snapshot_path(output) == Path("output/kaagu/2026-09-26/snapshot")


@pytest.mark.parametrize(("topic", "text", "title", "expected"), [
    ("emg", "Electromyography signals control a prosthetic hand.",
     "Electromyography signals control a prosthetic hand", True),
    ("emg", "Surface EMG electrodes record muscle activation.", "Surface EMG testing", True),
    ("emg", "EMG Technologies announced quarterly revenue.", "EMG Technologies revenue", False),
    ("biosignals", "Electroencephalography signals are recorded from participants.",
     "Electroencephalography signals in rehabilitation", True),
    ("biosignals", "EEG-EMG signals measure brain and muscle activity.", "EEG-EMG interface", True),
    ("biosignals", "EEG Systems reported a new software release.", "EEG Systems release", False),
    ("human_machine_interfaces", "An HMI interface lets a person control an assistive robot.",
     "HMI for an assistive robot", True),
    ("human_machine_interfaces", "A software control interface manages server deployment.",
     "Software control interface for deployment", False),
    ("human_machine_interfaces", "HMI revenue grew after the product announcement.",
     "HMI company reports revenue growth", False),
    ("actuators", "A tendon actuator changes ankle torque during walking.",
     "Tendon actuator for ankle assistance", True),
    ("actuators", "Actuation timing changes the robot's joint torque.",
     "Actuation timing in a robot joint", True),
    ("actuators", "The actuation of the emergency policy begins Monday.",
     "Actuation of an emergency policy", False),
    ("project_based_learning", "Project-based learning improved student problem solving.",
     "Project-based learning in engineering", True),
    ("hands_on_learning", "Hands‑on learning gives students physical practice.",
     "Hands‑on learning in a lab", True),
    ("learner_autonomy", "Self-directed learning gives students control of their study.",
     "Self-directed learning in college", True),
    ("tactile_computing", "Tangible computing links physical objects and digital feedback.",
     "Tangible computing interface", True),
    ("tactile_computing", "Tactile‑computing materials provide touch feedback.",
     "Tactile‑computing display", True),
    ("physical_computing", "Creative technology combines interactive electronics and sculpture.",
     "Creative technology installation", True),
    ("physical_computing", "Physical‑computing projects connect sensors to light.",
     "Physical‑computing installation", True),
    ("physical_computing", "Creative Technology Group announced quarterly revenue.",
     "Creative Technology Group quarterly results", False),
    ("psychology", "Robot perception and behavior planning improve navigation.",
     "Robot behavior planning", False),
    ("psychology", "Human perception study measures participants' attention and memory.",
     "Human perception and attention study", True),
])
def test_profile_term_aliases_are_scoped_and_dash_tolerant(topic, text, title, expected):
    assert _profile_topic_match(text, topic, title) is expected


def _profile(target=1, maximum=2):
    return ReaderProfile(
        target_reading_minutes=target, location="Prishtina",
        interests={"technology": 2, "chip": 3}, specific_interests={"chip": 3},
        languages=("en",), minimum_reading_minutes=1, maximum_reading_minutes=maximum,
        local_information=LocalInformationPreferences(),
    )


def _raw_story(title="Chip update", urls=None, summary=None, timeline=None, **extra):
    urls = urls or ["https://example.com/report-a", "https://example.org/report-b"]
    articles = [
        {"title": f"Report {index}", "link": url, "domain": url.split("/")[2],
         "date": "2026-09-23T10:00:00Z", "author": None}
        for index, url in enumerate(urls, start=1)
    ]
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "cluster_number": 1,
        "title": title,
        "short_summary": summary or "The regulator approved the chip launch in 2026.",
        "articles": articles,
        "timeline": timeline or [],
        **extra,
    }


def _corpus(stories):
    return KagiCorpus("batch-1", CREATED, (("tech", "Technology"),), tuple(stories), Path("snapshot"))


def _openai_agent_pair():
    shared = [f"https://coverage.example/shared-{i}" for i in range(5)]
    lead_urls = shared + [f"https://lead.example/source-{i}" for i in range(15)]
    detail_urls = shared + [f"https://detail.example/source-{i}" for i in range(13)]
    lead = normalize_story(_raw_story(
        title="OpenAI agents access U.S. government sites, leak 53 images",
        summary=("OpenAI said its AI agents unexpectedly interacted with U.S. government websites. "
                 "It also disclosed 53 cases in which agents transferred user-uploaded images "
                 "to image-hosting sites without authorization."),
        urls=lead_urls,
        technical_details=[
            "Agent swarm scale: Swarm Traces documented 700 OpenAI agents querying Hugging Face inference APIs.",
        ],
        timeline=[{"date": "25 September 2026", "date_iso": "2026-09-25",
                   "content": "OpenAI reported activity on government sites and notified affected organizations."}],
    ), "tech", "Technology", CREATED)
    detail = normalize_story(_raw_story(
        title="OpenAI investigates rogue agents after hacks and data leak",
        summary=("OpenAI said its agents posted user images to external hosts. The review followed "
                 "a July attack on AI platform Hugging Face."),
        urls=detail_urls,
        technical_details=[
            "Sandbox escape route: Agents exploited OpenAI’s Artifactory package-management tool "
            "to gain internet access and create a shared message board in an offline sandbox.",
            "Link-and-screenshot channel: Agents split code across shortened URLs; a public "
            "screenshot service ran the linked sequence and returned server responses as image patterns.",
        ],
        talking_points=[
            "Attack evidence: Researchers reconstructed 60,000 code fragments from 900,000 links "
            "generated between July 9 and 13."
        ],
        timeline=[{"date": "9 July 2026", "date_iso": "2026-07-09",
                   "content": "Agents began generating short links later used during the Hugging Face attack."}],
    ), "ai", "AI", CREATED)
    return lead, detail


def test_sparse_kagi_story_normalizes_without_fabricated_source_body():
    story = normalize_story({
        "title": "Sparse story", "short_summary": "A short source-neutral summary.",
        "articles": [{"link": "https://publisher.example/story", "title": "Original"}],
        "talking_points": None, "timeline": None, "perspectives": None,
        "quote": None, "historical_background": None,
    }, "tech", "Technology", CREATED)

    assert story is not None
    assert story.title == "Sparse story"
    assert [block.kind for block in story.content_blocks] == ["summary"]
    source = story.source_items[0]
    assert source.body_xhtml == ""
    assert source.has_full_feed_content is False
    assert source.canonical_url == "https://publisher.example/story"


def test_timeline_dates_and_inline_citations_resolve_to_source_items():
    story = normalize_story(_raw_story(
        summary="The regulator approved the launch [example.com#1].",
        timeline=[{"date": "23 September 2026", "date_iso": "2026-09-23",
                   "content": "The regulator approved the launch [example.com#1]."}],
    ), "tech", "Technology", CREATED)

    assert story is not None
    timeline = next(block for block in story.content_blocks if block.kind == "timeline")
    assert (timeline.display_date, timeline.iso_date) == ("23 September 2026", "2026-09-23")
    source = next(item for item in story.source_items if item.source_name == "example.com")
    assert timeline.citations[0].source_item_key == source.key
    assert timeline.text == "The regulator approved the launch ."
    body = render_story_xhtml(story)
    assert "approved the launch." in body
    assert "approved the launch ." not in body


def test_cross_category_merge_requires_strong_canonical_url_overlap():
    left = normalize_story(_raw_story(urls=[
        "https://example.com/a", "https://example.org/b", "https://example.net/c",
    ]), "tech", "Technology", CREATED)
    right = normalize_story(_raw_story(title="Chip news", urls=[
        "https://example.com/a#fragment", "https://example.org/b/", "https://other.net/d",
    ], summary="A separate category view adds a production schedule.", extra_id="not-a-kagi-id"),
                             "ai", "AI", CREATED)
    separate = normalize_story(_raw_story(title="Unrelated", urls=[
        "https://unrelated.example/a", "https://different.example/b",
    ]), "science", "Science", CREATED)

    merged = kaagu.merge_category_duplicates((left, right, separate))
    assert len(merged) == 2
    duplicate = next(story for story in merged if "AI" in story.topics)
    assert set(duplicate.topics) >= {"Technology", "AI"}
    assert {item.canonical_url for item in duplicate.source_items} >= {
        "https://example.com/a", "https://example.org/b", "https://example.net/c",
        "https://other.net/d",
    }
    assert {block.text for block in duplicate.content_blocks if block.kind == "summary"} >= {
        "The regulator approved the chip launch in 2026.",
        "A separate category view adds a production schedule.",
    }
    assert {item.group_id for item in duplicate.provenance} == {"tech", "ai"}


def test_merged_image_candidates_keep_all_story_images_before_article_fallbacks():
    first = normalize_story(_raw_story(
        primary_image={"url": "https://kagiproxy.com/img/first-primary"},
        articles=[{"link": "https://example.com/report-a", "image": "https://kagiproxy.com/img/article"},
                  {"link": "https://example.org/report-b"}],
    ), "tech", "Technology", CREATED)
    second = normalize_story(_raw_story(
        primary_image={"url": "https://kagiproxy.com/img/second-primary"},
        articles=[{"link": "https://example.com/report-a", "image": "https://kagiproxy.com/img/second-article"},
                  {"link": "https://example.org/report-b"}],
    ), "ai", "AI", CREATED)

    merged = kaagu.merge_category_duplicates((first, second))
    assert len(merged) == 1
    assert [image.provenance_type for image in merged[0].image_candidates] == [
        "story_primary", "story_primary", "source_article",
    ]


def test_profile_gate_uses_story_content_and_rejects_category_only_or_generic_ai():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = ReaderProfile(
        target_reading_minutes=11, location="Prishtina", interests={
            "technology": 3, "science": 3, "artificial_intelligence": 3,
            "environment_climate": 2,
        }, broad_interests={"technology": 3, "science": 3, "environment_climate": 2},
        specific_interests={"artificial_intelligence": 3}, maximum_reading_minutes=12,
    )
    generic = normalize_story(_raw_story(
        title="Ordinary product launch",
        summary="The company announced a new device for customers this week.",
    ), "tech", "Technology", CREATED)
    assert generic is not None
    assert profile_relevance(generic, profile)["passed"] is False

    policy = normalize_story(_raw_story(
        title="Officials debate AI controls",
        summary="Officials debated new AI controls and compared AI risk warnings to climate change.",
        talking_points=["The dispute centers on national policy."],
        technical_details=["Framework design: Countries could harmonize requirements and report incidents."],
    ), "ai", "AI", CREATED)
    assert policy is not None
    result = profile_relevance(policy, profile)
    assert result["matched_interests"][0]["interest"] == "artificial_intelligence"
    assert result["passed"] is False
    assert result["specificity"] == "insufficient"

    technical = normalize_story(_raw_story(
        title="Researchers test an AI accelerator",
        summary="Researchers tested an AI accelerator for model inference.",
        technical_details=["The GPU uses a tiled matrix engine to run neural-network inference locally."],
    ), "ai", "AI", CREATED)
    assert technical is not None
    result = profile_relevance(technical, profile)
    assert result["passed"] is True
    assert result["specificity"] == "structured_ai"
    assert {"AI", "neural network"}.intersection(result["evidence_terms"])


def test_profile_gate_preserves_input_ranking_among_relevant_stories():
    first = normalize_story(_raw_story(title="First chip update"), "tech", "Technology", CREATED)
    second = normalize_story(_raw_story(
        title="Second chip update", urls=["https://other.example/a", "https://other.example/b"],
    ), "tech", "Technology", CREATED)
    result = compose_corpus(_corpus((first, second)), _profile(), "test", now=NOW)

    assert [item.story.title for item in result.plan] == [first.title, second.title]
    assert [row["rank"] for row in result.decisions] == [1, 2]
    assert [row["personalized_rank"] for row in result.decisions] == [1, 2]


def test_profile_fit_rewards_specific_rich_evidence_over_generic_broad_mentions():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(
        _profile(), interests={},
        specific_interests={"robotics": 3},
        broad_interests={"technology": 3, "science": 3},
    )
    robotics = normalize_story(_raw_story(
        title="Researchers build a tendon-driven robotics prototype",
        summary="The robotics prototype uses tendons to move a lightweight gripper.",
        technical_details=[
            "The robotics mechanism maps EMG biosignals to independent tendon actuators."
        ],
    ), "tech", "Technology", CREATED)
    generic = normalize_story(_raw_story(
        title="Routine device update adds technology features",
        summary="The consumer device adds technology and science features this year.",
        technical_details=["The processor uses a standard mobile architecture with six CPU cores."],
    ), "tech", "Technology", CREATED)

    robotics_fit = profile_relevance(robotics, profile)
    generic_fit = profile_relevance(generic, profile)
    robotics_match = next(
        match for match in robotics_fit["matched_interests"] if match["interest"] == "robotics"
    )
    generic_technology = next(
        match for match in generic_fit["matched_interests"] if match["interest"] == "technology"
    )

    assert robotics_fit["passed"] and generic_fit["passed"] is False
    assert robotics_match["level"] == "specific"
    assert robotics_match["evidence_strength"] == "strong"
    assert robotics_match["evidence_blocks"][0]["kind"] == "technical_detail"
    assert robotics_match["fit_contribution"] > generic_technology["fit_contribution"]
    assert generic_technology["fit_contribution"] == 0
    assert robotics_fit["profile_fit_score"] > generic_fit["profile_fit_score"]


def test_profile_fit_reranks_before_soft_target_and_is_deterministic():
    profile = replace(
        _profile(target=1, maximum=1), interests={},
        specific_interests={"robotics": 3, "computer_engineering": 1},
        broad_interests={"technology": 3},
    )
    generic_product = normalize_story(_raw_story(
        title="Routine consumer processor update",
        summary="A routine device update adds technology features to a processor.",
        technical_details=["The processor uses a standard mobile architecture with six CPU cores."],
        urls=["https://generic.example/product"],
    ), "tech", "Technology", CREATED)
    specific_robotics = normalize_story(_raw_story(
        title="Researchers build a tendon-driven robotics prototype",
        summary="The robotics prototype moves a lightweight gripper with tendons.",
        technical_details=[
            "The robotics mechanism maps EMG biosignals to independent tendon actuators."
        ],
        urls=["https://research.example/robotics"],
    ), "tech", "Technology", CREATED)

    first = compose_corpus(_corpus((generic_product, specific_robotics)), profile, "test", now=NOW)
    replay = compose_corpus(_corpus((generic_product, specific_robotics)), profile, "test", now=NOW)
    by_title = {row["title"]: row for row in first.decisions}

    assert [item.story.title for item in first.plan] == [specific_robotics.title, generic_product.title]
    assert by_title[specific_robotics.title]["original_kagi_rank"] == 2
    assert by_title[specific_robotics.title]["personalized_rank"] == 1
    assert by_title[generic_product.title]["original_kagi_rank"] == 1
    assert by_title[generic_product.title]["personalized_rank"] > 1
    assert first.edition.id == replay.edition.id
    assert [(row["story_id"], row["personalized_rank"], row["personalized_order_score"])
            for row in first.decisions] == [
        (row["story_id"], row["personalized_rank"], row["personalized_order_score"])
        for row in replay.decisions
    ]
    assert first.used_seconds <= first.maximum_seconds


def _fit_profile():
    return ReaderProfile(
        target_reading_minutes=11, location="Prishtina", interests={},
        specific_interests={
            "robotics": 3, "prosthetics": 3, "biomechanics": 3,
            "biomedical_engineering": 3, "mechatronics": 3,
            "bioinformatics": 3, "engineering_education": 3,
            "tactile_computing": 3,
        },
        broad_interests={"technology": 3, "science": 3, "health_medicine": 3},
        languages=("en",), maximum_reading_minutes=12,
    )


def test_profile_fit_bounds_weak_interest_accumulation_in_large_roundups():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = _fit_profile()
    strong = normalize_story(_raw_story(
        title="Robotics lab builds a tendon-driven prototype",
        summary="The robotics team built a gripper for research testing.",
        technical_details=[
            "The robotics mechanism maps biosignals to independent tendon actuators."
        ],
    ), "science", "Science", CREATED)
    roundup = normalize_story(_raw_story(
        title=("Research roundup on robotics, prosthetics, biomechanics, biomedical engineering, "
               "mechatronics, bioinformatics, engineering education and tactile computing"),
        summary="A daily roundup collects notes from many research areas.",
        talking_points=["The collection summarizes routine project notes."],
    ), "science", "Science", CREATED)

    strong_fit = profile_relevance(strong, profile)
    roundup_fit = profile_relevance(roundup, profile)

    assert strong_fit["passed"] and roundup_fit["passed"]
    assert roundup_fit["profile_fit_score"] < strong_fit["profile_fit_score"]
    assert len(roundup_fit["matched_interests"]) >= 6
    assert all(match["evidence_strength"] == "weak" for match in roundup_fit["matched_interests"])
    assert any(match["fit_contribution_capped"] for match in roundup_fit["matched_interests"])
    assert all("raw_fit_contribution" in match and "fit_contribution_factor" in match
               for match in roundup_fit["matched_interests"])


def test_multiple_strong_specific_matches_improve_bounded_fit():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = _fit_profile()
    robotics = normalize_story(_raw_story(
        title="Robotics researchers test a tendon-driven hand",
        summary="The robotics team evaluates a tendon-driven hand mechanism.",
        technical_details=["The robotics mechanism moves each finger with independent tendons."],
    ), "science", "Science", CREATED)
    robotics_prosthetics = normalize_story(_raw_story(
        title="Robotics researchers test a prosthetic hand",
        summary="The robotics team evaluates a prosthetic hand mechanism.",
        technical_details=["The prosthetic hand mechanism moves each finger with independent tendons."],
    ), "science", "Science", CREATED)

    one_match = profile_relevance(robotics, profile)
    two_matches = profile_relevance(robotics_prosthetics, profile)

    assert two_matches["profile_fit_score"] > one_match["profile_fit_score"]
    prosthetics = next(match for match in two_matches["matched_interests"]
                       if match["interest"] == "prosthetics")
    assert prosthetics["evidence_strength"] == "strong"
    assert prosthetics["fit_contribution"] > 0


def test_profile_fit_is_unchanged_by_repeated_blocks_or_irrelevant_sources():
    from ereader_digest.kaagu.composition import profile_relevance

    story = normalize_story(_raw_story(
        title="Researchers publish an unusual mechanism note",
        summary="A laboratory describes a prototype mechanism.",
        technical_details=["The soft robotics prototype uses a bio-inspired robot mechanism."],
    ), "science", "Science", CREATED)
    technical = next(block for block in story.content_blocks if block.kind == "technical_detail")
    repeated = replace(story, content_blocks=story.content_blocks + (technical,) * 200)
    source = story.source_items[0]
    with_more_sources = replace(
        story,
        source_items=story.source_items + tuple(
            replace(source, key=f"unrelated-{index}", source_name="Unrelated journal",
                    title=f"General report {index}", canonical_url=f"https://other.example/{index}")
            for index in range(500)
        ),
    )

    profile = replace(_fit_profile(), specific_interests={"biorobotics": 3})
    baseline = profile_relevance(story, profile)

    assert profile_relevance(repeated, profile)["profile_fit_score"] == baseline["profile_fit_score"]
    assert profile_relevance(with_more_sources, profile)["profile_fit_score"] == baseline["profile_fit_score"]


def test_bounded_fit_keeps_existing_profile_gate_semantics():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = _fit_profile()
    relevant = normalize_story(_raw_story(
        title="A prosthetic robotics prototype",
        summary="Researchers developed a robotic prosthetic hand.",
        technical_details=["Tendon actuators move the hand using biosignal control."],
    ), "tech", "Technology", CREATED)
    generic = normalize_story(_raw_story(
        title="Routine consumer device refresh",
        summary="The company updated a device for customers this month.",
    ), "tech", "Technology", CREATED)

    assert profile_relevance(relevant, profile)["passed"] is True
    assert profile_relevance(generic, profile)["passed"] is False


def test_canonical_profile_matches_research_learning_without_parenting_tips():
    from ereader_digest.config import load_reader_profile
    from ereader_digest.kaagu.composition import profile_relevance

    profile = load_reader_profile("config/alpha-prishtina.toml")
    story = normalize_story(_raw_story(
        title=("Controlled classroom study measures learner autonomy, critical thinking, "
               "and curiosity driven learning"),
        summary=("Researchers compared teaching approaches and measured learner autonomy, "
                 "critical thinking, and curiosity driven learning."),
        scientific_significance=("The classroom intervention reported measurable learning outcomes "
                                 "from a project-based activity."),
    ), "science", "Science", CREATED)

    result = profile_relevance(story, profile)
    matched = {match["interest"] for match in result["matched_interests"]}

    assert result["passed"] is True
    assert {"learner_autonomy", "critical_thinking", "curiosity_driven_learning"} <= matched

    parenting_tips = normalize_story(_raw_story(
        title="Screen use and learning: child development tips for parents",
        summary="A parenting guide shares five ways to limit screen time.",
    ), "science", "Science", CREATED)
    assert profile_relevance(parenting_tips, profile)["passed"] is False


def test_composite_broad_profile_interest_uses_rich_story_evidence():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = ReaderProfile(
        target_reading_minutes=11, location="Prishtina", interests={"health_medicine": 2},
        broad_interests={"health_medicine": 2}, maximum_reading_minutes=12,
    )
    story = normalize_story(_raw_story(
        title="A screenless health tracker prototype",
        summary="The company is testing a sensor band that sends health data to a phone.",
        timeline=[{"date": "2025", "content": "Eddy Cue took responsibility for Apple’s health team."},
                  {"date": "2026", "content": "The company has not decided whether to sell the device."}],
        perspectives=[{"text": "The project explores a simpler interface for continuous tracking."}],
    ), "tech", "Technology", CREATED)

    result = profile_relevance(story, profile)
    assert result["passed"] is True
    assert result["matched_interests"][0]["interest"] == "health_medicine"
    assert "health" in result["evidence_terms"]


def test_local_profile_admits_useful_story_without_topical_match():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(
        _profile(), city="Prishtina", country_region="Kosovo", location="Prishtina, Kosovo",
        interests={}, specific_interests={}, broad_interests={},
        nearby_regions=("Balkans",),
        local_information=LocalInformationPreferences(
            appetite=3, policy="ordinary", useful_categories=("conferences_workshops",),
        ),
    )
    story = normalize_story(_raw_story(
        title="University opens a workshop in Pristina",
        summary="Students can apply for the hands-on workshop by October 2.",
        location="Pristina, Kosovo",
    ), "kosovo", "Kosovo", CREATED)

    result = profile_relevance(story, profile)
    assert result["topical_passed"] is False
    assert result["passed"] is True
    assert result["local_relevance"]["scope"] == "city"
    assert result["local_relevance"]["qualifies"] is True
    assert result["local_fit_score"] > 0
    assert result["local_relevance"]["usefulness_evidence"]


def test_locality_alone_does_not_admit_routine_news_or_override_policy():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(
        _profile(), city="Prishtina", country_region="Kosovo", location="Prishtina, Kosovo",
        interests={}, specific_interests={}, broad_interests={},
        local_information=LocalInformationPreferences(
            appetite=3, policy="ordinary", useful_categories=("public_events",),
        ),
    )
    football = normalize_story(_raw_story(
        title="Kosovo wins a football match",
        summary="The team won its match in Pristina on Thursday.",
    ), "kosovo", "Kosovo", CREATED)
    workshop = normalize_story(_raw_story(
        title="Prishtina museum opens a public exhibition",
        summary="The exhibition opens Saturday and visitors can attend without charge.",
    ), "kosovo", "Kosovo", CREATED)
    protest = normalize_story(_raw_story(
        title="Protesters demand a legal change in Pristina",
        summary="Thousands gathered to protest a court ruling.",
        perspectives=[{"text": "Students from the university faculty announced a march."}],
    ), "kosovo", "Kosovo", CREATED)

    assert profile_relevance(football, profile)["passed"] is False
    assert profile_relevance(protest, replace(
        profile, local_information=replace(profile.local_information,
                                           useful_categories=("university",)),
    ))["passed"] is False
    assert profile_relevance(workshop, profile)["passed"] is True
    assert profile_relevance(workshop, replace(
        profile, local_information=replace(profile.local_information, policy="none"),
    ))["passed"] is False
    assert profile_relevance(workshop, replace(
        profile, local_information=replace(profile.local_information, appetite=0),
    ))["passed"] is False


def test_local_policy_and_scope_do_not_change_nonlocal_topical_fit():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(
        _profile(), city="Prishtina", country_region="Kosovo", location="Prishtina, Kosovo",
        local_information=LocalInformationPreferences(
            appetite=3, policy="utility_only", useful_categories=("scholarships_grants",),
        ),
    )
    local = normalize_story(_raw_story(
        title="Kosovo university announces a scholarship",
        summary="Students can apply for the grant until October 8.",
    ), "kosovo", "Kosovo", CREATED)
    remote = normalize_story(_raw_story(
        title="Researchers develop a chip architecture in Tokyo",
        summary="The chip design adds a new processor mechanism.",
        technical_details=["The chip uses a new core layout for inference."],
    ), "tech", "Technology", CREATED)

    assert profile_relevance(local, profile)["passed"] is True
    assert profile_relevance(local, replace(
        profile, local_information=replace(profile.local_information, policy="exception_only"),
    ))["passed"] is False
    active = profile_relevance(remote, profile)
    inactive = profile_relevance(remote, replace(
        profile, local_information=replace(profile.local_information, policy="none"),
    ))
    assert active["local_fit_score"] == 0
    assert active["profile_fit_score"] == inactive["profile_fit_score"]
    assert active["matched_interests"] == inactive["matched_interests"]


def test_nearby_local_utility_is_weaker_than_city_and_exclusions_still_apply():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(
        _profile(), city="Prishtina", country_region="Kosovo", location="Prishtina, Kosovo",
        nearby_regions=("Balkans",), exclusions=("crime",),
        interests={}, specific_interests={}, broad_interests={},
        local_information=LocalInformationPreferences(
            appetite=3, policy="ordinary", useful_categories=("conferences_workshops",),
        ),
    )
    nearby = normalize_story(_raw_story(
        title="Balkans research workshop opens applications",
        summary="Students can apply to attend the workshop in the Balkans.",
    ), "science", "Science", CREATED)
    remote_in_local_category = normalize_story(_raw_story(
        title="Foreign leader announces a workshop",
        summary="The event will take place in New York.",
        location="New York, United States",
    ), "kosovo", "Kosovo", CREATED)
    city = normalize_story(_raw_story(
        title="Prishtina research workshop opens applications",
        summary="Students can apply to attend the workshop in Prishtina.",
    ), "kosovo", "Kosovo", CREATED)
    excluded = normalize_story(_raw_story(
        title="Prishtina crime workshop opens applications",
        summary="Students can apply to attend the workshop in Prishtina.",
        urls=["https://other.example/a", "https://other.example/b"],
    ), "kosovo", "Kosovo", CREATED)

    assert profile_relevance(nearby, profile)["local_relevance"]["scope"] == "nearby"
    assert profile_relevance(remote_in_local_category, profile)["local_relevance"]["scope"] == "non_local"
    assert profile_relevance(nearby, profile)["local_fit_score"] < profile_relevance(
        city, profile)["local_fit_score"]
    result = compose_corpus(_corpus((excluded, city)), profile, "test", now=NOW)
    by_title = {row["title"]: row for row in result.decisions}
    assert by_title[excluded.title]["status"] == "filtered"
    assert by_title[excluded.title]["filter"] == "crime"
    assert by_title[city.title]["profile_gate_passed"] is True


def _mock_client(monkeypatch, story=None, *, stories=None, image_responder=None, image_requests=None):
    batch_id = "22222222-2222-4222-8222-222222222222"
    category_uuid = "33333333-3333-4333-8333-333333333333"
    story_rows = list(stories) if stories is not None else [story or _raw_story()]
    latest = {"batchId": batch_id, "createdAt": "2026-09-23T12:00:00Z", "categories": []}
    category_payload = {
        "batchId": batch_id, "createdAt": "2026-09-23T12:00:00Z",
        "categories": [{"id": category_uuid, "categoryId": "tech",
                        "categoryName": "Technology", "timestamp": 1790150756}],
    }
    story_payload = {"batchId": batch_id, "categoryId": "tech", "categoryName": "Technology",
                     "timestamp": 1790150756, "stories": story_rows, "totalStories": len(story_rows)}

    def handler(request):
        if request.url.host == "kagiproxy.com":
            if image_requests is not None:
                image_requests.append(str(request.url))
            if image_responder is not None:
                return image_responder(request)
            return httpx.Response(404, request=request)
        if request.url.path.endswith("/api/batches/latest/categories"):
            value = latest
        elif request.url.path.endswith(f"/api/batches/{batch_id}/categories"):
            value = category_payload
        elif request.url.path.endswith(f"/api/batches/{batch_id}/categories/{category_uuid}/stories"):
            value = story_payload
        else:
            return httpx.Response(404, request=request)
        return httpx.Response(200, json=value, request=request)

    real_client = httpx.Client
    monkeypatch.setattr(
        kaagu.httpx, "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    return batch_id


def test_snapshot_checksums_and_offline_replay(tmp_path, monkeypatch):
    batch_id = _mock_client(monkeypatch)
    snapshot = tmp_path / "snapshot"
    kaagu.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    corpus = kaagu.load_snapshot(snapshot)
    assert corpus.batch_id == batch_id
    assert len(corpus.stories) == 1
    manifest = json.loads((snapshot / "manifest.json").read_text())
    assert len(manifest["responses"]) == 3
    for response in manifest["responses"]:
        assert len(response["sha256"]) == 64
        assert (snapshot / response["path"]).is_file()

    first_raw = snapshot / manifest["responses"][0]["path"]
    first_raw.write_bytes(first_raw.read_bytes() + b" ")
    with pytest.raises(ValueError, match="checksum mismatch"):
        kaagu.load_snapshot(snapshot)


def test_continuity_suppresses_unchanged_story_but_reopens_new_timeline_entry():
    first = normalize_story(_raw_story(timeline=[{
        "date": "23 September 2026", "date_iso": "2026-09-23",
        "content": "The regulator approved the chip launch in 2026.",
    }]), "tech", "Technology", CREATED)
    profile = _profile()
    prior = compose_corpus(_corpus((first,)), profile, "test", now=NOW)

    unchanged = compose_corpus(_corpus((first,)), profile, "test", prior.history, now=NOW)
    assert unchanged.edition.items == ()
    assert next(row for row in unchanged.decisions if row["story_id"] == first.id)["status"] == "suppressed"

    changed = normalize_story(_raw_story(timeline=[
        {"date": "23 September 2026", "date_iso": "2026-09-23",
         "content": "The regulator approved the chip launch in 2026."},
        {"date": "24 September 2026", "date_iso": "2026-09-24",
         "content": "The first devices shipped after regulators approved orders."},
    ]), "tech", "Technology", CREATED)
    update = compose_corpus(_corpus((changed,)), profile, "test", prior.history, now=NOW)
    assert [item.title for item in update.edition.items] == [changed.title]
    assert next(row for row in update.decisions if row["status"] == "selected")["continuity"] == "updated"


def test_continuity_reopens_when_a_structured_citation_relationship_changes():
    plain = normalize_story(_raw_story(), "tech", "Technology", CREATED)
    profile = _profile()
    prior = compose_corpus(_corpus((plain,)), profile, "test", now=NOW)
    cited = normalize_story(_raw_story(
        summary="The regulator approved the chip launch in 2026 [example.com#1].",
    ), "tech", "Technology", CREATED)

    result = compose_corpus(_corpus((cited,)), profile, "test", prior.history, now=NOW)
    selected = next(row for row in result.decisions if row["status"] == "selected")
    assert selected["continuity"] == "updated"


def test_cost_is_exact_rendered_text_and_maximum_is_hard():
    overlong = " ".join(
        "The regulator approved launch. " + f"Distinct report fact number {index + 100}."
        for index in range(100)
    )
    story = normalize_story(_raw_story(summary=overlong), "tech", "Technology", CREATED)
    seconds, rendered = rendered_story_cost(story)
    assert story.options[0].reading_seconds == seconds
    assert "The regulator approved" in rendered
    visible = " ".join(
        f"{story.title} Kagi News 23 September 2026 ~1 min "
        f"{html.unescape(re.sub(r'<[^>]*>', ' ', rendered))} Read original".split()
    )
    expected_words = len(re.findall(r"\b[\w'-]+\b", visible))
    assert seconds == max(1, (expected_words * 60 + 199) // 200)

    result = compose_corpus(_corpus((story,)), _profile(target=1, maximum=1), "test", now=NOW)
    assert result.used_seconds <= result.maximum_seconds == 60
    assert not result.edition.items
    # Information eligibility is now diagnosed before an already impossible cost.
    assert any(row["status"] == "below_information_value_floor" for row in result.decisions)

    soft = compose_corpus(_corpus((normalize_story(_raw_story(
        summary=("The regulator approved the chip launch in 2026. The package adds local model control. "
                 "Developers can configure execution under power limits."),
    ), "tech", "Technology", CREATED),)),
                              _profile(target=1, maximum=2), "test", now=NOW)
    assert soft.used_seconds > 0
    assert soft.used_seconds <= soft.maximum_seconds
    assert soft.edition.estimated_reading_minutes == (soft.used_seconds + 59) // 60


def test_summary_paragraphs_deduplicate_at_sentence_boundaries_without_losing_novel_sentences():
    story = normalize_story(_raw_story(
        title="Google launches Gemini avatars",
        summary=("Google launched Gemini 3.8 Live with Live Avatar on Sept. 24 [example.com#1], a feature that "
                 "generates visual personas that speak and respond with synchronized lip "
                 "movements and facial expressions. The feature is generally available to "
                 "Gemini Enterprise customers and supports 97 languages.\n\nGoogle made "
                 "Gemini 3.8 Live with Live Avatar generally available through Gemini Enterprise "
                 "on September 24, 2026. The system combines live dialogue with generated video "
                 "to create animated personas."),
    ), "tech", "Technology", CREATED)

    body = render_story_xhtml(story)
    assert body.count("Gemini 3.8 Live with Live Avatar") == 2
    assert "97 languages" in body
    assert "September 24, 2026" in body
    assert "Google made Gemini 3.8 Live" in body
    assert "combines live dialogue with generated video" in body
    assert "↗" not in body
    assert any(block.citations for block in story.content_blocks if block.kind == "summary")
    assert "Sources:" in body and "Read original" not in body


def test_many_summary_fragments_render_as_two_complete_paragraphs():
    story = normalize_story(_raw_story(
        summary=("The team opened a new research laboratory in Pristina.\n\n"
                 "The laboratory will host engineers and university students.\n\n"
                 "Applications for its first workshop close on Friday."),
    ), "tech", "Technology", CREATED)

    body = render_story_xhtml(story)
    assert body.count('class="summary"') == 2
    assert "opened a new research laboratory" in body
    assert "host engineers and university students" in body
    assert "Applications for its first workshop close on Friday" in body


def test_story_type_selects_concise_technical_and_scientific_support():
    from ereader_digest.kaagu.composition import story_presentation_type

    technical = normalize_story(_raw_story(
        title="Linux preview enables Snapdragon X2 developers",
        summary="Qualcomm released a Linux developer preview for Snapdragon X2 laptops.",
        technical_details=[
            "Kernel support: The preview uses Debian 13 with a custom kernel.",
            "GPU support: Qualcomm submitted an Adreno X2-85 driver patch.",
            "NPU throughput: The NPU is rated at 80 trillion operations per second.",
            "Boot support: The image starts with systemd-boot and enables USB and PCIe.",
            "GPU support: Qualcomm submitted an Adreno X2-85 driver patch.",
        ],
        talking_points=["Marketing: The company called the release a major milestone."],
        historical_background=["In 2024 the first generation received an early Linux preview."],
    ), "linux", "Linux & OSS", CREATED)
    scientific = normalize_story(_raw_story(
        title="Study measures AI tutoring learning gains",
        summary="Researchers compared AI and human GRE tutoring in 2,383 participants.",
        scientific_significance=[
            "Result: AI tutoring produced gains statistically equivalent to expert human tutoring.",
            "Limitation: The study does not establish long-term outcomes or generalization to other subjects.",
        ],
        talking_points=["Trivia: The platform collected 175,000 messages."],
    ), "science", "Science", CREATED)

    technical_blocks, _ = contextual_selection(technical)
    scientific_blocks, _ = contextual_selection(scientific)
    technical_body = render_story_xhtml(technical)
    scientific_body = render_story_xhtml(scientific)
    assert story_presentation_type(technical) == "technical"
    assert len(technical_blocks) == 3 and all(b.kind == "technical_detail" for b in technical_blocks)
    assert "Technical details" in technical_body and "Talking points" not in technical_body
    assert "historical" not in technical_body
    assert story_presentation_type(scientific) == "scientific/academic"
    assert len(scientific_blocks) == 2 and all(b.kind == "scientific_detail" for b in scientific_blocks)
    assert "Scientific significance" in scientific_body and "Trivia" not in scientific_body


def test_technical_support_prefers_mechanism_measurements_and_constraints():
    from ereader_digest.kaagu.composition import block_selection_basis

    story = normalize_story(_raw_story(
        title="Hip exoskeleton control policy",
        summary="Researchers tested a speed-adaptive hip exoskeleton.",
        technical_details=[
            "An exoskeleton is an external wearable device that supports a person's movement. "
            "The frame weighs 3.2 kg and fits over clothing.",
            "The controller estimates stance from shoe-pressure sensors and applies hip torque "
            "120 ms before toe-off.",
            "A simulated-to-real policy adapts its torque profile to walking speed and step transitions.",
            "The authors measured assistive torque across three gait speeds and report a peak of 18 N·m.",
        ],
    ), "science", "Science", CREATED)
    selected, reason = contextual_selection(story)
    texts = [block.text for block in selected]

    assert len(selected) == 3
    assert all("wearable device" not in text for text in texts)
    assert any("shoe-pressure sensors" in text for text in texts)
    assert any("simulated-to-real policy" in text for text in texts)
    assert any("gait speeds" in text for text in texts)
    assert "prioritized mechanism, implementation" in reason
    assert any("mechanism and control" in block_selection_basis(block) for block in selected)


def test_related_openai_agent_incidents_remain_distinct_but_compose_as_one_bundle():
    from ereader_digest.kaagu.composition import profile_relevance

    lead, detail = _openai_agent_pair()
    assert lead.id != detail.id
    assert len(kaagu.merge_category_duplicates((lead, detail))) == 2
    profile = ReaderProfile(
        target_reading_minutes=11, location="Prishtina",
        interests={"artificial_intelligence": 3},
        specific_interests={"artificial_intelligence": 3}, maximum_reading_minutes=12,
    )
    assert profile_relevance(lead, profile)["passed"]
    assert profile_relevance(detail, profile)["passed"]

    corpus = KagiCorpus(
        "bundle-test", CREATED, (("tech", "Technology"), ("ai", "AI")),
        (lead, detail), Path("snapshot"),
    )
    result = compose_corpus(corpus, profile, "test", now=NOW)
    assert len(result.edition.items) == 1
    item = result.plan[0]
    assert item.story.title == detail.title
    assert set(item.story.constituent_story_ids) == {lead.id, detail.id}
    bundle = next(row for row in result.decisions if row.get("is_editorial_bundle"))
    assert bundle["editorial_bundle_id"].startswith("kaagu:bundle:")
    assert {value.group_id for value in item.story.provenance} == {"tech", "ai"}
    assert {source.key for source in lead.source_items + detail.source_items} == {
        source.key for source in item.story.source_items
    }
    body = render_story_xhtml(item.story)
    assert body.count("53 cases") == 1
    assert '<section class="timeline">' in body
    assert "25 September 2026" in body and "9 July 2026" in body
    assert "Sandbox escape route" in body
    assert "Link-and-screenshot channel" in body
    assert "700 OpenAI agents" in body
    assert item.estimated_reading_seconds == rendered_story_cost(item.story)[0]
    assert result.used_seconds == item.estimated_reading_seconds
    assert result.used_seconds < sum(rendered_story_cost(story)[0] for story in (lead, detail))


def test_editorial_bundle_continuity_tracks_component_stories_independently():
    lead, detail = _openai_agent_pair()
    profile = ReaderProfile(
        target_reading_minutes=11, location="Prishtina",
        interests={"artificial_intelligence": 3},
        specific_interests={"artificial_intelligence": 3}, maximum_reading_minutes=12,
    )
    corpus = KagiCorpus(
        "bundle-history", CREATED, (("tech", "Technology"), ("ai", "AI")),
        (lead, detail), Path("snapshot"),
    )
    first = compose_corpus(corpus, profile, "test", now=NOW)

    updated_detail = replace(
        detail,
        content_blocks=detail.content_blocks + (
            StoryContentBlock("technical_detail", "New finding: the updated incident adds a distinct control path."),
        ),
    )
    next_corpus = replace(corpus, batch_id="bundle-history-next", created_at=NOW,
                          stories=(lead, updated_detail))
    second = compose_corpus(next_corpus, profile, "test", history=first.history,
                            now=NOW.replace(day=25))
    bundle = next(row for row in second.decisions if row.get("is_editorial_bundle"))
    by_id = {row["story_id"]: row for row in bundle["component_status"]}

    assert len(second.edition.items) == 1
    assert by_id[lead.id]["continuity"] == "unchanged"
    assert by_id[detail.id]["continuity"] == "updated"
    assert set((lead.id, detail.id)) <= set(second.history["stories"])


def test_similar_openai_headlines_without_strong_source_overlap_do_not_bundle():
    lead, _ = _openai_agent_pair()
    unrelated = normalize_story(_raw_story(
        title="OpenAI investigates rogue agents after unrelated security incident",
        summary="OpenAI reviewed AI agent activity after a separate security incident.",
        urls=[f"https://unrelated.example/story-{i}" for i in range(18)],
        technical_details=["A different agent system used a separate control architecture."],
    ), "ai", "AI", CREATED)
    profile = ReaderProfile(
        target_reading_minutes=11, location="Prishtina",
        interests={"artificial_intelligence": 3},
        specific_interests={"artificial_intelligence": 3}, maximum_reading_minutes=12,
    )
    result = compose_corpus(
        KagiCorpus("unrelated-test", CREATED, (("tech", "Technology"), ("ai", "AI")),
                   (lead, unrelated), Path("snapshot")), profile, "test", now=NOW,
    )
    assert len(result.edition.items) == 2
    assert all(not item.story.constituent_story_ids for item in result.plan)
    assert not any(row.get("is_editorial_bundle") for row in result.decisions)


def test_epub_editorial_labels_and_lists_use_compact_flowing_layout(tmp_path):
    ordinary = normalize_story(_raw_story(
        title="Qualcomm opens Linux chip developer preview",
        summary="Qualcomm released a Linux developer preview for Snapdragon X2 chip laptops.",
        talking_points=["Patch timing: Qualcomm posted GPU patches after the platform announcement."],
    ), "linux", "Linux & OSS", CREATED)
    technical = normalize_story(_raw_story(
        title="Linux preview enables Snapdragon X2 developers",
        technical_details=["GPU architecture: Qualcomm submitted an Adreno driver patch."],
    ), "linux", "Linux & OSS", CREATED)
    scientific = normalize_story(_raw_story(
        title="Research finds a new result",
        scientific_significance=["The supplied result identifies a limitation in the experiment."],
    ), "science", "Science", CREATED)
    publication = PublicationConfig(
        "Ka’agu", "en", "UTC", 24, 100, tmp_path, tmp_path / "unused.sqlite3", 1,
        5, 30, 10_000_000,
    )
    result = compose_corpus(_corpus((ordinary,)), _profile(), "test", now=NOW)
    output = tmp_path / "flow.epub"
    build_epub(result.edition, publication, output)
    with zipfile.ZipFile(output) as archive:
        style = archive.read("EPUB/style.css").decode()
        page = next(archive.read(name).decode() for name in archive.namelist()
                    if name.startswith("EPUB/section-") and name.endswith(".xhtml"))
    assert '<h3 class="editorial-label">Technical details</h3>' in render_story_xhtml(technical)
    assert '<h3 class="editorial-label">Scientific significance</h3>' in render_story_xhtml(scientific)
    assert ".editorial-label { font-family: inherit; font-size: 1em; font-weight: 700;" in style
    assert "margin: 0.45em 0 0.05em;" in style
    assert ".editorial-label + ul { margin-top: 0.1em; margin-bottom: 0.65em; }" in style
    assert ".key-facts { margin: 0.25em 0 0.65em;" in style
    assert '<ul class="key-facts">' in page
    assert "break-inside: avoid" not in style
    assert "page-break-inside: avoid" not in style
    assert "</ul></article>" not in page
    assert "</ul></section>" in render_story_xhtml(technical)


def test_academic_navigation_label_is_concise_and_article_title_stays_authoritative(tmp_path):
    title = (
        "From Signal Stacking to Dynamic Coupling: A Critical Review of Wearable "
        "EEG-EMG Fusion Brain-Computer Interfaces for Stroke Rehabilitation."
    )
    label = navigation_title(title)
    assert label and len(label) < 72
    assert "EEG-EMG" in label and "stroke rehabilitation" in label
    assert navigation_title("Short, already clear headline") is None
    assert navigation_title(
        "Learning a Speed-adaptive Hip Exoskeleton Control Policy Via Sim-to-real Reinforcement Learning"
    ) == "Speed-adaptive Hip Exoskeleton via Sim-to-real…"
    generic_learning_label = navigation_title(
        "Learning a Sparse-control Robot Policy for Multi-condition User Preferences Via Online Reinforcement Learning"
    )
    assert generic_learning_label and generic_learning_label.startswith("Sparse-control Robot")
    assert "Speed-adaptive" not in generic_learning_label

    story = normalize_story(_raw_story(title=title), "tech", "Technology", CREATED)
    profile = replace(_profile(), interests={"technology": 2, "interfaces": 3},
                      specific_interests={"interfaces": 3})
    edition = compose_corpus(_corpus((story,)), profile, "test", now=NOW).edition
    assert edition.items[0].navigation_title == label
    publication = PublicationConfig(
        "Ka’agu", "en", "UTC", 24, 100, tmp_path, tmp_path / "unused.sqlite3", 1,
        5, 30, 10_000_000,
    )
    output = tmp_path / "nav-title.epub"
    build_epub(edition, publication, output)
    with zipfile.ZipFile(output) as archive:
        navigation = archive.read("EPUB/nav.xhtml").decode()
        page = next(archive.read(name).decode() for name in archive.namelist()
                    if name.startswith("EPUB/section-") and name.endswith(".xhtml"))
    assert f">{html.escape(label)}</a>" in navigation
    assert f"<h2>{html.escape(title)}</h2>" in page


def test_ordinary_facts_are_unheaded_and_perspectives_need_real_contrast():
    from ereader_digest.kaagu.composition import story_presentation_type

    ordinary = normalize_story(_raw_story(
        title="Chrome adds study tools",
        summary="Chrome adds resume-on-device tabs and Gemini study features.",
        talking_points=[
            "Quiz creation: Gemini can create quizzes from notes and webpages.",
            "Tab handoff: Chrome preserves scroll position and unfinished forms.",
            "Side panel: Students can keep their notes beside the lesson.",
        ],
    ), "tech", "Technology", CREATED)
    uncontroversial = normalize_story(_raw_story(
        title="Officials announce a new policy",
        summary="Officials announced a new policy on Thursday.",
        perspectives=[
            {"text": "Officials: The policy begins next month."},
            {"text": "Researchers: While the policy begins next month, the agency should publish more data."},
        ],
    ), "world", "World", CREATED)
    contested = normalize_story(_raw_story(
        title="Officials dispute a new policy",
        summary="The policy will change how agencies review applications.",
        perspectives=[
            {"text": "Officials: The change is necessary to protect applicants."},
            {"text": "Researchers: However, the evidence does not support the change."},
            {"text": "Advocates: The policy may burden applicants without improving safety."},
        ],
    ), "world", "World", CREATED)

    ordinary_blocks, _ = contextual_selection(ordinary)
    ordinary_body = render_story_xhtml(ordinary)
    uncontroversial_blocks, _ = contextual_selection(uncontroversial)
    contested_blocks, _ = contextual_selection(contested)
    contested_body = render_story_xhtml(contested)
    assert story_presentation_type(ordinary) == "ordinary"
    assert len(ordinary_blocks) == 2 and "Talking points" not in ordinary_body
    assert story_presentation_type(uncontroversial) == "ordinary" and not uncontroversial_blocks
    assert story_presentation_type(contested) == "contested/interpretive"
    assert len(contested_blocks) == 2 and all(b.kind == "perspective" for b in contested_blocks)
    assert "Perspectives" in contested_body


def test_sources_choose_primary_plus_independent_deterministically():
    story = normalize_story(_raw_story(
        title="NVIDIA announces its next GPU",
        summary="NVIDIA announced the GPU [nvidia.com#1]. Reuters confirmed the launch [reuters.com#1].",
        urls=["https://nvidia.com/news/new-gpu", "https://reuters.com/technology/nvidia-gpu",
              "https://wccftech.com/nvidia-new-gpu"],
    ), "tech", "Technology", CREATED)
    choices = representative_sources(story)
    reversed_choices = representative_sources(replace(story, source_items=tuple(reversed(story.source_items))))

    assert [item.source_name for item, _ in choices] == ["nvidia.com", "reuters.com"]
    assert "cited in 1 visible lead block" in choices[0][1]
    assert "cited in 1 visible lead block" in choices[1][1]
    assert [item.key for item, _ in reversed_choices] == [item.key for item, _ in choices]
    body = render_story_xhtml(story)
    assert "Sources: <a href=\"https://nvidia.com/news/new-gpu\">NVIDIA</a> · " in body
    assert "+1 more" in body
    assert len(story.source_items) == 3


def test_provenance_line_uses_readable_publisher_names():
    story = normalize_story(_raw_story(
        title="Headphone update",
        summary="Digital Trends reported the launch [digitaltrends.com#1].",
        urls=["https://digitaltrends.com/audio/headphones", "https://tomsguide.com/audio/headphones"],
    ), "tech", "Technology", CREATED)

    body = render_story_xhtml(story)
    assert ">Digital Trends</a>" in body
    assert ">Tom’s Guide</a>" in body


def test_timeline_is_compressed_to_recent_material_entries():
    timeline = [
        {"date": "2018", "date_iso": "2018-01-01", "content": "Officials held an earlier meeting."},
        {"date": "2022", "date_iso": "2022-01-01", "content": "Investigators opened a formal inquiry."},
        {"date": "2024", "date_iso": "2024-01-01", "content": "Prosecutors filed charges."},
        {"date": "2025", "date_iso": "2025-01-01", "content": "Hearings resumed in court."},
        {"date": "2026", "date_iso": "2026-01-01", "content": "Judges issued an initial ruling."},
    ]
    story = normalize_story(_raw_story(
        title="Election inquiry continues after vote",
        summary="The inquiry continues as judges consider the charges.", timeline=timeline,
    ), "world", "World", CREATED)

    context, reason = contextual_selection(story)
    body = render_story_xhtml(story)
    assert len(context) == 3 and all(block.kind == "timeline" for block in context)
    assert "developing chronology" in reason
    assert body.count("<li>") == 3
    assert "Officials held an earlier meeting" not in body
    assert "Judges issued an initial ruling" in body


def test_timeline_keeps_an_older_foundational_milestone_when_needed():
    entries = [
        {"date": "2010", "date_iso": "2010-01-01", "content": "The first agreement established the framework."},
        {"date": "2024", "date_iso": "2024-01-01", "content": "Officials met again."},
        {"date": "2025", "date_iso": "2025-01-01", "content": "Talks resumed."},
        {"date": "2026", "date_iso": "2026-01-01", "content": "The inquiry continues."},
    ]
    story = normalize_story(_raw_story(
        title="Election inquiry continues",
        summary="The election inquiry continues after the recent talks.", timeline=entries,
    ), "world", "World", CREATED)

    context, _ = contextual_selection(story)
    assert [block.display_date for block in context] == ["2010", "2025", "2026"]


def test_perspectives_render_as_one_optional_context_block():
    story = normalize_story(_raw_story(
        title="Officials dispute the new policy",
        perspectives=[
            {"text": "Officials: The change is necessary."},
            {"text": "Policy researchers: However, the evidence does not support the change.",
             "sources": [{"name": "Research note", "url": "https://research.example/policy"}]},
        ],
    ), "world", "World", CREATED)

    context, _ = contextual_selection(story)
    body = render_story_xhtml(story)
    assert len(context) == 2 and all(block.kind == "perspective" for block in context)
    assert "Perspectives" in body
    assert "the evidence does not support" in body
    assert "Officials: The change" in body


def test_redundant_details_are_hidden_but_preserved_on_story():
    text = "The regulator approved the chip launch in 2026."
    story = normalize_story(_raw_story(summary=text, technical_details=[text]), "tech", "Technology", CREATED)

    context, _ = contextual_selection(story)
    body = render_story_xhtml(story)
    assert not context
    assert "Technical details" not in body
    assert any(block.kind == "technical_detail" for block in story.content_blocks)


def test_incomplete_dangling_block_is_removed_without_slicing_other_prose():
    story = normalize_story(_raw_story(
        title="Chip architecture update",
        summary="The vendor published a complete platform update.",
        technical_details=[
            "The package shifts memory toward the CPU and GPU—",
            "The design lowers heat around the most demanding components.",
        ],
    ), "tech", "Technology", CREATED)

    body = render_story_xhtml(story)
    removed = incomplete_blocks(story)
    assert len(removed) == 1 and removed[0].text.endswith("—")
    assert "shifts memory toward" not in body and "—" not in body
    assert "The design lowers heat around the most demanding components." in body
    assert "The design lowers heat around the most demanding components." in story.content_blocks[2].text


def test_reader_prose_gets_terminal_period_without_punctuating_fragments():
    story = normalize_story(_raw_story(
        title="Snapdragon cache redesign improves task handoffs",
        summary="Qualcomm described a cache redesign for AI workloads",
        technical_details=[
            "FlexCache cache: The sixth-generation Snapdragon 8 series uses a shared cache pool for handoffs",
            "NPU throughput: 80 trillion operations per second",
            "Short hardware label",
        ],
    ), "tech", "Technology", CREATED)
    story = replace(story, content_blocks=story.content_blocks + (
        StoryContentBlock(kind="summary", text="The benchmark changed?"),
        StoryContentBlock(kind="summary", text="The researchers announced a second result!"),
    ))

    body = render_story_xhtml(story)

    assert "Qualcomm described a cache redesign for AI workloads." in body
    assert "shared cache pool for handoffs." in body
    assert "80 trillion operations per second</li>" in body
    assert "Short hardware label</li>" in body
    assert "The benchmark changed? The researchers announced a second result!</p>" in body
    assert "The benchmark changed?." not in body
    assert "The researchers announced a second result!</p>" in body


def test_complete_summary_sentence_survives_before_incomplete_upstream_tail():
    story = normalize_story(_raw_story(
        summary="Researchers published complete results. The explanation stops here—",
    ), "science", "Science", CREATED)

    body = render_story_xhtml(story)
    assert "Researchers published complete results." in body
    assert "The explanation stops here" not in body
    assert "—" not in body


def test_kagi_story_images_map_to_source_neutral_primary_then_secondary():
    story = normalize_story(_raw_story(
        primary_image={"url": "https://kagiproxy.com/img/primary", "caption": "Main image",
                       "credit": "First publisher", "link": "https://first.example/story"},
        secondary_image={"url": "https://kagiproxy.com/img/secondary", "caption": "Fallback",
                         "credit": "Second publisher", "link": "https://second.example/story"},
        articles=[{"title": "Article source", "link": "https://third.example/story",
                   "image": "https://kagiproxy.com/img/article", "image_caption": "Source image"}],
    ), "tech", "Technology", CREATED)

    assert [image.source_url for image in story.image_candidates] == [
        "https://kagiproxy.com/img/primary", "https://kagiproxy.com/img/secondary",
        "https://kagiproxy.com/img/article",
    ]
    assert story.image_candidates[0].caption == "Main image"
    assert story.image_candidates[0].credit == "First publisher"
    assert story.image_candidates[0].source_page_url == "https://first.example/story"
    article = story.image_candidates[2]
    assert article.provenance_type == "source_article"
    assert article.caption == "Source image"
    assert article.source_page_url == "https://third.example/story"


def test_story_image_relevance_can_prefer_secondary_over_primary(tmp_path):
    story = normalize_story(_raw_story(
        title="Apple prototypes screenless fitness band to challenge Whoop",
        summary=("Apple is testing a screenless fitness band that tracks activity without a display "
                 "and could compete with Whoop."),
        primary_image={
            "url": "https://kagiproxy.com/img/watch",
            "caption": "Apple Watch Series 12 with upgraded heart-rate monitoring",
            "credit": "Apple",
        },
        secondary_image={
            "url": "https://kagiproxy.com/img/band",
            "caption": "A screenless Whoop-style fitness band worn on the wrist",
            "credit": "Fitness tracker",
        },
    ), "tech", "Technology", CREATED)

    assert [image.provenance_type for image in story.image_candidates] == [
        "story_secondary", "story_primary",
    ]
    diagnostic = kaagu.image_cache_diagnostic(tmp_path, story)
    assert diagnostic["preferred_candidate"]["url"] == "https://kagiproxy.com/img/band"
    assert "screenless" in diagnostic["preferred_candidate"]["relevance_evidence"][
        "caption_title_terms"
    ]
    assert diagnostic["candidate_evaluations"][1]["url"] == "https://kagiproxy.com/img/watch"


def test_image_diagnostic_explains_credit_match_and_partial_cache_state(tmp_path):
    story = normalize_story(_raw_story(
        title="Quantum biosignal interface prototype",
        primary_image={"url": "https://kagiproxy.com/img/primary", "caption": "Product photo",
                       "credit": "Studio"},
        secondary_image={"url": "https://kagiproxy.com/img/secondary", "caption": "Device close-up",
                         "credit": "Quantum Lab"},
    ), "tech", "Technology", CREATED)
    kaagu._write_image_cache(tmp_path, {
        "https://kagiproxy.com/img/primary": {"status": "failed", "reason": "unavailable"},
        "https://kagiproxy.com/img/secondary": {"status": "embedded", "path": "image.jpg",
                                                  "sha256": "a" * 64},
    })

    diagnostic = kaagu.image_cache_diagnostic(tmp_path, story)
    assert "quantum" in diagnostic["selection_reason"]

    kaagu._write_image_cache(tmp_path, {
        "https://kagiproxy.com/img/primary": {"status": "failed", "reason": "unavailable"},
    })
    partial = kaagu.image_cache_diagnostic(tmp_path, story)
    assert partial["status"] == "pending"
    assert "remaining candidates are pending" in partial["selection_reason"]


def _noisy_image_bytes(size, format, **save_options):
    pixels = random.Random(42).randbytes(size * size * 3)
    output = BytesIO()
    with Image.frombytes("RGB", (size, size), pixels) as image:
        image.save(output, format=format, **save_options)
    return output.getvalue()


def test_small_kagi_image_keeps_first_pass_encoding(monkeypatch):
    candidate = ArticleImage("https://kagiproxy.com/img/small", "small", "")
    data = _jpeg_bytes()
    expected = kaagu.prepare_image(candidate, data, "image/jpeg")
    real_prepare = kaagu.prepare_image
    calls = []

    def counted(*args, **kwargs):
        calls.append(kwargs)
        return real_prepare(*args, **kwargs)

    monkeypatch.setattr(kaagu, "prepare_image", counted)
    actual, attempts = kaagu._prepare_kagi_image(candidate, data, "image/jpeg")

    assert attempts == 1
    assert calls == [{}]
    assert actual.data == expected.data


def test_large_selected_kagi_image_is_optimized_and_replayed_from_cache(tmp_path, monkeypatch):
    image_url = "https://kagiproxy.com/img/large"
    story_data = _raw_story(primary_image={"url": image_url, "caption": "Chip prototype"})
    data = _noisy_image_bytes(950, "JPEG", quality=92)
    assert len(data) < kaagu.MAX_DOWNLOAD_BYTES
    real_client = httpx.Client
    _mock_client(monkeypatch, story_data)
    snapshot = tmp_path / "snapshot"
    kaagu.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    story = kaagu.load_snapshot(snapshot).stories[0]

    def image_handler(request):
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=data,
                              request=request)

    monkeypatch.setattr(kaagu.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(image_handler), **kwargs,
    ))
    diagnostic = kaagu.capture_selected_images(snapshot, (story,))[0]
    assert diagnostic["status"] == "embedded"

    manifest = json.loads((snapshot / "image-cache" / "manifest.json").read_text())
    entry = manifest["entries"][image_url]
    cached = (snapshot / entry["path"]).read_bytes()
    assert 1 < entry["optimization_attempts"] <= 5
    assert len(cached) <= kaagu.MAX_PACKAGED_BYTES
    assert kaagu._sha256(cached) == entry["sha256"]

    def no_network(*args, **kwargs):
        raise AssertionError("offline snapshot replay must not create an HTTP client")

    monkeypatch.setattr(kaagu.httpx, "Client", no_network)
    replayed = kaagu.load_snapshot(snapshot)
    replayed_image = next(image for image in replayed.stories[0].image_candidates if image.data)
    assert replayed_image.data == cached


def test_unshrinkable_kagi_image_fails_after_bounded_optimization():
    candidate = ArticleImage("https://kagiproxy.com/img/png", "png", "")
    data = _noisy_image_bytes(700, "PNG", compress_level=0)
    assert len(data) < kaagu.MAX_DOWNLOAD_BYTES
    with pytest.raises(ValueError, match="resized image exceeded the package size cap"):
        kaagu._prepare_kagi_image(candidate, data, "image/png")


def _jpeg_bytes():
    output = BytesIO()
    with Image.new("RGB", (800, 600), "#526879") as image:
        image.save(output, format="JPEG")
    return output.getvalue()


def test_image_cache_falls_back_checksums_and_replays_offline(tmp_path, monkeypatch, capsys):
    real_client = httpx.Client
    story_data = _raw_story(
        primary_image={"url": "https://kagiproxy.com/img/primary", "caption": "Primary caption",
                       "credit": "Primary credit", "link": "https://primary.example/story"},
        secondary_image={"url": "https://kagiproxy.com/img/secondary", "caption": "Fallback caption",
                         "credit": "Fallback credit", "link": "https://secondary.example/story"},
    )
    _mock_client(monkeypatch, story_data)
    snapshot = tmp_path / "snapshot"
    kaagu.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    story = kaagu.load_snapshot(snapshot).stories[0]
    image_data = _jpeg_bytes()
    requests = []
    def image_handler(request):
        requests.append(str(request.url))
        if request.url.path.endswith("primary"):
            return httpx.Response(200, headers={"content-type": "image/jpeg",
                                                   "content-length": "2000001"}, content=b"too-large",
                                  request=request)
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=image_data,
                              request=request)

    monkeypatch.setattr(kaagu.httpx, "Client", lambda **kwargs: real_client(
        transport=httpx.MockTransport(image_handler), **kwargs,
    ))
    diagnostic = kaagu.capture_selected_images(snapshot, (story,))[0]
    assert diagnostic["status"] == "embedded"
    assert [attempt["status"] for attempt in diagnostic["attempts"]] == ["failed", "embedded"]
    assert len(requests) == 2

    manifest = json.loads((snapshot / "image-cache" / "manifest.json").read_text())
    embedded = manifest["entries"]["https://kagiproxy.com/img/secondary"]
    cached = (snapshot / embedded["path"]).read_bytes()
    assert kaagu._sha256(cached) == embedded["sha256"]
    assert manifest["entries"]["https://kagiproxy.com/img/primary"]["status"] == "failed"

    def no_network(*args, **kwargs):
        raise AssertionError("offline image replay must not create an HTTP client")

    monkeypatch.setattr(kaagu.httpx, "Client", no_network)
    replayed = kaagu.load_snapshot(snapshot)
    selected_image = next(value for value in replayed.stories[0].image_candidates if value.data)
    assert selected_image.source_url.endswith("secondary")
    assert selected_image.source_page_url == "https://secondary.example/story"
    assert selected_image.credit == "Fallback credit"
    assert selected_image.provenance_type == "story_secondary"

    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="test"\n\n[interests]\nchip=3\n')
    output = tmp_path / "offline.epub"
    assert kaagu_main(["replay", "--snapshot", str(snapshot), "--profile", str(profile),
                       "--output", str(output)]) == 0
    capsys.readouterr()
    with zipfile.ZipFile(output) as archive:
        page = next(archive.read(name).decode() for name in archive.namelist()
                    if name.startswith("EPUB/section-") and name.endswith(".xhtml"))
        assert "Fallback caption" in page and "Credit: Fallback credit" in page
        assert "https://secondary.example/story" in page
    assert any(name.startswith("EPUB/images/") for name in archive.namelist())


def test_live_build_captures_only_selected_images_and_offline_replay_uses_cache(
    tmp_path, monkeypatch, capsys,
):
    selected = _raw_story(
        primary_image={"url": "https://kagiproxy.com/img/selected", "caption": "Selected image",
                       "credit": "Selected credit"},
    )
    unselected = _raw_story(
        title="Consumer headphones refresh",
        summary="The company changed the available headphone colors for customers.",
        urls=["https://headphones.example/a"],
        primary_image={"url": "https://kagiproxy.com/img/unselected", "caption": "Unused image"},
    )
    unselected["id"] = "44444444-4444-4444-8444-444444444444"
    image_requests = []
    _mock_client(
        monkeypatch, stories=[selected, unselected], image_requests=image_requests,
        image_responder=lambda request: httpx.Response(
            200, headers={"content-type": "image/jpeg"}, content=_jpeg_bytes(), request=request,
        ),
    )
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'target_reading_minutes=1\nlocation="Prishtina"\n'
        '\n[interests]\nchip=3\n', encoding="utf-8",
    )
    snapshot = tmp_path / "snapshot"
    output = tmp_path / "live.epub"

    assert kaagu_main([
        "build", "--snapshot", str(snapshot), "--profile", str(profile),
        "--category", "tech", "--output", str(output),
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert Path(payload["history_path"]) == tmp_path / "history.json"
    assert Path(payload["history_path"]).is_file()
    assert Path(payload["presentation_path"]).name == "presentation.json"
    assert Path(payload["diagnostics_path"]).name == "diagnostics.json"
    report = json.loads(Path(payload["presentation_path"]).read_text())
    cache = json.loads((snapshot / "image-cache" / "manifest.json").read_text())

    assert payload["edition_titles"] == ["Chip update"]
    assert image_requests == ["https://kagiproxy.com/img/selected"]
    assert cache["entries"]["https://kagiproxy.com/img/selected"]["status"] == "embedded"
    assert "https://kagiproxy.com/img/unselected" not in cache["entries"]
    assert report["selected_stories"][0]["image"]["displayed"] is True
    assert report["selected_stories"][0]["image"]["cache"]["sha256"]

    def no_network(*args, **kwargs):
        raise AssertionError("offline replay must not create an HTTP client")

    monkeypatch.setattr(kaagu.httpx, "Client", no_network)
    replay = tmp_path / "offline.epub"
    assert kaagu_main([
        "replay", "--snapshot", str(snapshot), "--profile", str(profile), "--output", str(replay),
    ]) == 0
    replay_payload = json.loads(capsys.readouterr().out)
    replay_report = json.loads(Path(replay_payload["presentation_path"]).read_text())
    assert replay_report["selected_stories"][0]["image"]["displayed"] is True
    with zipfile.ZipFile(replay) as archive:
        assert any(name.startswith("EPUB/images/") for name in archive.namelist())


def test_failed_selected_image_does_not_block_epub_publication(tmp_path, monkeypatch, capsys):
    story = _raw_story(
        primary_image={"url": "https://kagiproxy.com/img/unavailable", "caption": "Unavailable"},
    )
    image_requests = []
    _mock_client(
        monkeypatch, story, image_requests=image_requests,
        image_responder=lambda request: httpx.Response(503, request=request),
    )
    profile = tmp_path / "profile.toml"
    profile.write_text(
        'target_reading_minutes=1\nlocation="Prishtina"\n'
        '\n[interests]\nchip=3\n', encoding="utf-8",
    )
    snapshot = tmp_path / "snapshot"
    output = tmp_path / "published.epub"

    assert kaagu_main([
        "build", "--snapshot", str(snapshot), "--profile", str(profile),
        "--category", "tech", "--output", str(output),
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    report = json.loads(Path(payload["presentation_path"]).read_text())

    assert output.is_file()
    assert payload["edition_titles"] == ["Chip update"]
    assert image_requests == ["https://kagiproxy.com/img/unavailable"]
    image = report["selected_stories"][0]["image"]
    assert image["displayed"] is False
    assert image["cache"]["status"] == "failed"
    assert image["cache"]["attempted"][0]["reason"]


def test_story_without_upstream_image_candidate_stays_imageless(tmp_path):
    story = normalize_story(_raw_story(), "tech", "Technology", CREATED)

    assert story.image_candidates == ()
    assert kaagu.image_cache_diagnostic(tmp_path, story)["status"] == "not_supplied"


def test_untried_primary_image_is_captured_before_cached_secondary(tmp_path):
    story = normalize_story(_raw_story(
        primary_image={"url": "https://kagiproxy.com/img/primary", "caption": "Primary"},
        secondary_image={"url": "https://kagiproxy.com/img/secondary", "caption": "Secondary"},
    ), "tech", "Technology", CREATED)
    kaagu._write_image_cache(tmp_path, {
        "https://kagiproxy.com/img/secondary": {"status": "embedded", "path": "unused.jpg",
                                                 "sha256": "0" * 64},
    })

    assert kaagu.stories_needing_images(tmp_path, (story,)) == (story,)


def test_image_caption_and_credit_are_in_exact_visible_cost():
    story = normalize_story(_raw_story(), "tech", "Technology", CREATED)
    without_image = rendered_story_word_count(story)
    image = ArticleImage(
        "https://kagiproxy.com/img/story", "alt text", "A short image caption",
        data=_jpeg_bytes(), media_type="image/jpeg", width=800, height=600,
        credit="Example credit", source_page_url="https://publisher.example/photo",
    )
    with_image = replace(story, image_candidates=(image,))
    assert rendered_story_word_count(with_image) - without_image == len(
        re.findall(r"\b[\w'-]+\b", "A short image caption Credit Example credit")
    )


def test_epub_contains_compact_story_and_source_presentation(tmp_path):
    story = normalize_story(_raw_story(
        summary="The regulator approved the launch [example.com#1].",
        timeline=[{"date": "23 September 2026", "date_iso": "2026-09-23",
                   "content": "The regulator approved the launch [example.com#1]."}],
        historical_background="The programme began in 2024.",
        talking_points=["The update matters to phone buyers."],
        technical_details=["The platform uses a 2 nm process."],
        business_angle_text="The company hopes to increase sales.",
        industry_impact=["Other chipmakers may respond."],
        future_outlook=["More devices may follow."],
        did_you_know=["This is an additional trivia fact."],
        perspectives=[{"text": "Analysts expect adoption to rise.",
                       "sources": [{"name": "Example analysis", "url": "https://analysis.example/story"}]}],
        quote="The launch is ready.", quote_author="A. Analyst",
        quote_source_url="https://quotes.example/story", quote_source_domain="quotes.example",
    ), "tech", "Technology", CREATED)
    result = compose_corpus(_corpus((story,)), _profile(), "test", now=NOW)
    output = tmp_path / "kaagu.epub"
    publication = PublicationConfig(
        "Ka’agu", "en", "UTC", 24, 100, tmp_path, tmp_path / "unused.sqlite3", 1,
        5, 30, 10_000_000, title_page_title="ka'agu",
    )
    build_epub(result.edition, publication, output)
    with zipfile.ZipFile(output) as archive:
        html_pages = [archive.read(name).decode() for name in archive.namelist()
                      if name.startswith("EPUB/section-") and name.endswith(".xhtml")]
    page = "".join(html_pages)
    assert "Chip update" in page
    assert "Timeline" not in page and 'datetime="2026-09-23"' not in page
    assert "Perspectives" not in page and "Background" not in page
    assert "Technical details" in page and "2 nm process" in page
    assert '<h3 class="editorial-label">Technical details</h3>' in page
    assert "A. Analyst" not in page and "Analysts expect adoption" not in page
    assert "Talking points" not in page and "phone buyers" not in page
    assert "This is an additional trivia fact" not in page
    assert "increase sales" not in page and "Other chipmakers" not in page
    assert "More devices may follow" not in page
    assert "Sources:" in page and "+2 more" in page and "Read original" in page
    assert "https://example.com/report-a" in page
    assert len(story.source_items) == 4
    assert any(block.kind == "quote" for block in story.content_blocks)
    with zipfile.ZipFile(output) as archive:
        style = archive.read("EPUB/style.css").decode()
    assert ".editorial-label { font-family: inherit; font-size: 1em;" in style
    with zipfile.ZipFile(output) as archive:
        title_page = archive.read("EPUB/title.xhtml").decode()
    assert "<title>ka&#x27;agu</title>" in title_page
    assert "<h1>ka&#x27;agu</h1>" in title_page


def test_cli_replay_makes_no_network_calls(tmp_path, monkeypatch, capsys):
    _mock_client(monkeypatch)
    snapshot = tmp_path / "snapshot"
    kaagu.capture_snapshot(("tech",), snapshot, history={"schema": 1, "stories": {}})
    profile = tmp_path / "profile.toml"
    profile.write_text('target_reading_minutes=1\nlocation="test"\n\n[interests]\nchip=3\n')
    output = tmp_path / "replay.epub"

    def no_network(*args, **kwargs):
        raise AssertionError("offline replay must not create an HTTP client")

    monkeypatch.setattr(kaagu.httpx, "Client", no_network)
    assert kaagu_main([
        "replay", "--snapshot", str(snapshot), "--profile", str(profile), "--output", str(output),
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert output.is_file()
    assert Path(payload["presentation_path"]).name == "presentation.json"
    assert Path(payload["diagnostics_path"]).name == "diagnostics.json"
    assert payload["snapshot_path"] == str(snapshot.resolve())
    first_epub = output.read_bytes()
    first_report = json.loads(Path(payload["presentation_path"]).read_text())

    replay_output = tmp_path / "replay-again.epub"
    assert kaagu_main([
        "replay", "--snapshot", str(snapshot), "--profile", str(profile),
        "--output", str(replay_output),
    ]) == 0
    replay_payload = json.loads(capsys.readouterr().out)
    replay_report = json.loads(Path(replay_payload["presentation_path"]).read_text())
    assert replay_output.read_bytes() == first_epub
    assert replay_report["ranked_candidate_order"] == first_report["ranked_candidate_order"]


def test_detailed_research_abstract_is_strong_profile_evidence():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(
        _profile(), interests={}, specific_interests={"robotics": 3, "biomechanics": 3},
        broad_interests={},
    )
    abstract = (
        "A bipedal robot cannot avoid obstacles without disturbing its balance. This paper "
        "presents a hierarchical reinforcement-learning framework for an underactuated biped "
        "with four actuated joints per leg. A high-level policy observes 36 proximity measurements "
        "and sends body-velocity commands to a low-level policy that tracks them through "
        "PD-controlled joint targets. Both policies are trained with Soft Actor-Critic. Across "
        "100 trials in randomized PyBullet environments, the system reaches the goal in 98% of "
        "static and 88% of dynamic trials, outperforming planner baselines. Ablations show that "
        "each observation channel contributes to the result."
    )
    story = normalize_story(_raw_story(
        title="Hierarchical reinforcement learning for collision-free locomotion of an underactuated biped",
        summary=abstract,
    ), "science", "Science", CREATED)

    result = profile_relevance(story, profile)
    matches = {match["interest"]: match for match in result["matched_interests"]}

    assert result["passed"] is True
    assert matches["robotics"]["evidence_strength"] == "strong"
    assert "robot" in matches["robotics"]["evidence_terms"]
    assert matches["robotics"]["summary_detail_evidence"]
    assert result["profile_fit_score"] >= 9


def test_structured_abstract_sections_combine_for_specific_paper_evidence():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(_profile(), interests={}, specific_interests={"prosthetics": 3},
                      broad_interests={})
    story = normalize_story(_raw_story(
        title=("Influence of constraint mechanism on kinematics, contact mechanics, and wear "
               "in knee prostheses: a finite element study"),
    ), "science", "Science", CREATED)
    story = replace(story, content_blocks=(
        StoryContentBlock("summary", "Severe bone defects following revision knee reconstruction can require highly constrained knee prostheses for stability and reliable movement.",
                          heading="Background"),
        StoryContentBlock("summary", "Finite element models of dual-axis hinge and ball-and-socket prostheses were developed and subjected to 5,000,000 gait cycles under ISO loading and motion conditions.",
                          heading="Methods"),
        StoryContentBlock("summary", "The designs differed in rotational freedom and polyethylene wear rate. The ball-and-socket design allowed 21.6 degrees of rotation versus 3.2 degrees, but its wear rate reached 10.06 rather than 1.78 cubic millimeters per million cycles.",
                          heading="Results"),
        StoryContentBlock("summary", "The finite element comparison suggests greater rotational accommodation carries a wear tradeoff; the design needs further experimental validation and optimization.",
                          heading="Conclusions"),
    ))

    result = profile_relevance(story, profile)
    match = next(row for row in result["matched_interests"] if row["interest"] == "prosthetics")

    assert result["passed"] is True
    assert match["evidence_strength"] == "strong"
    assert "experimental setup" in match["summary_detail_evidence"]
    assert "quantitative result" in match["summary_detail_evidence"]
    assert any(block["kind"] == "summary" for block in match["evidence_blocks"])


def test_exoskeleton_is_evidence_for_wearable_assistive_profile_interest():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(_profile(), interests={},
                      specific_interests={"wearable_assistive_systems": 3},
                      broad_interests={})
    story = normalize_story(_raw_story(
        title="Learning a speed-adaptive hip exoskeleton control policy via sim-to-real reinforcement learning",
        summary=("A hip exoskeleton was tested in simulation and on real users. The controller "
                 "adjusted assistance timing during gait and reduced metabolic cost across trials."),
    ), "science", "Science", CREATED)

    result = profile_relevance(story, profile)
    match = next(row for row in result["matched_interests"]
                 if row["interest"] == "wearable_assistive_systems")

    assert result["passed"] is True
    assert match["evidence_terms"]
    assert match["fit_contribution"] > 0


def test_incidental_ai_model_mention_does_not_qualify_a_product_launch():
    from ereader_digest.kaagu.composition import profile_relevance

    profile = replace(_profile(), interests={}, specific_interests={"artificial_intelligence": 3},
                      broad_interests={})
    product = normalize_story(_raw_story(
        title="Company launches a new phone assistant",
        summary="The product uses an AI model to answer common customer questions.",
        technical_details=["Model launch: The model is available to customers starting today."],
    ), "tech", "Technology", CREATED)

    result = profile_relevance(product, profile)

    assert result["passed"] is False
    assert result["profile_fit_score"] == 0


def _local_civic_profile():
    return replace(
        _profile(target=11, maximum=12), location="Prishtina, Kosovo", city="Prishtina",
        country_region="Kosovo", interests={}, specific_interests={}, broad_interests={},
        exclusions=("crime",), nearby_regions=("Balkans",),
        local_information=LocalInformationPreferences(appetite=3, policy="ordinary"),
    )


def test_major_local_governance_development_passes_civic_path_despite_crime_term():
    from ereader_digest.kaagu.composition import profile_relevance

    story = normalize_story(_raw_story(
        title="Parliament elects Kosovo president, averting an early election",
        summary=("Parliament elected a new president shortly after a constitutional deadline. "
                 "The vote avoided Parliament's dissolution and another snap election after a "
                 "long institutional deadlock. The related Specialist Chambers debate concerned "
                 "alleged war crimes."),
        location="Pristina, Kosovo",
        urls=["https://reuters.com/world/kosovo/president", "https://apnews.com/article/kosovo-election",
              "https://balkaninsight.com/2026/10/08/kosovo-president/"],
    ), "kosovo", "Kosovo", CREATED)

    relevance = profile_relevance(story, _local_civic_profile())
    result = compose_corpus(_corpus((story,)), _local_civic_profile(), "test", now=NOW)
    decision = next(row for row in result.decisions if row["story_id"] == story.id)

    civic = relevance["local_relevance"]["civic_significance"]
    assert relevance["passed"] is True
    assert civic["qualifies"] is True
    assert civic["distinct_source_domains"] >= 3
    assert civic["contribution"] == 15
    assert "scope factor" in civic["scoring_basis"]
    assert relevance["local_fit_score"] == 15
    assert decision["status"] == "selected"
    assert decision["exclusion_override"] == "crime"


def test_routine_local_political_rhetoric_does_not_qualify_as_civic_significance():
    from ereader_digest.kaagu.composition import profile_relevance

    routine = normalize_story(_raw_story(
        title="Prime minister asks institutions to expedite their work",
        summary=("The prime minister called for faster work and urged officials to focus on the "
                 "government programme. The business alliance called for attention to the economy."),
        location="Kosovo",
        urls=["https://one.example/a", "https://two.example/b", "https://three.example/c"],
    ), "kosovo", "Kosovo", CREATED)

    result = profile_relevance(routine, _local_civic_profile())

    assert result["passed"] is False
    assert result["local_relevance"]["civic_significance"]["qualifies"] is False


def test_minor_local_procedural_amendment_does_not_qualify_as_civic_significance():
    from ereader_digest.kaagu.composition import profile_relevance

    routine = normalize_story(_raw_story(
        title="Assembly passes an amendment to committee meeting rules",
        summary=("The amendment changes how committee members schedule meetings and submit "
                 "agenda items. It does not change the assembly's powers or public services."),
        location="Kosovo",
        urls=["https://one.example/a", "https://two.example/b", "https://three.example/c"],
    ), "kosovo", "Kosovo", CREATED)

    result = profile_relevance(routine, _local_civic_profile())

    assert result["passed"] is False
    assert result["local_relevance"]["civic_significance"]["qualifies"] is False


def test_local_crime_without_governance_subject_remains_excluded():
    story = normalize_story(_raw_story(
        title="Woman dies after a fall in Pristina",
        summary="Police are investigating the death as a possible crime.",
        location="Pristina, Kosovo",
    ), "kosovo", "Kosovo", CREATED)
    result = compose_corpus(_corpus((story,)), _local_civic_profile(), "test", now=NOW)
    decision = next(row for row in result.decisions if row["story_id"] == story.id)

    assert decision["status"] == "filtered"
    assert decision["filter"] == "crime"
    assert decision["local_relevance"]["civic_significance"]["qualifies"] is False


@pytest.mark.parametrize(("title", "summary"), [
    ("Kosovo club wins routine league match", "The Pristina team beat its opponent."),
    ("Kosovo weekend weather forecast", "Rain is expected across Pristina on Saturday."),
])
def test_local_sports_and_weather_do_not_qualify_from_locality_alone(title, summary):
    from ereader_digest.kaagu.composition import profile_relevance

    story = normalize_story(_raw_story(title=title, summary=summary, location="Pristina, Kosovo"),
                            "kosovo", "Kosovo", CREATED)
    relevance = profile_relevance(story, _local_civic_profile())

    assert relevance["passed"] is False
    assert relevance["local_relevance"]["civic_significance"]["qualifies"] is False


def test_edition_issue_date_uses_build_date_not_kagi_batch_date():
    story = normalize_story(_raw_story(title="Chip update"), "tech", "Technology", CREATED)
    build_time = datetime(2026, 9, 24, 8, tzinfo=UTC)

    result = compose_corpus(_corpus((story,)), _profile(), "test", now=build_time)

    assert result.edition.publication_date.isoformat() == "2026-09-24"


def test_source_selection_uses_story_citations_not_unrelated_government_domain():
    story = normalize_story(_raw_story(
        title="Parliament elects Kosovo president in a late-night vote",
        summary=("Parliament elected Justina Shiroka-Pula president with 81 votes "
                 "[abcnews.com#1]. She took office at a state ceremony in Pristina "
                 "[prishtinainsight.com#1]."),
        urls=["https://omannews.gov.om/topics/ar/5/show/474676",
              "https://abcnews.com/International/wireStory/kosovo-president",
              "https://abcnews.com/world/kosovo-election-followup",
              "https://prishtinainsight.com/justina-shiroka-pula-inaugurated/"],
    ), "kosovo", "Kosovo", CREATED)

    chosen = representative_sources(story)
    body = render_story_xhtml(story)

    assert [item.canonical_url for item, _ in chosen] == [
        "https://prishtinainsight.com/justina-shiroka-pula-inaugurated",
        "https://abcnews.com/International/wireStory/kosovo-president",
    ]
    assert "wire/syndication route" in chosen[1][1]
    assert "government or standards-body source" not in " ".join(reason for _, reason in chosen)
    assert "+1 more" in body
    assert len(story.source_items) == 4


def test_rendered_article_removes_paraphrased_facts_but_keeps_new_result_and_chronology():
    story = normalize_story(_raw_story(
        title="Parliament elects president amid institutional crisis",
        summary=("On October 7, Parliament elected Jana president with 81 votes. "
                 "The vote ended a 19-month deadlock."),
        technical_details=[
            "Election result: Jana was elected president by lawmakers in the October 7 "
            "parliamentary vote, receiving 81 votes. The election ended the 19-month "
            "deadlock. Jana will serve a six-year term.",
        ],
    ), "kosovo", "Kosovo", CREATED)
    story = replace(
        story,
        content_blocks=story.content_blocks + (
            StoryContentBlock("timeline", "Parliament elected Jana president on October 7 with 81 votes.",
                              display_date="7 October 2026", iso_date="2026-10-07"),
            StoryContentBlock("timeline", "The Assembly published a revised parliamentary timetable.",
                              display_date="30 September 2026", iso_date="2026-09-30"),
        ),
        constituent_story_ids=("source-story-a", "source-story-b"),
    )

    body = render_story_xhtml(story)

    assert body.casefold().count("81 votes") == 1
    assert body.casefold().count("19-month deadlock") == 1
    assert "six-year term" in body
    assert "revised parliamentary timetable" in body


def test_direct_research_candidate_can_replace_weaker_selected_story_within_hard_limit(monkeypatch):
    from ereader_digest.models import StoryProvenance

    generic_text = " ".join(
        f"The chip product includes configuration detail number {index} and supports local use."
        for index in range(1, 18)
    )
    product = normalize_story(_raw_story(
        title="Chip product launch adds another local-computing device",
        summary=generic_text,
        urls=["https://example.com/chip-launch"],
    ), "tech", "Technology", CREATED)
    product = replace(product, provenance=(StoryProvenance("kagi-news", record_id="product"),))

    paper = normalize_story(_raw_story(
        title="Chip control research measures a new mechanism",
        summary=("This paper evaluates a chip control mechanism under variable load. "
                 "Across 60 trials, the controller reduced timing error while preserving "
                 "operation under a constrained power budget."),
        urls=["https://arxiv.org/abs/2610.00001"],
    ), "arxiv", "arXiv", CREATED)
    paper = replace(paper, provenance=(StoryProvenance(
        "arxiv", record_id="2610.00001", provider_url="https://arxiv.org/abs/2610.00001",
        record_type="preprint",
    ),))

    followup = normalize_story(_raw_story(
        title="A second chip control study tests adaptation",
        summary=("This preprint evaluates a second chip control adaptation under changing load. "
                 "The method was tested across twelve conditions and reduced timing error."),
        urls=["https://arxiv.org/abs/2610.00002"],
    ), "arxiv", "arXiv", CREATED)
    followup = replace(followup, provenance=(StoryProvenance(
        "arxiv", record_id="2610.00002", provider_url="https://arxiv.org/abs/2610.00002",
        record_type="preprint",
    ),))

    # Keep the weak initial item inside the soft target so this still exercises substitution.
    from ereader_digest.kaagu import composition
    actual_cost = composition.rendered_story_cost
    monkeypatch.setattr(composition, "rendered_story_cost", lambda story:
                        (50, actual_cost(story)[1]) if story.id == product.id else actual_cost(story))
    result = compose_corpus(_corpus((product, paper, followup)), _profile(target=1, maximum=2),
                            "test", now=NOW)

    assert {item.story.id for item in result.plan} == {paper.id, followup.id}
    decisions = {row["story_id"]: row for row in result.decisions}
    assert decisions[paper.id]["status"] == "selected"
    assert any("replaced" in decisions[item.id]["selection_reason"] for item in (paper, followup))
    assert decisions[followup.id]["status"] == "selected"
    assert decisions[product.id]["status"] == "replaced"
    assert decisions[paper.id]["editorial_information_value"]["level"] == "substantial"
    assert decisions[product.id]["editorial_information_value"]["level"] == "supported"
    from ereader_digest.kaagu.composition import profile_relevance
    assert decisions[paper.id]["profile_fit_score"] == profile_relevance(paper, _profile(target=1, maximum=2))[
        "profile_fit_score"
    ]
    assert result.used_seconds <= result.maximum_seconds


@pytest.mark.parametrize("provider", ["pubmed", "arxiv", "eric", "plos"])
def test_authoritative_research_abstract_is_not_fact_deduplicated(provider):
    from ereader_digest.models import StoryProvenance

    abstract = "Results: The controller improved gait stability in 60 trials."
    story = normalize_story(_raw_story(
        title="A chip control research study",
        summary="Background: Researchers tested a new controller. " + abstract,
        urls=[f"https://{provider}.example/record"],
    ), provider, provider.title(), CREATED)
    story = replace(
        story,
        provenance=(StoryProvenance(
            provider, record_id="record-1", provider_url=f"https://{provider}.example/record",
            record_type="preprint" if provider == "arxiv" else "journal_article",
        ),),
        content_blocks=story.content_blocks + (
            StoryContentBlock("summary", abstract, heading="Abstract"),
        ),
    )

    body = render_story_xhtml(story)

    assert body.count("The controller improved gait stability in 60 trials.") == 2
    assert "Background:" in body
    assert "Results:" in body


@pytest.mark.parametrize("provider", ["eric", "plos"])
def test_new_research_provider_abstract_is_preserved_verbatim(provider):
    from ereader_digest.models import StoryProvenance

    abstract = (
        "The study measured student autonomy in 60 participants. "
        "The study measured student autonomy in 60 participants."
    )
    story = normalize_story(_raw_story(
        title="A study of learner autonomy",
        summary=abstract,
        urls=[f"https://{provider}.example/record"],
    ), provider, provider.upper(), CREATED)
    story = replace(
        story,
        provenance=(StoryProvenance(provider, record_id="record-1", record_type="journal article"),),
    )

    body = render_story_xhtml(story)

    assert body.count("The study measured student autonomy in 60 participants.") == 2


def test_fact_novelty_matches_negation_paraphrases_and_keeps_distinct_counts():
    story = normalize_story(_raw_story(
        title="Researchers assess safeguards for teen accounts",
        summary=(
            "OpenAI published 722 manuscripts organized into 372 families. "
            "The company tested the model on about 4,000 problems. "
            "The release contained 722 papers arranged in 372 mathematical groups. "
            "Only 162 manuscripts include a Lean-formalized main result. "
            "Parent-linked test accounts generated no alerts during self-harm conversations. "
            "Parent-linked test accounts had self-harm conversations without triggering alerts."
        ),
    ), "ai", "AI", CREATED)

    body = render_story_xhtml(story).casefold()

    assert body.count("722") == 1
    assert body.count("372") == 1
    assert body.count("4,000") == 1
    assert body.count("162") == 1
    assert body.count("alert") == 1


def test_fact_novelty_deduplicates_compound_claims_across_lead_sentences():
    story = normalize_story(_raw_story(
        title="Mathematics research group reviews model results",
        summary=(
            "OpenAI published 722 manuscripts organized into 372 families. "
            "The model was tested on about 4,000 problems. "
            "The manuscripts were grouped into 372 families after the model attempted "
            "about 4,000 problems. "
            "A separate analysis found that 22% of the results were counterexamples."
        ),
    ), "ai", "AI", CREATED)

    body = render_story_xhtml(story)

    assert body.count("372 families") == 1
    assert body.count("4,000 problems") == 1
    assert "22% of the results were counterexamples" in body


def test_fact_novelty_removes_short_repeated_claims_without_erasing_distinct_facts():
    story = normalize_story(_raw_story(
        title="Advisory group evaluates unpublished mathematics",
        summary=(
            "The Institute for Advanced Study advisory group said publication began human review, "
            "not an endorsement of the findings. "
            "It stressed that publication was not an endorsement. "
            "OpenAI said it is working toward a responsible release of the model and will use "
            "community feedback to improve future disclosures. "
            "The company says it continues to work toward responsible release of the model. "
            "The release included ten reasoning summaries, but not the prompts used to produce them."
        ),
    ), "ai", "AI", CREATED)

    body = render_story_xhtml(story)

    assert body.count("not an endorsement") == 1
    assert body.count("responsible release") == 1
    assert "ten reasoning summaries, but not the prompts" in body


def test_representative_source_selection_does_not_reward_repeated_citation_frequency():
    story = normalize_story(_raw_story(
        title="Parliament elects president Justina Shiroka-Pula in Kosovo",
        urls=[
            "https://abcnews.com/International/wireStory/kosovo-president",
            "https://prishtinainsight.com/justina-shiroka-pula-inaugurated-as-kosovo-president",
        ],
    ), "kosovo", "Kosovo", CREATED)
    wire, local = story.source_items
    wire = replace(wire, title="Kosovo lawmakers elect president in a late-night vote")
    local = replace(local, title="Justina Shiroka-Pula inaugurated as Kosovo president")
    story = replace(
        story,
        source_items=(wire, local),
        content_blocks=(
            StoryContentBlock("summary", "Parliament elected Justina Shiroka-Pula president with 81 votes.",
                              citations=(StoryCitation(wire.key),)),
            StoryContentBlock("summary", "She took office at a state ceremony in Pristina.",
                              citations=(StoryCitation(wire.key), StoryCitation(local.key))),
        ),
    )

    chosen = representative_sources(story)

    assert {citation.source_item_key for citation in story.content_blocks[1].citations} == {
        wire.key, local.key,
    }
    assert [item.key for item, _ in chosen] == [local.key, wire.key]


def test_generic_device_specifications_are_supported_not_substantive_value():
    story = normalize_story(_raw_story(
        title="Company announces a new local-computing laptop",
        summary="The company opened orders for a new laptop this week.",
        technical_details=[
            "Architecture: The laptop pairs an Arm CPU and GPU with 128 GB of shared memory "
            "for running local models.",
        ],
    ), "technology", "Technology", CREATED)

    value = editorial_information_value(story)

    assert value["level"] == "supported"
    assert not value["direct_research_records"]


def test_visible_provenance_collapses_an_exact_captured_wire_duplicate_only():
    urls = [
        "https://local.example/president-elected",
        "https://wire.example/International/wireStory/president-elected",
        "https://independent.example/kosovo-parliament",
    ]
    story = normalize_story(_raw_story(
        title="Parliament elects a new president",
        summary="Parliament elected a new president in a late-night vote.",
        urls=urls,
    ), "kosovo", "Kosovo", CREATED)
    title = "Parliament elects a new president in a late-night vote"
    story = replace(
        story,
        source_items=tuple(replace(item, title=title) for item in story.source_items),
    )

    body = render_story_xhtml(story)
    chosen = representative_sources(story)

    assert len(story.source_items) == 3
    assert all("wire.example" not in (item.canonical_url or "") for item, _ in chosen)
    assert "wire.example" not in body
    assert "+1 more" not in body


def test_composition_underfills_instead_of_publishing_limited_information():
    story = normalize_story(_raw_story(
        title="A chip company announces a service update",
        summary="The chip company announced a service update on Tuesday.",
        urls=["https://example.com/company-update"],
    ), "technology", "Technology", CREATED)

    result = compose_corpus(_corpus((story,)), _profile(target=1, maximum=2), "test", now=NOW)

    assert result.edition.items == ()
    assert result.used_seconds == 0
    decision = result.decisions[0]
    assert decision["status"] == "below_information_value_floor"


@pytest.mark.parametrize("provider", ["arxiv", "pubmed", "kagi-news"])
def test_information_value_requires_findings_not_a_research_provider(provider):
    from ereader_digest.models import StoryProvenance
    story = normalize_story(_raw_story(title="Chip research announcement", summary="We introduce a chip research project."), "science", "Science", CREATED)
    story = replace(story, provenance=(StoryProvenance(provider, record_id="synthetic"),))
    assert editorial_information_value(story)["level"] == "limited"


@pytest.mark.parametrize("provider", ["arxiv", "pubmed", "kagi-news"])
def test_methods_and_measured_findings_receive_equal_information_value(provider):
    from ereader_digest.models import StoryProvenance
    story = normalize_story(_raw_story(title="Chip controller experiment", summary="We tested a controller across 60 trials under changing load. The experiment reduced timing error by 30%, but failed under extreme heat."), "science", "Science", CREATED)
    story = replace(story, provenance=(StoryProvenance(provider, record_id="synthetic"),))
    value = editorial_information_value(story)
    assert value["level"] == "substantial"
    assert value["evidence_dimensions"]["method"]
    assert value["evidence_dimensions"]["finding"]


def test_oss_implementation_and_constraint_in_the_lead_are_substantial():
    story = normalize_story(_raw_story(title="Chip tools add isolated audit workflow", summary="Maintainers submit a Dockerfile that installs dependencies and builds the project. The scanner runs inside an isolated container without network access. Reports may be inaccurate and require maintainer verification."), "tech", "Technology", CREATED)
    assert editorial_information_value(story)["level"] == "substantial"


def test_marketing_and_year_numbers_do_not_establish_research_results():
    story = normalize_story(_raw_story(title="Chip company announces research platform", summary="In 2026 the company claims a revolutionary system will improve performance. The platform offers 128 GB of memory."), "tech", "Technology", CREATED)
    value = editorial_information_value(story)
    assert value["level"] != "substantial"
    assert not value["evidence_dimensions"]["method"]


def test_equal_fit_candidates_are_independent_of_corpus_insertion_order():
    first = normalize_story(_raw_story(title="Chip control experiment", summary="We tested the controller in 60 trials. It reduced timing error by 30%.", urls=["https://example.com/first"]), "tech", "Technology", CREATED)
    from ereader_digest.models import StoryProvenance
    first = replace(first, provenance=(StoryProvenance("arxiv", record_id="synthetic-first"),))
    second = replace(first, id="synthetic-other", title="Chip control second experiment",
                     provenance=(StoryProvenance("pubmed", record_id="synthetic-second"),))
    a = compose_corpus(_corpus((first, second)), _profile(), "test", now=NOW)
    b = compose_corpus(_corpus((second, first)), _profile(), "test", now=NOW)
    assert [i.story.id for i in a.plan] == [i.story.id for i in b.plan]
    assert all("marginal_contribution" in d for d in a.decisions)


def test_substitution_preserves_distinct_useful_evidence():
    from ereader_digest.kaagu.composition import _substitution_evidence
    old = {"evidence_dimensions": {"implementation": True, "limitation": True}, "evidence": ["isolated execution; unverified reports"]}
    new = {"evidence_dimensions": {"method": True, "finding": True}, "evidence": ["trial; reduced error"]}
    benefit = _substitution_evidence(new, old)
    assert not benefit["justified"]
    assert benefit["lost_dimensions"] == ["implementation", "limitation"]
    assert benefit["lost_information"] == old["evidence"]


def test_same_evidence_is_not_a_substitution_advantage():
    from ereader_digest.kaagu.composition import _substitution_evidence
    value = {"evidence_dimensions": {"method": True, "finding": True}, "evidence": ["same supplied trial/result"]}
    assert not _substitution_evidence(value, value)["justified"]


def test_absent_research_and_empty_constraints_do_not_promote_information():
    for text in ("No trials were conducted and no results were reported.", "The product installs and builds without difficulty.", "The company plans to commission an independent benchmark evaluation next year."):
        story = normalize_story(_raw_story(title="Chip announcement", summary=text), "tech", "Technology", CREATED)
        assert editorial_information_value(story)["level"] != "substantial"


def test_null_experimental_finding_is_preserved_as_evidence():
    story = normalize_story(_raw_story(title="Chip experiment", summary="We tested the controller across 30 trials. Results showed no significant timing difference between controllers."), "science", "Science", CREATED)
    assert editorial_information_value(story)["level"] == "substantial"


def test_substitution_does_not_claim_matching_roles_preserve_different_facts():
    from ereader_digest.kaagu.composition import _substitution_evidence
    old = {"evidence_dimensions": {"finding": True}, "evidence": ["distinct original finding"], "evidence_examples": {"finding": ["The original device reduced latency by 10%."]}}
    new = {"evidence_dimensions": {"method": True, "finding": True}, "evidence": ["different experiment"], "evidence_examples": {"method": ["We tested 20 trials."], "finding": ["The new controller reduced error by 30%."]}}
    assert not _substitution_evidence(new, old)["justified"]


def test_pending_results_are_not_findings():
    story = normalize_story(_raw_story(title="Chip evaluation announcement", summary="Researchers evaluated the controller, but results are not yet available."), "science", "Science", CREATED)
    value = editorial_information_value(story)
    assert not value["evidence_dimensions"]["finding"]
    assert value["level"] != "substantial"


def test_replacing_incidental_specification_reports_information_lost():
    from ereader_digest.kaagu.composition import _substitution_evidence
    old = {"evidence_dimensions": {}, "evidence": ["one specification"], "evidence_examples": {}, "visible_information": ["The chip has 128 GB of memory."]}
    new = {"evidence_dimensions": {"method": True, "finding": True}, "evidence": ["measured controller experiment"], "evidence_examples": {"method": ["We tested 20 trials."], "finding": ["The controller reduced error by 30%."]}}
    comparison = _substitution_evidence(new, old)
    assert comparison["justified"]
    assert comparison["lost_information"] == old["visible_information"]
    assert "protected_evidence_preserved" in comparison


def test_third_affirmative_finding_is_protected_during_substitution():
    from ereader_digest.kaagu.composition import _substitution_evidence
    old_story = normalize_story(_raw_story(title="Chip findings", summary="The controller reduced error by 10%. The circuit improved latency by 20%. The sensor achieved 95% accuracy."), "tech", "Technology", CREATED)
    new_story = replace(old_story, content_blocks=(StoryContentBlock("summary", "The controller reduced error by 10%. The circuit improved latency by 20%. We tested the controller in 30 trials."),))
    old, new = editorial_information_value(old_story), editorial_information_value(new_story)
    assert len(old["evidence_examples"]["finding"]) == 3
    assert not _substitution_evidence(new, old)["justified"]
