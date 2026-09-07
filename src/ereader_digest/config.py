from __future__ import annotations

import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import Config, FeedConfig, PublicationConfig, ReaderProfile

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def load_reader_profile(path: str | Path) -> ReaderProfile:
    from .editorial import validate_profile

    with Path(path).open("rb") as file:
        data = tomllib.load(file)
    allowed = {"target_reading_minutes", "location", "interests", "preferred_sources", "nearby_regions", "tools"}
    if set(data) - allowed:
        raise ValueError("unknown reader profile field")
    profile = ReaderProfile(
        target_reading_minutes=_integer(data, "target_reading_minutes", 12, minimum=1),
        location=_text(data, "location"),
        interests=data.get("interests", {}),
        preferred_sources=data.get("preferred_sources", []),
        nearby_regions=data.get("nearby_regions", []),
        tools=data.get("tools", []),
    )
    validate_profile(profile)
    return ReaderProfile(
        profile.target_reading_minutes, profile.location, profile.interests,
        tuple(profile.preferred_sources), tuple(profile.nearby_regions),
        tuple(profile.tools),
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
    return FeedConfig(
        id=feed_id,
        name=_text(value, "name"),
        url=url,
        priority=_integer(value, "priority", 0),
        extract_linked_pages=extract,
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
