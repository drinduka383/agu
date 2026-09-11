from pathlib import Path

import pytest

from ereader_digest.config import load_reader_profile
from ereader_digest.models import LocalInformationPreferences
from ereader_digest.profile import compile_reader_profile


def test_prishtina_alpha_profile_compiles_deterministically():
    path = Path("config/alpha-prishtina.toml")
    first = load_reader_profile(path)
    second = load_reader_profile(path)

    assert first == second
    assert (first.city, first.country_region, first.location) == (
        "Prishtina", "Kosovo", "Prishtina, Kosovo",
    )
    assert first.languages == ("en", "sq", "zh")
    assert (first.minimum_reading_minutes, first.target_reading_minutes,
            first.maximum_reading_minutes) == (10, 11, 12)
    assert first.broad_interests == {
        "local_community": 0, "national_affairs": 1, "world_affairs": 2,
        "politics_government": 1, "business_economy": 3, "technology": 3,
        "science": 3, "health_medicine": 2, "environment_climate": 2,
        "sports": 0, "culture_arts": 1, "education": 1, "travel": 1,
    }
    assert first.specific_interests["computer_architecture"] == 3
    assert first.specific_interests["risc_v"] == 3
    assert first.specific_interests["3d_technology"] == 3
    assert first.exclusions == ("influencers", "crime", "drama")
    assert first.world_news_appetite == 2
    assert first.local_information == LocalInformationPreferences(
        appetite=0, policy="exception_only", useful_categories=("opportunities",),
    )


def test_mostar_alpha_profile_represents_local_utility_and_world_policy():
    profile = load_reader_profile("config/alpha-mostar.toml")

    assert (profile.city, profile.country_region) == ("Mostar", "Bosnia and Herzegovina")
    assert profile.languages == ("en", "bs", "hr", "sr")
    assert (profile.minimum_reading_minutes, profile.target_reading_minutes,
            profile.maximum_reading_minutes) == (5, 6, 8)
    assert profile.broad_interests["business_economy"] == 0
    assert profile.broad_interests["local_community"] == 2
    assert profile.specific_interests == {
        "philosophy": 3, "psychology": 3, "mysticism": 3, "mindfulness": 1,
    }
    assert profile.world_news_appetite == 1
    assert profile.local_information.policy == "ordinary"
    assert profile.local_information.useful_categories == (
        "power_outages", "water_outages", "transportation", "weather_warnings",
        "government_decisions", "events", "public_services", "local_art_events",
        "book_clubs", "poetry",
    )


def test_existing_primary_profile_keeps_selector_inputs():
    profile = load_reader_profile("config/editorial-example.toml")

    assert profile.target_reading_minutes == 12
    assert profile.location == "Kosovo"
    assert profile.interests == {
        "technology": 3, "science": 2, "robotics": 3, "prosthetics": 3,
        "bci": 3, "embedded_systems": 3, "formula_1": 2, "world": 2,
    }
    assert profile.preferred_sources == ("lab-notes", "hardware-notes")
    assert profile.nearby_regions == ("Balkans",)


def test_modern_profile_missing_bounds_uses_target(tmp_path: Path):
    path = tmp_path / "profile.toml"
    path.write_text(
        'country_region = "Somewhere"\n'
        'languages = ["en"]\n'
        '[reading_time]\n'
        'target_minutes = 8\n'
    )

    profile = load_reader_profile(path)

    assert (profile.minimum_reading_minutes, profile.target_reading_minutes,
            profile.maximum_reading_minutes) == (8, 8, 8)


def test_profile_compilation_rejects_invalid_range_and_weights():
    values = dict(
        city=None,
        country_region="Somewhere",
        languages=("en",),
        minimum_reading_minutes=5,
        target_reading_minutes=6,
        maximum_reading_minutes=8,
        broad_interests={"science": 2},
        specific_interests={},
        exclusions=(),
        world_news_appetite=1,
        local_information=LocalInformationPreferences(),
    )

    with pytest.raises(ValueError, match="within the configured range"):
        compile_reader_profile(**(values | {"minimum_reading_minutes": 7}))
    with pytest.raises(ValueError, match="0 to 3"):
        compile_reader_profile(**(values | {"broad_interests": {"science": 4}}))
