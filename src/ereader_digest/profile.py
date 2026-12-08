"""Agu-owned deterministic ReaderProfile loading and compilation."""
from __future__ import annotations

from pathlib import Path
import tomllib
from typing import Mapping

from .models import LocalInformationPreferences, ReaderProfile


def load_reader_profile(path: str | Path) -> ReaderProfile:
    """Load an agu-owned profile TOML (modern or compact historical form)."""
    with Path(path).open("rb") as handle:
        data = tomllib.load(handle)

    def _int(mapping: dict, key: str, default: int, lo: int = 0, hi: int | None = None) -> int:
        val = mapping.get(key, default)
        if isinstance(val, bool) or not isinstance(val, int):
            raise ValueError(f"{key} must be an integer")
        if val < lo or (hi is not None and val > hi):
            raise ValueError(f"{key} out of range")
        return val

    def _str_list(mapping: dict, key: str, *, required: bool = False) -> tuple[str, ...]:
        raw = mapping.get(key, [])
        if not isinstance(raw, list) or any(not isinstance(v, str) or not v.strip() for v in raw):
            raise ValueError(f"{key} must be a list of non-empty text")
        if required and not raw:
            raise ValueError(f"{key} must not be empty")
        return tuple(v.strip() for v in raw)

    def _wtable(mapping: dict, key: str, *, minimum: int = 0) -> dict[str, int]:
        raw = mapping.get(key, {})
        if not isinstance(raw, dict):
            raise ValueError(f"{key} must be a table")
        return {topic: _int(raw, topic, 0, lo=minimum, hi=3) for topic in raw}

    modern_fields = {
        "city", "country_region", "languages", "reading_time", "broad_interests",
        "specific_interests", "exclusions", "world_news_appetite", "local_information",
        "contextual_interests", "enabled_providers",
    }
    if set(data) & modern_fields:
        allowed = modern_fields | {"preferred_sources", "nearby_regions", "tools"}
        if set(data) - allowed:
            raise ValueError("unknown reader profile field")
        reading = data.get("reading_time")
        if not isinstance(reading, dict):
            raise ValueError("reading_time must be a table")
        local = data.get("local_information", {})
        if not isinstance(local, dict):
            raise ValueError("local_information must be a table")
        ctx_raw = data.get("contextual_interests", {})
        if not isinstance(ctx_raw, dict) or any(
            not isinstance(k, str) or not isinstance(v, list) or not v
            or any(not isinstance(t, str) or not t.strip() for t in v)
            for k, v in ctx_raw.items()
        ):
            raise ValueError("contextual_interests must map topics to non-empty lists of terms")
        target_minutes = _int(reading, "target_minutes", 12, lo=1)
        return compile_reader_profile(
            city=data.get("city"),
            country_region=_text(data.get("country_region"), "country_region"),
            languages=_str_list(data, "languages", required=True),
            minimum_reading_minutes=_int(reading, "minimum_minutes", target_minutes, lo=1),
            target_reading_minutes=target_minutes,
            maximum_reading_minutes=_int(reading, "maximum_minutes", target_minutes, lo=1),
            broad_interests=_wtable(data, "broad_interests"),
            specific_interests=_wtable(data, "specific_interests"),
            exclusions=_str_list(data, "exclusions"),
            world_news_appetite=_int(data, "world_news_appetite", 0, lo=0, hi=3),
            local_information=LocalInformationPreferences(
                appetite=_int(local, "appetite", 0, lo=0, hi=3),
                policy=_text(local.get("policy", "none"), "policy"),
                useful_categories=_str_list(local, "useful_categories"),
            ),
            preferred_sources=_str_list(data, "preferred_sources"),
            nearby_regions=_str_list(data, "nearby_regions"),
            tools=_str_list(data, "tools"),
            contextual_interests={k: tuple(t.strip() for t in v) for k, v in ctx_raw.items()},
            enabled_providers=_str_list(data, "enabled_providers"),
        )

    allowed = {"target_reading_minutes", "location", "interests", "preferred_sources", "nearby_regions", "tools"}
    if set(data) - allowed:
        raise ValueError("unknown reader profile field")
    target = _int(data, "target_reading_minutes", 12, lo=1)
    try:
        interests = _wtable(data, "interests", minimum=1)
    except ValueError as error:
        raise ValueError("interests must map topic names to importance 1, 2, or 3") from error
    world = interests.pop("world", 0)
    return compile_reader_profile(
        city=None,
        country_region=_text(data.get("location"), "location"),
        languages=("en",),
        minimum_reading_minutes=target,
        target_reading_minutes=target,
        maximum_reading_minutes=target,
        broad_interests={},
        specific_interests=interests,
        exclusions=(),
        world_news_appetite=world,
        local_information=LocalInformationPreferences(),
        preferred_sources=_str_list(data, "preferred_sources"),
        nearby_regions=_str_list(data, "nearby_regions"),
        tools=_str_list(data, "tools"),
    )


def compile_reader_profile(
    *,
    city: str | None,
    country_region: str,
    languages: tuple[str, ...],
    minimum_reading_minutes: int,
    target_reading_minutes: int,
    maximum_reading_minutes: int,
    broad_interests: Mapping[str, int],
    specific_interests: Mapping[str, int],
    exclusions: tuple[str, ...],
    world_news_appetite: int,
    local_information: LocalInformationPreferences,
    preferred_sources: tuple[str, ...] = (),
    nearby_regions: tuple[str, ...] = (),
    tools: tuple[str, ...] = (),
    contextual_interests: Mapping[str, tuple[str, ...]] | None = None,
    enabled_providers: tuple[str, ...] = (),
) -> ReaderProfile:
    """Normalize explicit agu-owned profile data without applying discovery policy."""
    clean_city = _optional_text(city, "city")
    clean_country = _text(country_region, "country_region")
    clean_languages = _labels(languages, "languages", required=True)
    clean_exclusions = _labels(exclusions, "exclusions")
    clean_sources = _labels(preferred_sources, "preferred_sources")
    clean_regions = _labels(nearby_regions, "nearby_regions")
    clean_tools = _labels(tools, "tools")
    clean_providers = _labels(enabled_providers, "enabled_providers")
    contextual = {
        _text(topic, "contextual interest topic").casefold(): _labels(values, "contextual interest terms", required=True)
        for topic, values in (contextual_interests or {}).items()
    }

    for label, value in (
        ("minimum_reading_minutes", minimum_reading_minutes),
        ("target_reading_minutes", target_reading_minutes),
        ("maximum_reading_minutes", maximum_reading_minutes),
    ):
        if type(value) is not int or value <= 0:
            raise ValueError(f"{label} must be a positive integer")
    if not minimum_reading_minutes <= target_reading_minutes <= maximum_reading_minutes:
        raise ValueError("reading-time target must be within the configured range")

    broad = _weights(broad_interests, "broad interests")
    specific = _weights(specific_interests, "specific interests")
    world = _weight(world_news_appetite, "world_news_appetite")
    local = _local_information(local_information)

    selector_interests = {topic: level for topic, level in broad.items() if level}
    selector_interests.update((topic, level) for topic, level in specific.items() if level)
    if world:
        selector_interests["world"] = world
    else:
        selector_interests.pop("world", None)

    location = f"{clean_city}, {clean_country}" if clean_city else clean_country
    profile = ReaderProfile(
        target_reading_minutes=target_reading_minutes,
        location=location,
        interests=selector_interests,
        preferred_sources=clean_sources,
        nearby_regions=clean_regions,
        tools=clean_tools,
        city=clean_city,
        country_region=clean_country,
        languages=clean_languages,
        minimum_reading_minutes=minimum_reading_minutes,
        maximum_reading_minutes=maximum_reading_minutes,
        broad_interests=broad,
        specific_interests=specific,
        exclusions=clean_exclusions,
        world_news_appetite=world,
        local_information=local,
        contextual_interests=contextual,
        enabled_providers=clean_providers,
    )
    validate_profile(profile)
    return profile


def validate_profile(profile: ReaderProfile) -> None:
    if type(profile.target_reading_minutes) is not int or profile.target_reading_minutes <= 0:
        raise ValueError("target_reading_minutes must be a positive integer")
    if not isinstance(profile.location, str) or not profile.location.strip():
        raise ValueError("location must be non-empty text")
    if not isinstance(profile.interests, dict) or any(
        not isinstance(topic, str) or not topic.strip()
        or type(level) is not int or level not in (1, 2, 3)
        for topic, level in profile.interests.items()
    ):
        raise ValueError("interests must map topic names to importance 1, 2, or 3")
    if len({topic.strip().casefold() for topic in profile.interests}) != len(profile.interests):
        raise ValueError("interest names must be unique ignoring case and whitespace")
    for values in (profile.preferred_sources, profile.nearby_regions, profile.tools):
        if not isinstance(values, (tuple, list)) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise ValueError("sources, nearby regions, and tools must be lists of non-empty text")


def _local_information(value: LocalInformationPreferences) -> LocalInformationPreferences:
    if not isinstance(value, LocalInformationPreferences):
        raise ValueError("local_information must be LocalInformationPreferences")
    appetite = _weight(value.appetite, "local information appetite")
    if value.policy not in {"ordinary", "utility_only", "exception_only", "none"}:
        raise ValueError("unknown local information policy")
    categories = _labels(value.useful_categories, "useful local information categories")
    return LocalInformationPreferences(appetite, value.policy, categories)


def _weights(values: Mapping[str, int], label: str) -> dict[str, int]:
    if not isinstance(values, Mapping):
        raise ValueError(f"{label} must map topic names to weights")
    result: dict[str, int] = {}
    for raw_topic, level in values.items():
        topic = _text(raw_topic, f"{label} topic").casefold()
        if topic in result:
            raise ValueError(f"{label} topics must be unique ignoring case and whitespace")
        result[topic] = _weight(level, f"{label} weight")
    return result


def _weight(value: int, label: str) -> int:
    if type(value) is not int or value not in range(4):
        raise ValueError(f"{label} must be an integer from 0 to 3")
    return value


def _labels(values: tuple[str, ...], label: str, *, required: bool = False) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)):
        raise ValueError(f"{label} must be a list of non-empty text")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        clean = _text(value, label)
        key = clean.casefold()
        if key not in seen:
            seen.add(key)
            result.append(clean)
    if required and not result:
        raise ValueError(f"{label} must not be empty")
    return tuple(result)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be non-empty text")
    return value.strip()


def _optional_text(value: object, label: str) -> str | None:
    return None if value is None else _text(value, label)
