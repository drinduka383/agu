from __future__ import annotations

import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import (Config, FeedConfig, LocalInformationPreferences,
                     PublicationConfig, ReaderProfile)
from .profile import compile_reader_profile
from .reading_time import normalize_language_tag

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_HOST_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$"
)


def load_reader_profile(path: str | Path) -> ReaderProfile:
    """Load an agu-owned profile or its compact historical form."""
    with Path(path).open("rb") as file:
        data = tomllib.load(file)
    modern_fields = {
        "city", "country_region", "languages", "reading_time", "broad_interests",
        "specific_interests", "exclusions", "world_news_appetite", "local_information",
        "contextual_interests", "enabled_providers",
    }
    if set(data) & modern_fields:
        allowed = modern_fields | {"preferred_sources", "nearby_regions", "tools"}
        if set(data) - allowed:
            raise ValueError("unknown reader profile field")
        reading = _table(data, "reading_time")
        local = _table(data, "local_information", default={})
        target_minutes = _integer(reading, "target_minutes", 12, minimum=1)
        return compile_reader_profile(
            city=data.get("city"),
            country_region=_text(data, "country_region"),
            languages=tuple(_text_list(data, "languages", required=True)),
            minimum_reading_minutes=_integer(
                reading, "minimum_minutes", target_minutes, minimum=1,
            ),
            target_reading_minutes=target_minutes,
            maximum_reading_minutes=_integer(
                reading, "maximum_minutes", target_minutes, minimum=1,
            ),
            broad_interests=_weight_table(data, "broad_interests"),
            specific_interests=_weight_table(data, "specific_interests"),
            exclusions=tuple(_text_list(data, "exclusions")),
            world_news_appetite=_integer(data, "world_news_appetite", 0, minimum=0, maximum=3),
            local_information=LocalInformationPreferences(
                appetite=_integer(local, "appetite", 0, minimum=0, maximum=3),
                policy=_text(local, "policy", "none"),
                useful_categories=tuple(_text_list(local, "useful_categories")),
            ),
            preferred_sources=tuple(_text_list(data, "preferred_sources")),
            nearby_regions=tuple(_text_list(data, "nearby_regions")),
            tools=tuple(_text_list(data, "tools")),
            contextual_interests=_contextual_table(data),
            enabled_providers=tuple(_text_list(data, "enabled_providers")),
        )

    allowed = {"target_reading_minutes", "location", "interests", "preferred_sources", "nearby_regions", "tools"}
    if set(data) - allowed:
        raise ValueError("unknown reader profile field")
    target = _integer(data, "target_reading_minutes", 12, minimum=1)
    try:
        interests = _weight_table(data, "interests", minimum=1)
    except ValueError as error:
        raise ValueError("interests must map topic names to importance 1, 2, or 3") from error
    world = interests.pop("world", 0)
    return compile_reader_profile(
        city=None,
        country_region=_text(data, "location"),
        languages=("en",),
        minimum_reading_minutes=target,
        target_reading_minutes=target,
        maximum_reading_minutes=target,
        broad_interests={},
        specific_interests=interests,
        exclusions=(),
        world_news_appetite=world,
        local_information=LocalInformationPreferences(),
        preferred_sources=tuple(_text_list(data, "preferred_sources")),
        nearby_regions=tuple(_text_list(data, "nearby_regions")),
        tools=tuple(_text_list(data, "tools")),
    )


def load_config(path: str | Path) -> Config:
    config_path = Path(path).resolve()
    with config_path.open("rb") as file:
        data = tomllib.load(file)

    publication = data.get("publication")
    feeds = data.get("feeds")
    if not isinstance(publication, dict) or not isinstance(feeds, list):
        raise ValueError("config requires [publication] and one or more [[feeds]]")

    base = config_path.parent
    result = Config(
        publication=PublicationConfig(
            title=_text(publication, "title"),
            language=_text(publication, "language", "en"),
            timezone=_text(publication, "timezone", "UTC"),
            hours=_integer(publication, "hours", 24, minimum=1),
            max_items=_integer(publication, "max_items", 12, minimum=1),
            output_dir=_path(base, publication.get("output_dir", "../output")),
            database=_path(base, publication.get("database", "../var/digest.sqlite3")),
            concurrency=_integer(publication, "concurrency", 3, minimum=1, maximum=10),
            connect_timeout_seconds=_number(
                publication, "connect_timeout_seconds", 5.0, minimum=0.1
            ),
            read_timeout_seconds=_number(
                publication, "read_timeout_seconds", 20.0, minimum=0.1
            ),
            max_response_bytes=_integer(
                publication, "max_response_bytes", 5_000_000, minimum=1024
            ),
        ),
        feeds=tuple(_feed(value) for value in feeds),
    )
    if not result.feeds:
        raise ValueError("config requires at least one feed")
    if len({feed.id for feed in result.feeds}) != len(result.feeds):
        raise ValueError("feed IDs must be unique")
    try:
        ZoneInfo(result.publication.timezone)
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"unknown timezone: {result.publication.timezone}") from error
    return result


def _feed(value: object) -> FeedConfig:
    if not isinstance(value, dict):
        raise ValueError("each [[feeds]] entry must be a table")
    feed_id = _text(value, "id")
    if not _ID_RE.fullmatch(feed_id):
        raise ValueError(f"invalid feed id: {feed_id!r}")
    url = _text(value, "url")
    if urlsplit(url).scheme not in {"http", "https"}:
        raise ValueError(f"feed {feed_id!r} URL must use http or https")
    extract = value.get("extract_linked_pages", False)
    if not isinstance(extract, bool):
        raise ValueError(f"feed {feed_id!r} extract_linked_pages must be a boolean")
    trusted_hosts = value.get("trusted_image_hosts", [])
    if not isinstance(trusted_hosts, list):
        raise ValueError(f"feed {feed_id!r} trusted_image_hosts must be a list")
    normalized_hosts: list[str] = []
    for host in trusted_hosts:
        normalized = host.strip().casefold().rstrip(".") if isinstance(host, str) else ""
        if not _HOST_RE.fullmatch(normalized):
            raise ValueError(f"feed {feed_id!r} has invalid trusted image host: {host!r}")
        if normalized not in normalized_hosts:
            normalized_hosts.append(normalized)
    raw_language = value.get("language")
    language: str | None = None
    if raw_language is not None:
        language = normalize_language_tag(raw_language)
        if language is None:
            raise ValueError(f"feed {feed_id!r} has invalid language tag: {raw_language!r}")
    raw_section = value.get("section")
    section: str | None = None
    if raw_section is not None:
        if not isinstance(raw_section, str) or not raw_section.strip():
            raise ValueError(f"feed {feed_id!r} section must be non-empty text")
        section = raw_section.strip()
    topics = tuple(_text_list(value, "topics"))
    return FeedConfig(
        id=feed_id,
        name=_text(value, "name"),
        url=url,
        priority=_integer(value, "priority", 0),
        extract_linked_pages=extract,
        trusted_image_hosts=tuple(normalized_hosts),
        language=language,
        section=section,
        topics=topics,
    )


def _text(values: dict, key: str, default: str | None = None) -> str:
    value = values.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be non-empty text")
    return value.strip()


def _integer(
    values: dict,
    key: str,
    default: int,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    value = values.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{key} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{key} must be at most {maximum}")
    return value


def _number(values: dict, key: str, default: float, minimum: float) -> float:
    value = values.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum:
        raise ValueError(f"{key} must be a number of at least {minimum}")
    return float(value)


def _path(base: Path, value: object) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("configured paths must be non-empty text")
    path = Path(value).expanduser()
    return (base / path).resolve() if not path.is_absolute() else path.resolve()


def _table(values: dict, key: str, default: dict | None = None) -> dict:
    value = values.get(key, default)
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be a table")
    return value


def _weight_table(values: dict, key: str, *, minimum: int = 0) -> dict[str, int]:
    table = values.get(key, {})
    if not isinstance(table, dict):
        raise ValueError(f"{key} must be a table")
    return {topic: _integer(table, topic, 0, minimum=minimum, maximum=3) for topic in table}


def _text_list(values: dict, key: str, *, required: bool = False) -> list[str]:
    result = values.get(key, [])
    if not isinstance(result, list) or any(not isinstance(value, str) or not value.strip() for value in result):
        raise ValueError(f"{key} must be a list of non-empty text")
    if required and not result:
        raise ValueError(f"{key} must not be empty")
    return [value.strip() for value in result]


def _contextual_table(data: dict) -> dict[str, tuple[str, ...]]:
    value = data.get("contextual_interests", {})
    if not isinstance(value, dict) or any(
        not isinstance(topic, str) or not isinstance(terms, list)
        or not terms or any(not isinstance(term, str) or not term.strip() for term in terms)
        for topic, terms in value.items()
    ):
        raise ValueError("contextual_interests must map topics to non-empty lists of terms")
    return {topic: tuple(term.strip() for term in terms) for topic, terms in value.items()}
