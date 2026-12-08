from pathlib import Path

import pytest

from ereader_digest.models import LocalInformationPreferences
from ereader_digest.profile import compile_reader_profile, load_reader_profile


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
        "local_community": 0, "national_affairs": 1, "world_affairs": 1,
        "politics_government": 0, "business_economy": 1, "technology": 2,
        "science": 3, "health_medicine": 2, "environment_climate": 1,
        "sports": 0, "culture_arts": 2, "education": 3, "travel": 0,
    }
    assert first.specific_interests == {
        "robotics": 3, "biorobotics": 3, "prosthetics": 3, "biomechanics": 3,
        "biomedical": 3, "rehabilitation_engineering": 3, "mechatronics": 3,
        "human_machine_interfaces": 3, "wearable_assistive_systems": 3,
        "tendon_driven_mechanisms": 3, "actuators": 3, "control_systems": 2,
        "emg": 3, "biosignals": 3, "bioinformatics": 3,
        "open_source": 3, "software_projects": 3, "artificial_intelligence": 3,
        "engineering_education": 3, "pedagogy": 3, "academic_culture": 3,
        "student_agency": 3, "learner_autonomy": 3, "critical_thinking": 3,
        "curiosity_driven_learning": 3, "project_based_learning": 3,
        "hands_on_learning": 3, "educational_interventions": 3,
        "evidence_based_education": 3, "intrinsic_motivation": 2,
        "technical_art": 2, "research_labs": 2, "design": 3,
        "interfaces": 3, "tactile_computing": 3, "physical_computing": 3,
        "philosophy": 2, "psychology": 2, "engineering": 3,
        "computer_architecture": 1,
        "risc_v": 1, "fpga": 1, "nvidia": 1, "arm": 1,
        "apple_silicon": 1, "intel": 1, "semiconductors": 1,
        "computer_engineering": 1, "3d_technology": 2,
    }
    assert first.exclusions == ("influencers", "crime")
    assert first.world_news_appetite == 1
    assert first.local_information == LocalInformationPreferences(
        appetite=3, policy="ordinary", useful_categories=(
            "education", "university", "science_research", "technology_engineering",
            "startups", "maker_spaces", "student_opportunities", "scholarships_grants",
            "conferences_workshops", "public_events", "design_art_culture",
            "civic_infrastructure", "public_services", "local_economy",
        ),
    )

def test_modern_profile_local_utility_and_world_policy(tmp_path: Path):
    path = tmp_path / "mostar.toml"
    path.write_text(
        'city = "Mostar"\n'
        'country_region = "Bosnia and Herzegovina"\n'
        'languages = ["en", "bs", "hr", "sr"]\n'
        'world_news_appetite = 1\n'
        '[reading_time]\nminimum_minutes = 5\ntarget_minutes = 6\nmaximum_minutes = 8\n'
        '[broad_interests]\nbusiness_economy = 0\nlocal_community = 2\n'
        '[specific_interests]\nphilosophy = 3\npsychology = 3\nmysticism = 3\nmindfulness = 1\n'
        '[local_information]\nappetite = 2\npolicy = "ordinary"\n'
        'useful_categories = ["power_outages", "water_outages", "transportation", "weather_warnings"]\n',
        encoding="utf-8",
    )
    profile = load_reader_profile(path)
    assert (profile.city, profile.country_region) == ("Mostar", "Bosnia and Herzegovina")
    assert profile.languages == ("en", "bs", "hr", "sr")
    assert (profile.minimum_reading_minutes, profile.target_reading_minutes, profile.maximum_reading_minutes) == (5, 6, 8)
    assert profile.broad_interests["business_economy"] == 0
    assert profile.broad_interests["local_community"] == 2
    assert profile.specific_interests == {"philosophy": 3, "psychology": 3, "mysticism": 3, "mindfulness": 1}
    assert profile.world_news_appetite == 1
    assert profile.local_information.policy == "ordinary"


def test_compact_historical_profile_keeps_selector_inputs(tmp_path: Path):
    path = tmp_path / "compact.toml"
    path.write_text(
        'target_reading_minutes = 12\n'
        'location = "Kosovo"\n'
        'preferred_sources = ["lab-notes", "hardware-notes"]\n'
        'nearby_regions = ["Balkans"]\n'
        '[interests]\ntechnology = 3\nscience = 2\nrobotics = 3\nworld = 2\n',
        encoding="utf-8",
    )
    profile = load_reader_profile(path)
    assert profile.target_reading_minutes == 12
    assert profile.location == "Kosovo"
    assert profile.interests == {"technology": 3, "science": 2, "robotics": 3, "world": 2}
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
