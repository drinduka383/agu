"""Unified multilingual agu pipeline: continuous direct feeds + optional Kagi + research."""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import tomllib
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .continuity import multilingual_update_claims, new_update_claims, title_tokens, token_jaccard
from .discovery import (
    Budgets,
    TextIndex,
    capture as capture_discovery,
    compile_plan,
    has_term_indexed,
    normalize_snapshot,
    profile_topic_matches,
    terms as profile_terms,
)
from .epub import build_epub, default_output_path
from .extract import extract_linked_pages
from .feeds import FeedResult, fetch_feeds
from .images import embed_article_images, embed_selected_feed_images
from .kagi import (
    canonical_source_url,
    capture_selected_images as capture_kagi_images,
    capture_snapshot as capture_kagi_snapshot,
    load_snapshot as load_kagi_snapshot,
)
from .kobo_sync import KoboSyncStore
from .models import (
    ArticleImage,
    Edition,
    FeedConfig,
    Item,
    LocalInformationPreferences,
    PublicationConfig,
    ReaderProfile,
    Story,
    StoryContentBlock,
)
from .profile import compile_reader_profile, load_reader_profile
from .reading_time import (
    detect_script_language,
    effective_word_count,
    estimate_reading_seconds,
    normalize_language_tag,
    plain_text,
)
from .state import AguState, dedupe_url_key, match_prior_story
from .story_render import (
    editorial_information_value,
    has_ai_mechanism,
    matches_exclusion_term as _matches_exclusion_term,
    morning_item,
    navigation_title,
    profile_relevance,
    rendered_story_cost,
    source_text_is_reusable,
    story_from_signal,
    story_source_label,
)

SNAPSHOT_SCHEMA = 2
SNAPSHOT_KIND = "agu-unified-edition"
SELECTED_IMAGE_CACHE_SCHEMA = 1
SELECTED_IMAGE_CACHE_PATH = Path("selected-images/manifest.json")
_DEFAULT_KAGI_CATEGORIES = ("world", "tech", "science")
_ALL_RESEARCH_SOURCES = frozenset({"arxiv", "openalex", "github", "pubmed", "eric", "plos"})
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s<>\"']+", re.I)
_FEED_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_HOST_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_MAX_UNDATED_PER_FEED = 8
_PASS1_MIN_SCORE = 6.0
_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

_LOCAL_USEFUL_CATEGORY_TERMS: dict[str, tuple[str, ...]] = {
    "education": ("education", "school", "schools", "curriculum", "students", "teachers", "arsim", "shkoll", "nxënës", "student"),
    "university": ("university", "faculty", "campus", "academic", "universiteti", "universitet", "fakultet"),
    "science_research": ("research", "laboratory", "science", "scientific", "study", "kërkim", "shkenc", "laborator"),
    "technology_engineering": ("technology", "engineering", "robotics", "software", "hardware", "tekno", "inxhinier", "robotik"),
    "startups": ("startup", "startups", "incubator", "founder", "venture", "innovation hub", "inovacion"),
    "maker_spaces": ("makerspace", "maker space", "fablab", "hackerspace", "workshop", "prototyping", "prototipim"),
    "student_opportunities": ("fellowship", "internship", "hackathon", "student competition", "exchange program", "bursa", "konkurs"),
    "scholarships_grants": ("scholarship", "scholarships", "grant", "grants", "funding", "bursë", "bursa", "grant"),
    "conferences_workshops": ("conference", "symposium", "workshop", "summit", "lecture", "konferencë", "punëtori"),
    "public_events": ("festival", "exhibition", "concert", "biennale", "public event", "ekspozitë", "festival"),
    "design_art_culture": ("museum", "gallery", "architecture", "theater", "cinema", "heritage", "art", "kultur", "muze", "arkitektur"),
    "civic_infrastructure": ("bridge", "road", "transit", "railway", "power grid", "electricity", "water supply", "heating", "ura", "infrastruktur", "energji", "rrymë", "ujësjellës", "ngrohje"),
    "public_services": ("weather", "frost", "storm", "flood", "hydrometeorological", "hospital", "clinic", "public health", "warning", "mot", "ngrica", "paralajmërim", "spital", "shëndetësi", "komun"),
    "local_economy": ("economy", "economic", "gdp", "inflation", "exports", "investment", "wages", "jobs", "trade", "ekonomi", "paga", "investim", "tregti", "mesataren"),
}
_PARTISAN_POLITICS_TERMS: tuple[str, ...] = (
    "prime minister", "parliament", "election", "coalition", "opposition", "diplomatic",
    "persona non grata", "ambassador", "embassy", "bilateral cooperation", "pretrial detention",
    "indictment", "sanctions", "cabinet reshuffle", "party leader", "political party",
    "constitutional court", "legislative session", "court hearing", "eu commissioner",
    "kuvendi", "kryeministër", "kryeministri", "zgjedhjet", "zgjedhje", "partia", "opozita",
    "koalicioni", "ambasada", "të padëshiruar", "diplomatik", "deputet", "gjykata",
)


@dataclass(frozen=True, slots=True)
class EditionSettings:
    title: str
    timezone: str
    language: str
    languages: tuple[str, ...]
    minimum_minutes: int
    target_minutes: int
    maximum_minutes: int
    lookback_hours: int
    output_dir: Path
    state_db: Path
    fetch_images: bool = True
    strict_licensed_text: bool = False
    max_per_feed: int = 3
    max_per_section: int = 6
    max_article_seconds: int | None = None
    font_scale: float = 1.0
    cover_style: str | None = None
    grayscale_images: bool = False
    concurrency: int = 3
    connect_timeout_seconds: float = 5.0
    read_timeout_seconds: float = 20.0
    max_response_bytes: int = 5_000_000


@dataclass(frozen=True, slots=True)
class KagiProviderConfig:
    enabled: bool = False
    categories: tuple[str, ...] = _DEFAULT_KAGI_CATEGORIES
    language: str = "en"


@dataclass(frozen=True, slots=True)
class ResearchProviderConfig:
    enabled: bool = False
    sources: tuple[str, ...] = ("arxiv", "openalex", "github", "pubmed", "eric", "plos")
    window_days: int = 14
    request_delay: float = 1.0


@dataclass(frozen=True, slots=True)
class AguConfig:
    edition: EditionSettings
    profile: ReaderProfile
    feeds: tuple[FeedConfig, ...]
    kagi: KagiProviderConfig = KagiProviderConfig()
    research: ResearchProviderConfig = ResearchProviderConfig()
    kobo_state_dir: Path | None = None
    kobo_keep_latest: int | None = None
    profile_name: str = "agu"


@dataclass(frozen=True, slots=True)
class UnifiedCandidate:
    story_key: str
    provider: str
    provider_kind: Literal["feed", "kagi", "research"]
    source_id: str
    source_name: str
    section: str
    title: str
    language: str
    canonical_url: str | None
    source_urls: tuple[str, ...]
    doi: str | None
    published_at: datetime | None
    publication_date_display: str | None
    body_xhtml: str
    plain_text: str
    image: ArticleImage | None
    reading_seconds: int
    effective_words: int
    update_claims: tuple[dict[str, object], ...]
    content_hash: str
    base_priority: float
    topics: tuple[str, ...] = ()
    is_local: bool = False
    fresh_since_kagi_batch: bool = False
    merged_providers: tuple[str, ...] = ()
    raw_story: Story | None = None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _require_table(parent: dict[str, Any], key: str, label: str | None = None) -> dict[str, Any]:
    val = parent.get(key, {})
    if not isinstance(val, dict):
        raise ValueError(f"[{label or key}] must be a table")
    return val


def _resolve_path(base: Path, raw: object, default: str) -> Path:
    value = default if raw is None else raw
    if not isinstance(value, str) or not value.strip():
        raise ValueError("configured path must be non-empty text")
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def _int_opt(table: dict[str, Any], key: str, default: int, *, minimum: int = 0, maximum: int | None = None) -> int:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    if value < minimum:
        raise ValueError(f"{key} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{key} must be at most {maximum}")
    return value


def _bool_opt(table: dict[str, Any], key: str, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be a boolean")
    return value


def _float_opt(table: dict[str, Any], key: str, default: float, *, minimum: float = 0.0) -> float:
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) < minimum:
        raise ValueError(f"{key} must be a number of at least {minimum}")
    return float(value)


def _str_list(table: dict[str, Any], key: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
    raw = table.get(key)
    if raw is None:
        return default
    if not isinstance(raw, list) or any(not isinstance(item, str) or not item.strip() for item in raw):
        raise ValueError(f"{key} must be a list of non-empty strings")
    return tuple(dict.fromkeys(item.strip() for item in raw))


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _display_date(value: datetime | None) -> str | None:
    return f"{value.day} {_MONTHS[value.month - 1]} {value.year}" if value is not None else None


def _base_lang(tag: str | None) -> str:
    return tag.split("-", 1)[0].casefold() if tag else "en"


def _feed(value: object) -> FeedConfig:
    if not isinstance(value, dict):
        raise ValueError("each [[feeds]] entry must be a table")
    raw_id = value.get("id")
    if not isinstance(raw_id, str) or not _FEED_ID_RE.fullmatch(raw_id.strip()):
        raise ValueError(f"invalid feed id: {raw_id!r}")
    feed_id = raw_id.strip()
    name = value.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"feed {feed_id!r} name must be non-empty text")
    url = value.get("url")
    if not isinstance(url, str) or urlsplit(url.strip()).scheme not in {"http", "https"}:
        raise ValueError(f"feed {feed_id!r} URL must use http or https")
    raw_hosts = value.get("trusted_image_hosts", [])
    if not isinstance(raw_hosts, list):
        raise ValueError(f"feed {feed_id!r} trusted_image_hosts must be a list")
    hosts: list[str] = []
    for host in raw_hosts:
        norm = host.strip().casefold().rstrip(".") if isinstance(host, str) else ""
        if not _HOST_RE.fullmatch(norm):
            raise ValueError(f"feed {feed_id!r} has invalid trusted image host: {host!r}")
        if norm not in hosts:
            hosts.append(norm)
    raw_lang = value.get("language")
    language = normalize_language_tag(raw_lang) if raw_lang is not None else None
    if raw_lang is not None and language is None:
        raise ValueError(f"feed {feed_id!r} has invalid language tag: {raw_lang!r}")
    raw_sec = value.get("section")
    if raw_sec is not None and (not isinstance(raw_sec, str) or not raw_sec.strip()):
        raise ValueError(f"feed {feed_id!r} section must be non-empty text")
    return FeedConfig(
        id=feed_id, name=name.strip(), url=url.strip(),
        priority=_int_opt(value, "priority", 0),
        extract_linked_pages=_bool_opt(value, "extract_linked_pages", False),
        trusted_image_hosts=tuple(hosts), language=language,
        section=raw_sec.strip() if isinstance(raw_sec, str) else None,
        topics=_str_list(value, "topics"),
    )


def load_agu_config(path: str | Path) -> AguConfig:
    """Load a unified self-hosted agu.toml configuration."""
    config_path = Path(path).resolve()
    with config_path.open("rb") as handle:
        data = tomllib.load(handle)
    if not isinstance(data, dict):
        raise ValueError("agu config must be a TOML table")
    base = config_path.parent

    ed = _require_table(data, "edition")
    timezone = str(ed.get("timezone", "UTC")).strip()
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"unknown timezone: {timezone}") from error

    primary_lang = normalize_language_tag(str(ed.get("language", "en")))
    if not primary_lang:
        raise ValueError("edition.language must be a valid BCP-47 language tag")
    raw_langs = _str_list(ed, "languages", default=(primary_lang,))
    languages = tuple(tag for raw in raw_langs if (tag := normalize_language_tag(raw)) is not None)
    if len(languages) != len(raw_langs) or not languages:
        raise ValueError("edition.languages must contain valid BCP-47 language tags")

    target_min = _int_opt(ed, "target_minutes", 11, minimum=1)
    min_min = _int_opt(ed, "minimum_minutes", min(8, target_min), minimum=1)
    max_min = _int_opt(ed, "maximum_minutes", max(target_min, target_min + 3), minimum=1)
    if not min_min <= target_min <= max_min:
        raise ValueError("edition reading minutes must satisfy minimum <= target <= maximum")
    font_scale = _float_opt(ed, "font_scale", 1.0, minimum=0.5)
    if font_scale > 3.0:
        raise ValueError("font_scale must be at most 3.0")

    raw_cover = str(ed.get("cover_style", "") or "").strip().lower()
    if raw_cover in {"", "none"}:
        cover_style: str | None = None
    elif raw_cover in {"aperture", "broadsheet"}:
        cover_style = "aperture"
    else:
        raise ValueError("edition.cover_style must be 'none' or 'aperture'")

    edition = EditionSettings(
        title=str(ed.get("title", "agu")).strip() or "agu", timezone=timezone,
        language=primary_lang, languages=languages,
        minimum_minutes=min_min, target_minutes=target_min, maximum_minutes=max_min,
        lookback_hours=_int_opt(ed, "lookback_hours", 36, minimum=1, maximum=720),
        output_dir=_resolve_path(base, ed.get("output_dir"), "output"),
        state_db=_resolve_path(base, ed.get("state_db"), "var/agu.sqlite3"),
        fetch_images=_bool_opt(ed, "fetch_images", True),
        strict_licensed_text=_bool_opt(ed, "strict_licensed_text", False),
        max_per_feed=_int_opt(ed, "max_per_feed", 3, minimum=1),
        max_per_section=_int_opt(ed, "max_per_section", 6, minimum=1),
        max_article_seconds=_int_opt(ed, "max_article_seconds", 240, minimum=30) if "max_article_seconds" in ed else None,
        font_scale=font_scale, cover_style=cover_style,
        grayscale_images=_bool_opt(ed, "grayscale_images", False),
        concurrency=_int_opt(ed, "concurrency", 3, minimum=1, maximum=10),
        connect_timeout_seconds=_float_opt(ed, "connect_timeout_seconds", 5.0, minimum=0.1),
        read_timeout_seconds=_float_opt(ed, "read_timeout_seconds", 20.0, minimum=0.1),
        max_response_bytes=_int_opt(ed, "max_response_bytes", 5_000_000, minimum=1024),
    )

    prof = _require_table(data, "profile")
    profile_name = config_path.stem
    if "path" in prof:
        profile_path = _resolve_path(base, prof["path"], "")
        profile, profile_name = load_reader_profile(profile_path), profile_path.stem
    elif prof:
        loc = _require_table(prof, "local_information", "profile.local_information")
        profile = compile_reader_profile(
            city=prof.get("city"), country_region=str(prof.get("country_region") or "World"),
            languages=_str_list(prof, "languages", default=edition.languages),
            minimum_reading_minutes=edition.minimum_minutes, target_reading_minutes=edition.target_minutes,
            maximum_reading_minutes=edition.maximum_minutes,
            broad_interests=prof.get("broad_interests", {}), specific_interests=prof.get("specific_interests", {}),
            exclusions=_str_list(prof, "exclusions"),
            world_news_appetite=_int_opt(prof, "world_news_appetite", 1, minimum=0, maximum=3),
            local_information=LocalInformationPreferences(
                appetite=_int_opt(loc, "appetite", 0, minimum=0, maximum=3),
                policy=str(loc.get("policy", "none")),
                useful_categories=_str_list(loc, "useful_categories"),
            ),
            preferred_sources=_str_list(prof, "preferred_sources"),
            nearby_regions=_str_list(prof, "nearby_regions"),
            tools=_str_list(prof, "tools"),
            contextual_interests=prof.get("contextual_interests"),
        )
    else:
        profile = compile_reader_profile(
            city=None, country_region="World", languages=edition.languages,
            minimum_reading_minutes=edition.minimum_minutes, target_reading_minutes=edition.target_minutes,
            maximum_reading_minutes=edition.maximum_minutes,
            broad_interests={"world_affairs": 1, "technology": 1, "science": 1},
            specific_interests={}, exclusions=(), world_news_appetite=1,
            local_information=LocalInformationPreferences(),
        )

    feeds_raw = data.get("feeds", [])
    if not isinstance(feeds_raw, list):
        raise ValueError("[[feeds]] must be an array of tables")
    feeds = tuple(_feed(entry) for entry in feeds_raw)
    if len({f.id for f in feeds}) != len(feeds):
        raise ValueError("feed IDs must be unique")

    providers = _require_table(data, "providers")
    kagi_raw = _require_table(providers, "kagi", "providers.kagi")
    kagi = KagiProviderConfig(
        enabled=_bool_opt(kagi_raw, "enabled", False),
        categories=_str_list(kagi_raw, "categories", default=_DEFAULT_KAGI_CATEGORIES),
        language=normalize_language_tag(str(kagi_raw.get("language", edition.language))) or "en",
    )

    res_raw = _require_table(providers, "research", "providers.research")
    sources = _str_list(res_raw, "sources", default=("arxiv", "openalex", "github", "pubmed", "eric", "plos"))
    if unknown := set(sources) - _ALL_RESEARCH_SOURCES:
        raise ValueError("unknown research provider(s): " + ", ".join(sorted(unknown)))
    research = ResearchProviderConfig(
        enabled=_bool_opt(res_raw, "enabled", False), sources=sources,
        window_days=_int_opt(res_raw, "window_days", 14, minimum=1, maximum=90),
        request_delay=_float_opt(res_raw, "request_delay", 1.0, minimum=0.0),
    )

    kobo_raw = _require_table(data, "kobo")
    kobo_state_dir = _resolve_path(base, kobo_raw["state_dir"], "") if kobo_raw.get("state_dir") else None
    kobo_keep_latest = _int_opt(kobo_raw, "keep_latest", 14, minimum=1) if "keep_latest" in kobo_raw else None

    if not feeds and not kagi.enabled and not research.enabled:
        raise ValueError("enable at least one source: [[feeds]], [providers.kagi], or [providers.research]")

    return AguConfig(
        edition=edition, profile=profile, feeds=feeds, kagi=kagi, research=research,
        kobo_state_dir=kobo_state_dir, kobo_keep_latest=kobo_keep_latest, profile_name=profile_name,
    )


def _publication_config(edition: EditionSettings) -> PublicationConfig:
    return PublicationConfig(
        title=edition.title, language=edition.language, timezone=edition.timezone,
        hours=edition.lookback_hours, max_items=200, output_dir=edition.output_dir,
        database=edition.state_db, concurrency=edition.concurrency,
        connect_timeout_seconds=edition.connect_timeout_seconds,
        read_timeout_seconds=edition.read_timeout_seconds,
        max_response_bytes=edition.max_response_bytes,
        title_page_title=edition.title, font_scale=edition.font_scale,
        cover_style=edition.cover_style, grayscale_images=edition.grayscale_images,
    )


def _image_record_fields(image: ArticleImage, sha: str) -> dict[str, Any]:
    return {
        "source_url": image.source_url, "alt": image.alt, "caption": image.caption,
        "media_type": image.media_type, "width": image.width, "height": image.height,
        "credit": image.credit, "source_page_url": image.source_page_url, "sha256": sha,
    }


def _read_image_record(entry: dict[str, Any], root: Path, path_key: str, *, strict_media_type: bool = False) -> ArticleImage:
    rel = Path(str(entry[path_key]))
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"snapshot image path is unsafe: {rel}")
    data = (root / rel).read_bytes()
    if entry.get("sha256") and _sha256(data) != entry["sha256"]:
        raise ValueError(f"snapshot image checksum mismatch: {rel}")
    if strict_media_type and entry.get("media_type") not in {"image/jpeg", "image/png"}:
        raise ValueError(f"unsupported cached image media type: {entry.get('media_type')}")
    return ArticleImage(
        source_url=str(entry["source_url"]), alt=str(entry.get("alt", "")),
        caption=str(entry.get("caption", "")), data=data, media_type=str(entry["media_type"]),
        width=int(entry.get("width", 0)), height=int(entry.get("height", 0)),
        credit=str(entry.get("credit", "")), source_page_url=entry.get("source_page_url"),
    )


def _serialize_item(item: Item, snapshot_dir: Path) -> dict[str, Any]:
    image_record: dict[str, Any] | None = None
    if item.image and item.image.data:
        rel = item.image.href
        target = snapshot_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(item.image.data)
        image_record = {**_image_record_fields(item.image, _sha256(item.image.data)), "file": rel}
    return {
        "key": item.key, "source_id": item.source_id, "source_name": item.source_name,
        "source_priority": item.source_priority, "source_item_id": item.source_item_id,
        "canonical_url": item.canonical_url, "title": item.title, "author": item.author,
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "first_seen_at": item.first_seen_at.isoformat(), "body_xhtml": item.body_xhtml,
        "has_full_feed_content": item.has_full_feed_content,
        "estimated_reading_minutes": item.estimated_reading_minutes,
        "section": item.section, "language": item.language, "image": image_record,
    }


def _deserialize_item(row: dict[str, Any], snapshot_dir: Path) -> Item:
    raw_img = row.get("image")
    image = _read_image_record(raw_img, snapshot_dir, "file") if isinstance(raw_img, dict) and raw_img.get("file") else None
    return Item(
        key=str(row["key"]), source_id=str(row["source_id"]), source_name=str(row["source_name"]),
        source_priority=int(row.get("source_priority", 0)), source_item_id=row.get("source_item_id"),
        canonical_url=row.get("canonical_url"), title=str(row["title"]), author=row.get("author"),
        published_at=_parse_iso(row.get("published_at")),
        first_seen_at=_parse_iso(row.get("first_seen_at")) or datetime.now(UTC),
        body_xhtml=str(row.get("body_xhtml", "")),
        has_full_feed_content=bool(row.get("has_full_feed_content", False)),
        estimated_reading_minutes=int(row.get("estimated_reading_minutes", 1)),
        image=image, section=row.get("section"), language=row.get("language"),
    )


def _capture_feeds_sync(config: AguConfig, state: AguState, now: datetime, *, update_cache: bool) -> tuple[tuple[Item, ...], list[dict[str, Any]], int]:
    if not config.feeds:
        return (), [], 0
    pub = _publication_config(config.edition)
    results: tuple[FeedResult, ...] = asyncio.run(fetch_feeds(config.feeds, state.source_states(), pub, now))
    if update_cache:
        state.save_feed_results(results, now)
    feed_by_id = {f.id: f for f in config.feeds}
    cutoff = now - timedelta(hours=config.edition.lookback_hours)
    fresh_items: list[Item] = []
    health: list[dict[str, Any]] = []
    for result in results:
        health.append({
            "feed_id": result.feed.id, "name": result.feed.name, "url": result.feed.url,
            "language": result.feed.language, "section": result.feed.section,
            "not_modified": result.not_modified, "entry_count": len(result.items), "error": result.error,
        })
        undated_kept = 0
        for item in result.items:
            if (item.published_at or item.first_seen_at) > now + timedelta(minutes=15):
                continue
            if item.published_at is not None and item.published_at < cutoff:
                continue
            if item.published_at is None:
                undated_kept += 1
                if undated_kept > _MAX_UNDATED_PER_FEED:
                    continue
            fresh_items.append(item)

    extracted, article_failures = asyncio.run(extract_linked_pages(tuple(fresh_items), feed_by_id, pub))
    if config.edition.fetch_images and extracted:
        extracted = asyncio.run(embed_article_images(extracted, feed_by_id, pub))
    return tuple(morning_item(item) for item in extracted), health, article_failures


def capture_unified_snapshot(
    config: AguConfig,
    destination: Path,
    state: AguState,
    *,
    as_of: datetime | None = None,
    update_feed_cache: bool = True,
) -> Path:
    """Capture all enabled providers into one immutable, checksum-verified snapshot directory."""
    destination = Path(destination)
    staging = destination.with_name(destination.name + ".tmp")
    if destination.exists() or staging.exists():
        raise FileExistsError(f"snapshot path already exists: {destination if destination.exists() else staging}")

    now = (as_of or datetime.now(UTC)).astimezone(UTC)
    staging.mkdir(parents=True)
    try:
        state_input_path = staging / "state-input.json"
        _atomic_json(state_input_path, state.continuity_snapshot())

        feed_items, feed_health, article_failures = _capture_feeds_sync(config, state, now, update_cache=update_feed_cache)
        feeds_path = staging / "feeds.json"
        _atomic_json(feeds_path, {
            "captured_at": now.isoformat(), "feed_health": feed_health,
            "article_failures": article_failures, "items": [_serialize_item(i, staging) for i in feed_items],
        })

        kagi_rel, kagi_sha, kagi_error = None, None, None
        if config.kagi.enabled:
            try:
                capture_kagi_snapshot(
                    config.kagi.categories, staging / "kagi",
                    language=config.kagi.language, timeout_seconds=config.edition.read_timeout_seconds,
                )
                kagi_rel = "kagi/manifest.json"
                kagi_sha = _sha256((staging / kagi_rel).read_bytes())
            except Exception as error:
                kagi_error = f"{type(error).__name__}: {error}"

        disc_rel, disc_sha, research_errors = None, None, []
        if config.research.enabled and (wanted := tuple(sorted(set(config.research.sources) & _ALL_RESEARCH_SOURCES))):
            try:
                plan = compile_plan(
                    replace(config.profile, enabled_providers=wanted), now,
                    hours=min(720, config.research.window_days * 24), budgets=Budgets(),
                )
                asyncio.run(capture_discovery(plan, staging / "discovery.json", enrich_pages=False))
                disc_rel = "discovery.json"
                disc_sha = _sha256((staging / disc_rel).read_bytes())
            except Exception as error:
                research_errors.append(f"discovery: {type(error).__name__}: {error}")

        _atomic_json(staging / "manifest.json", {
            "schema": SNAPSHOT_SCHEMA, "kind": SNAPSHOT_KIND,
            "created_at": now.isoformat(), "timezone": config.edition.timezone,
            "state_input_file": "state-input.json", "state_input_sha256": _sha256(state_input_path.read_bytes()),
            "feeds_file": "feeds.json", "feeds_sha256": _sha256(feeds_path.read_bytes()),
            "kagi_manifest": kagi_rel, "kagi_manifest_sha256": kagi_sha, "kagi_error": kagi_error,
            "discovery_file": disc_rel, "discovery_sha256": disc_sha, "research_errors": research_errors,
        })
        staging.rename(destination)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging)
        raise
    return destination


def _extract_doi(story: Story) -> str | None:
    for prov in story.provenance:
        for key, value in prov.record_metadata:
            if key.casefold() == "doi" and (match := _DOI_RE.search(value)):
                return match.group(0).rstrip(".,;:").casefold()
    for item in story.source_items:
        if item.canonical_url and "doi.org/" in item.canonical_url.casefold():
            return item.canonical_url.rsplit("/", 1)[-1].casefold()
    return None


def _feed_item_to_candidate(
    item: Item,
    feed: FeedConfig | None,
    *,
    default_language: str,
    kagi_batch_created_at: datetime | None,
    strict_licensed_text: bool,
) -> UnifiedCandidate:
    canon = canonical_source_url(item.canonical_url) if item.canonical_url else None
    body_xhtml = f"<p>{html.escape(item.source_name)}: linked article metadata only.</p>" if strict_licensed_text else item.body_xhtml
    body_plain = plain_text(body_xhtml)
    placeholder = body_plain in {
        "No article text was provided by this feed.",
        "No readable article text was provided by this feed.",
    }
    language = (
        normalize_language_tag(item.language)
        or (normalize_language_tag(feed.language) if feed else None)
        or detect_script_language(f"{item.title} {body_plain}", fallback=default_language)
    )
    section = item.section or (feed.section if feed else None) or item.source_name
    display_date = item.publication_date_display or _display_date(item.published_at)
    caption = item.image.caption if item.image and item.image.data else ""
    cost = estimate_reading_seconds(f"{item.title} {item.source_name} {display_date or ''} {body_plain} {caption} Read original", words_per_minute=200)
    is_local = section.casefold() in {"local", "city", "regional"} or (feed is not None and any(t.casefold() == "local" for t in feed.topics))
    return UnifiedCandidate(
        story_key=f"feed:{item.source_id}:{item.key}", provider=f"feed:{item.source_id}",
        provider_kind="feed", source_id=item.source_id, source_name=item.source_name,
        section=section, title=item.title, language=language, canonical_url=canon,
        source_urls=(canon,) if canon else (), doi=None, published_at=item.published_at,
        publication_date_display=display_date, body_xhtml=body_xhtml, plain_text=body_plain,
        image=item.image, reading_seconds=cost,
        effective_words=0 if placeholder else effective_word_count(f"{item.title} {body_plain}"),
        update_claims=tuple(multilingual_update_claims(f"{item.title}. {body_plain}", language)),
        content_hash=_sha256(f"{item.title}\n{body_xhtml}".encode("utf-8")),
        base_priority=float(item.source_priority), topics=feed.topics if feed else (), is_local=is_local,
        fresh_since_kagi_batch=bool(kagi_batch_created_at and item.published_at and item.published_at > kagi_batch_created_at),
        merged_providers=(f"feed:{item.source_id}",),
    )


def _story_to_candidate(
    story: Story,
    *,
    provider_kind: Literal["kagi", "research"],
    default_language: str,
    kagi_batch_created_at: datetime | None,
    strict_licensed_text: bool,
    local_places: tuple[str, ...] = (),
) -> UnifiedCandidate:
    provider = story.provenance[0].source_system if story.provenance else provider_kind
    metadata = dict(story.provenance[0].record_metadata) if story.provenance else {}
    working = (
        replace(story, content_blocks=(), image_candidates=())
        if strict_licensed_text and provider_kind == "research" and not source_text_is_reusable(provider, metadata)
        else story
    )
    source_name = story_source_label(working, provider_kind)
    cost, body_xhtml = rendered_story_cost(working, source_name=source_name)
    body_plain = plain_text(body_xhtml)
    language = normalize_language_tag(working.language) or detect_script_language(f"{working.title} {body_plain}", fallback=default_language)
    urls = tuple(sorted({canon for i in working.source_items if i.canonical_url and (canon := canonical_source_url(i.canonical_url))}))
    section = (
        next((p.group_label for p in working.provenance if p.group_label), None) if provider_kind == "kagi" else "Research & Releases"
    ) or "News"
    is_local = working.scope == "local" or (provider_kind == "kagi" and section.casefold() in {p.casefold() for p in local_places if p})
    if provider_kind == "kagi" and is_local:
        section = "Local"
    published = working.published_at if working.source_items else None
    rank = working.provenance[0].provider_rank if working.provenance else None
    base_priority = max(0.0, 2.0 - (rank - 1) * 0.15) if isinstance(rank, int) and rank > 0 else 0.5
    return UnifiedCandidate(
        story_key=working.id, provider=provider, provider_kind=provider_kind,
        source_id=provider, source_name=source_name, section=section, title=working.title,
        language=language, canonical_url=urls[0] if urls else None, source_urls=urls,
        doi=_extract_doi(working), published_at=published,
        publication_date_display=metadata.get("publication_date_display") or _display_date(published),
        body_xhtml=body_xhtml, plain_text=body_plain,
        image=next((img for img in working.image_candidates if img.data), None),
        reading_seconds=cost, effective_words=effective_word_count(f"{working.title} {body_plain}"),
        update_claims=tuple(multilingual_update_claims(f"{working.title}. {body_plain}", language)),
        content_hash=_sha256(f"{working.title}\n{body_xhtml}".encode("utf-8")),
        base_priority=base_priority, topics=working.topics, is_local=is_local,
        fresh_since_kagi_batch=bool(provider_kind != "kagi" and kagi_batch_created_at and published and published > kagi_batch_created_at),
        merged_providers=(provider,), raw_story=working,
    )


def _load_selected_feed_image_cache(root: Path) -> dict[str, ArticleImage]:
    manifest_path = root / SELECTED_IMAGE_CACHE_PATH
    if not manifest_path.exists():
        return {}
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if payload.get("schema") != SELECTED_IMAGE_CACHE_SCHEMA or not isinstance(payload.get("entries"), dict):
        raise ValueError("unsupported selected image cache format")
    return {
        str(k): _read_image_record(e, root, "path", strict_media_type=True)
        for k, e in payload["entries"].items()
        if isinstance(e, dict) and e.get("status") == "embedded"
    }


def _save_selected_feed_images(root: Path, embedded: dict[str, ArticleImage]) -> None:
    if not embedded:
        return
    manifest_path = root / SELECTED_IMAGE_CACHE_PATH
    entries: dict[str, dict[str, Any]] = {}
    if manifest_path.exists():
        existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(existing.get("entries"), dict):
            entries = dict(existing["entries"])
    for story_key, image in embedded.items():
        if not image.data or image.media_type not in {"image/jpeg", "image/png"}:
            continue
        digest = _sha256(image.data)
        rel = Path("selected-images") / f"{digest}.{'jpg' if image.media_type == 'image/jpeg' else 'png'}"
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(image.data)
            tmp.replace(target)
        entries[story_key] = {"status": "embedded", "path": rel.as_posix(), **_image_record_fields(image, digest)}
    _atomic_json(manifest_path, {"schema": SELECTED_IMAGE_CACHE_SCHEMA, "entries": entries})


def load_unified_snapshot(snapshot_dir: Path, config: AguConfig) -> tuple[list[UnifiedCandidate], dict[str, Any], dict[str, Any]]:
    """Load and verify an immutable snapshot directory without any network access."""
    root = Path(snapshot_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != SNAPSHOT_SCHEMA or manifest.get("kind") != SNAPSHOT_KIND:
        raise ValueError(f"unsupported unified snapshot at {root}")

    def _verify(rel: str, expected_sha: str) -> Path:
        target = root / rel
        if _sha256(target.read_bytes()) != expected_sha:
            raise ValueError(f"snapshot checksum mismatch: {rel}")
        return target

    prior_state = json.loads(_verify(str(manifest["state_input_file"]), str(manifest["state_input_sha256"])).read_text(encoding="utf-8"))
    feeds_data = json.loads(_verify(str(manifest["feeds_file"]), str(manifest["feeds_sha256"])).read_text(encoding="utf-8"))

    kagi_batch_id, kagi_batch_created_at, kagi_stories = None, None, ()
    if manifest.get("kagi_manifest"):
        _verify(str(manifest["kagi_manifest"]), str(manifest["kagi_manifest_sha256"]))
        kagi_corpus = load_kagi_snapshot(root / "kagi")
        kagi_batch_id, kagi_batch_created_at, kagi_stories = kagi_corpus.batch_id, kagi_corpus.created_at, kagi_corpus.stories

    selected_imgs = _load_selected_feed_image_cache(root)
    feed_by_id = {f.id: f for f in config.feeds}
    candidates: list[UnifiedCandidate] = []
    for row in feeds_data.get("items", ()):
        item = _deserialize_item(row, root)
        skey = f"feed:{item.source_id}:{item.key}"
        if (item.image is None or not item.image.data) and skey in selected_imgs:
            item = replace(item, image=selected_imgs[skey])
        candidates.append(_feed_item_to_candidate(
            item, feed_by_id.get(item.source_id), default_language=config.edition.language,
            kagi_batch_created_at=kagi_batch_created_at, strict_licensed_text=config.edition.strict_licensed_text,
        ))

    local_places = tuple(p for p in (config.profile.city, config.profile.country_region, *config.profile.nearby_regions) if p)
    for story in kagi_stories:
        candidates.append(_story_to_candidate(
            story, provider_kind="kagi", default_language=config.edition.language,
            kagi_batch_created_at=kagi_batch_created_at, strict_licensed_text=config.edition.strict_licensed_text,
            local_places=local_places,
        ))

    captured_at = _parse_iso(manifest.get("created_at")) or datetime.now(UTC)
    if manifest.get("discovery_file"):
        disc_payload = json.loads(_verify(str(manifest["discovery_file"]), str(manifest["discovery_sha256"])).read_text(encoding="utf-8"))
        for signal in normalize_snapshot(disc_payload):
            try:
                story = story_from_signal(signal, captured_at)
                if not config.edition.strict_licensed_text and signal.text.strip() and not story.content_blocks:
                    story = replace(story, content_blocks=(StoryContentBlock("summary", signal.text.strip()),))
                candidates.append(_story_to_candidate(
                    story, provider_kind="research", default_language=config.edition.language,
                    kagi_batch_created_at=kagi_batch_created_at, strict_licensed_text=config.edition.strict_licensed_text,
                ))
            except ValueError:
                continue

    meta = {
        "snapshot_path": str(root.resolve()), "captured_at": captured_at.isoformat(),
        "kagi_batch_id": kagi_batch_id,
        "kagi_batch_created_at": kagi_batch_created_at.isoformat() if kagi_batch_created_at else None,
        "kagi_error": manifest.get("kagi_error"), "research_errors": manifest.get("research_errors", []),
        "feed_health": feeds_data.get("feed_health", []), "article_failures": feeds_data.get("article_failures", 0),
    }
    return candidates, prior_state, meta


def deduplicate_candidates(
    candidates: list[UnifiedCandidate],
    preferred_languages: tuple[str, ...],
) -> tuple[list[UnifiedCandidate], list[dict[str, Any]]]:
    """Merge cross-provider duplicates via connected components (permutation-invariant)."""
    preferred_non_en = {_base_lang(lang) for lang in preferred_languages if _base_lang(lang) != "en"}
    n = len(candidates)
    if n <= 1:
        return list(candidates), []

    tokens_list: list[frozenset[str]] = []
    timestamps: list[float | None] = []
    by_doi: dict[str, list[int]] = {}
    by_url: dict[str, list[int]] = {}
    by_token: dict[str, list[int]] = {}

    for idx, c in enumerate(candidates):
        c_tokens = title_tokens(c.title)
        tokens_list.append(c_tokens)
        timestamps.append(c.published_at.timestamp() if c.published_at else None)
        if c.doi:
            by_doi.setdefault(c.doi.casefold(), []).append(idx)
        for u in {norm for url in (c.canonical_url, *c.source_urls) if (norm := dedupe_url_key(url))}:
            by_url.setdefault(u, []).append(idx)
        if len(c_tokens) >= 3:
            for tok in c_tokens:
                by_token.setdefault(tok, []).append(idx)

    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for idxs in (*by_doi.values(), *by_url.values()):
        for other in idxs[1:]:
            _union(idxs[0], other)

    for i, c_tokens in enumerate(tokens_list):
        if len(c_tokens) < 3:
            continue
        shared_counts: Counter[int] = Counter()
        for tok in c_tokens:
            for j in by_token[tok]:
                if j > i:
                    shared_counts[j] += 1
        c_ts = timestamps[i]
        for j, shared in shared_counts.items():
            if shared < 3 or _find(i) == _find(j):
                continue
            m_ts = timestamps[j]
            if c_ts is not None and m_ts is not None and abs(c_ts - m_ts) > 48 * 3600:
                continue
            if token_jaccard(c_tokens, tokens_list[j]) >= 0.60 or shared / min(len(c_tokens), len(tokens_list[j])) >= 0.75:
                _union(i, j)

    grouped: dict[int, list[UnifiedCandidate]] = {}
    for idx, c in enumerate(candidates):
        grouped.setdefault(_find(idx), []).append(c)

    def _winner_key(c: UnifiedCandidate) -> tuple[int, int, int, float, str]:
        orig_lang = int(c.provider_kind == "feed" and _base_lang(c.language) in preferred_non_en and c.effective_words >= 25)
        fresh = int(c.provider_kind == "feed" and c.fresh_since_kagi_batch and c.effective_words >= 25)
        richness = min(c.effective_words, 500) + (60 if c.image and c.image.data else 0)
        return (orig_lang, fresh, richness, c.base_priority, c.story_key)

    merged: list[UnifiedCandidate] = []
    notes: list[dict[str, Any]] = []
    for group in grouped.values():
        if len(group) == 1:
            merged.append(group[0])
            continue
        winner = max(group, key=_winner_key)
        all_urls = tuple(sorted({u for m in group for u in (m.canonical_url, *m.source_urls) if u}))
        all_providers = tuple(sorted({m.provider for m in group}))
        doi = winner.doi or next((m.doi for m in sorted(group, key=lambda m: m.story_key) if m.doi), None)
        merged.append(replace(
            winner, source_urls=all_urls, merged_providers=all_providers,
            fresh_since_kagi_batch=any(m.fresh_since_kagi_batch for m in group), doi=doi,
        ))
        notes.append({
            "kept_story_key": winner.story_key, "kept_provider": winner.provider,
            "kept_language": winner.language, "merged_providers": list(all_providers), "title": winner.title,
        })
    return merged, notes


def _local_civic_adjustment(
    text_idx: TextIndex, *, title_idx: TextIndex, is_local: bool, local_hit: bool,
    profile: ReaderProfile, has_specific_match: bool,
) -> tuple[float, bool]:
    """Reward configured useful local categories and demote partisan rows when politics_government == 0."""
    useful_hit = title_useful_hit = False
    if (is_local or local_hit) and profile.local_information.useful_categories:
        for cat in profile.local_information.useful_categories:
            vocab = _LOCAL_USEFUL_CATEGORY_TERMS.get(cat, (cat.replace("_", " "),))
            if has_term_indexed(title_idx, vocab):
                useful_hit = title_useful_hit = True
                break
            if has_term_indexed(text_idx, vocab):
                useful_hit = True
    no_politics = profile.broad_interests.get("politics_government", 1) == 0 and not has_specific_match
    partisan_title = has_term_indexed(title_idx, _PARTISAN_POLITICS_TERMS)
    if no_politics and partisan_title and not title_useful_hit:
        return -1.6, False
    adj = 1.1 if useful_hit else 0.0
    if no_politics and not useful_hit and (partisan_title or has_term_indexed(text_idx, _PARTISAN_POLITICS_TERMS)):
        adj -= 1.6
    return round(adj, 3), useful_hit


def _profile_boost(candidate: UnifiedCandidate, profile: ReaderProfile) -> tuple[float, list[str]]:
    text = f"{candidate.title} {candidate.plain_text}"
    text_idx, title_idx = TextIndex.from_text(text), TextIndex.from_text(candidate.title)
    contributions: list[tuple[float, str, bool]] = []
    seen_topics: set[str] = set()
    specific_table = profile.specific_interests or profile.interests

    for is_spec, table, mult in ((True, specific_table, 1.0), (False, profile.broad_interests, 0.45)):
        for topic, weight in table.items():
            if weight <= 0 or topic in seen_topics:
                continue
            if not profile_topic_matches(text, topic, title=candidate.title, text_index=text_idx, title_index=title_idx):
                continue
            if (ctx := profile.contextual_interests.get(topic, ())) and not has_term_indexed(text_idx, tuple(ctx)):
                continue
            if topic == "artificial_intelligence" and not has_ai_mechanism(text, candidate.title):
                continue
            seen_topics.add(topic)
            title_hit = has_term_indexed(title_idx, profile_terms(topic))
            contributions.append((round(weight * mult * (1.35 if title_hit else 0.9), 3), topic, is_spec))

    contributions.sort(key=lambda row: (-row[0], row[1]))
    matched = [topic for _, topic, _ in contributions]
    has_specific = any(is_spec for _, _, is_spec in contributions)
    top_score = sum(c * (1.0 if i == 0 else 0.5 if i == 1 else 0.25) for i, (c, _, _) in enumerate(contributions[:3]))

    is_non_en = _base_lang(candidate.language) != "en"
    feed_tag_bonus = 0.0
    if candidate.topics:
        if is_non_en and not contributions:
            best_tag = 0.0
            for topic in candidate.topics:
                if (w := specific_table.get(topic, 0)) > 0:
                    best_tag = max(best_tag, min(2.4, w * 0.8))
                    if topic not in matched:
                        matched.append(topic)
                        has_specific = True
                elif (w := profile.broad_interests.get(topic, 0)) > 0:
                    best_tag = max(best_tag, min(1.2, w * 0.4))
                    if topic not in matched:
                        matched.append(topic)
            feed_tag_bonus = best_tag
        elif contributions:
            feed_tag_bonus = min(0.30, sum(
                0.15 if specific_table.get(t, 0) > 0 else 0.08 if profile.broad_interests.get(t, 0) > 0 else 0.0
                for t in candidate.topics
            ))

    places = tuple(p for p in (profile.city, profile.country_region, *profile.nearby_regions) if p)
    local_allowed = profile.local_information.policy != "none" and profile.local_information.appetite > 0
    local_hit = bool(local_allowed and ((places and has_term_indexed(text_idx, places)) or (candidate.is_local and is_non_en)))
    local_score = 0.8 * profile.local_information.appetite if local_hit else 0.0
    if local_hit:
        matched.append("local_place")

    civic_adj, useful_hit = _local_civic_adjustment(
        text_idx, title_idx=title_idx, is_local=candidate.is_local, local_hit=local_hit,
        profile=profile, has_specific_match=has_specific,
    )
    if useful_hit and "local_useful" not in matched:
        matched.append("local_useful")
    return round(max(0.0, top_score + feed_tag_bonus + local_score + civic_adj), 3), matched


def _score_candidate(candidate: UnifiedCandidate, profile: ReaderProfile, now: datetime) -> tuple[bool, float, str, list[str]]:
    """Provider-fair, multilingual scoring across direct feeds, Kagi briefings, and research."""
    if candidate.effective_words < 12 and candidate.provider_kind == "feed":
        return False, 0.0, "headline_only_thin_entry", []

    if candidate.provider_kind == "research":
        if candidate.published_at is not None:
            age_d = max(0.0, (now - candidate.published_at).total_seconds() / 86400.0)
            recency = 1.4 if age_d <= 7 else 0.9 if age_d <= 21 else 0.3 if age_d <= 60 else -0.8
        else:
            recency = 0.0
    elif candidate.published_at is not None:
        age_h = max(0.0, (now - candidate.published_at).total_seconds() / 3600.0)
        recency = 1.2 if age_h <= 12 else 0.8 if age_h <= 24 else 0.4 if age_h <= 48 else 0.1
    else:
        recency = 0.15

    if candidate.provider_kind == "feed":
        boost, matched = _profile_boost(candidate, profile)
        priority_bonus = min(max(candidate.base_priority, 0.0), 3.0) * 0.45
        w = candidate.effective_words
        if w >= 180:
            length_adj = 0.7
        elif w >= 100:
            length_adj = 0.2
        elif candidate.is_local:
            length_adj = -0.6 if w < 40 else 0.0
        elif _base_lang(candidate.language) == "en":
            length_adj = -3.5 if w < 65 else -2.2
        else:
            length_adj = -1.0 if w < 40 else 0.0
        if matched:
            score = 2.6 + boost + priority_bonus + recency + length_adj + (0.45 if candidate.fresh_since_kagi_batch else 0.0)
            return True, round(score, 3), ("fresh_since_kagi_batch" if candidate.fresh_since_kagi_batch else "direct_feed_matched"), matched
        return True, round(max(0.5, 1.5 + priority_bonus + recency * 0.5 + length_adj), 3), "direct_feed_unmatched", matched

    if candidate.provider_kind == "kagi" and candidate.raw_story is not None:
        rel = profile_relevance(candidate.raw_story, profile)
        info = editorial_information_value(candidate.raw_story)
        matched = [m["interest"] for m in rel.get("matched_interests", ()) if m.get("gate_qualified")]
        has_spec = any(m.get("level") == "specific" for m in rel.get("matched_interests", ()))
        local_hit = bool(rel.get("local_relevance", {}).get("qualifies")) or (
            candidate.is_local and profile.local_information.policy != "none" and profile.local_information.appetite > 0
        )
        civic_adj, useful_hit = _local_civic_adjustment(
            TextIndex.from_text(f"{candidate.title} {candidate.plain_text}"),
            title_idx=TextIndex.from_text(candidate.title), is_local=candidate.is_local,
            local_hit=local_hit, profile=profile, has_specific_match=has_spec,
        )
        if useful_hit and "local_useful" not in matched:
            matched.append("local_useful")
        if rel.get("passed") or local_hit:
            info_bonus = 1.4 if info["level"] == "substantial" else 0.7 if info["level"] == "supported" else 0.0
            base_rel = float(rel["score"]) if rel.get("passed") else round(0.8 * profile.local_information.appetite, 3)
            score = max(1.0, 2.8 + base_rel + civic_adj + info_bonus + candidate.base_priority * 0.5 + recency * 0.6)
            return True, round(score, 3), (str(rel["reason"]) if rel.get("passed") else "matches configured local area"), matched
        if profile.world_news_appetite > 0 and info["level"] in {"substantial", "supported"}:
            info_bonus = 0.6 if info["level"] == "substantial" else 0.2
            score = max(1.0, 2.4 + profile.world_news_appetite * 1.1 + info_bonus + candidate.base_priority * 0.5 + recency * 0.4 + min(0.0, civic_adj))
            return True, round(score, 3), "world_news_digest", ["world"]
        return False, 0.0, str(rel.get("reason", "below_profile_threshold")), matched

    if candidate.raw_story is not None:
        rel = profile_relevance(candidate.raw_story, profile)
        info = editorial_information_value(candidate.raw_story)
        matched = [m["interest"] for m in rel.get("matched_interests", ()) if m.get("gate_qualified")]
        if rel.get("passed"):
            info_bonus = 1.2 if info["level"] == "substantial" else 0.5 if info["level"] == "supported" else 0.0
            score = 2.8 + float(rel["score"]) + info_bonus + recency * 0.6 + (0.5 if candidate.effective_words >= 80 else 0.0)
            return True, round(score, 3), str(rel["reason"]), matched
    boost, matched = _profile_boost(candidate, profile)
    if boost > 0:
        return True, round(2.5 + boost + recency * 0.4, 3), "profile_topic_match", matched
    return False, 0.0, "no_profile_interest_match", []


def compose_unified(
    candidates: list[UnifiedCandidate],
    config: AguConfig,
    prior_state: dict[str, Any],
    *,
    now: datetime,
    issue_date: Any,
) -> tuple[Edition, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:
    """Filter, score, deduplicate, and pack stories organically into a finite multilingual Edition."""
    allowed_langs = {_base_lang(lang) for lang in (*config.edition.languages, *config.profile.languages)}
    deduped, merge_notes = deduplicate_candidates(candidates, config.edition.languages)
    evaluated: list[tuple[float, UnifiedCandidate, dict[str, Any]]] = []
    decisions: list[dict[str, Any]] = []

    for c in deduped:
        decision: dict[str, Any] = {
            "story_key": c.story_key, "title": c.title, "provider": c.provider,
            "merged_providers": list(c.merged_providers), "language": c.language,
            "section": c.section, "reading_seconds": c.reading_seconds,
            "effective_words": c.effective_words, "fresh_since_kagi_batch": c.fresh_since_kagi_batch,
            "selected": False, "continuity": "new",
        }
        decisions.append(decision)
        content_lower = f"{c.title} {c.plain_text}".casefold()
        if excluded := next((t for t in config.profile.exclusions if _matches_exclusion_term(t, content_lower)), None):
            decision.update(status="excluded", reason=f"matched exclusion: {excluded}")
            continue
        if c.provider_kind != "feed" and allowed_langs and _base_lang(c.language) not in allowed_langs:
            decision.update(status="filtered_language", reason=f"language {c.language} not in configured languages")
            continue

        working = c
        if prior := match_prior_story(
            prior_state, story_key=c.story_key, canonical_url=c.canonical_url, doi=c.doi,
            source_urls=c.source_urls, title=c.title, now=now,
        ):
            prior_key, prior_row, match_reason = prior
            new_claims = new_update_claims(list(c.update_claims), list(prior_row.get("update_claims", ())))
            changed = c.content_hash != prior_row.get("content_hash") and c.effective_words >= 40 and bool(new_claims)
            if not new_claims and not changed:
                decision.update(status="suppressed_repeat", continuity="repeat", prior_story_key=prior_key, reason=f"already published ({match_reason})")
                continue
            updated_secs = max(c.reading_seconds, estimate_reading_seconds(f"Update {c.title} {c.plain_text}", words_per_minute=200))
            decision.update(continuity="material_update", prior_story_key=prior_key, reading_seconds=updated_secs)
            working = replace(c, story_key=prior_key, body_xhtml='<p class="editorial-label">Update</p>' + c.body_xhtml, reading_seconds=updated_secs)

        admitted, score, reason, matched_topics = _score_candidate(working, config.profile, now)
        decision.update(score=score, matched_topics=matched_topics, reason=reason, status="eligible" if admitted else "filtered_relevance")
        if admitted:
            evaluated.append((score, working, decision))

    evaluated.sort(key=lambda r: (-r[0], -(r[1].published_at.timestamp() if r[1].published_at else 0.0), r[1].story_key))

    target_secs, max_secs = config.edition.target_minutes * 60, config.edition.maximum_minutes * 60
    article_cap = config.edition.max_article_seconds or min(max_secs, max(180, int(target_secs * 0.35)))
    used_secs = 0
    feed_counts: Counter[str] = Counter()
    res_counts: Counter[str] = Counter()
    sec_counts: Counter[str] = Counter()
    selected_rows: list[tuple[UnifiedCandidate, dict[str, Any]]] = []
    selected_keys: set[str] = set()
    res_providers = {c.source_id for _, c, _ in evaluated if c.provider_kind == "research"}
    res_cap = 1 if len(res_providers) >= 2 else config.edition.max_per_feed
    has_substantive = any(score >= _PASS1_MIN_SCORE for score, _, _ in evaluated)

    for score, c, dec in evaluated:
        if c.story_key in selected_keys:
            continue
        if c.reading_seconds > article_cap:
            dec.update(status="too_long", reason=f"exceeds single-article morning cap ({article_cap}s)")
            continue
        if has_substantive and score < 4.5:
            dec.update(status="filtered_low_score", reason="below edition quality floor (underfill preferred over filler)")
            continue
        if c.provider_kind == "feed" and feed_counts[c.source_id] >= config.edition.max_per_feed:
            dec.update(status="capped_feed", reason=f"reached max_per_feed ({config.edition.max_per_feed})")
            continue
        if c.provider_kind == "research" and res_counts[c.source_id] >= res_cap:
            dec.update(status="capped_provider", reason=f"reached research provider diversity cap ({res_cap})")
            continue
        if sec_counts[c.section] >= config.edition.max_per_section:
            dec.update(status="capped_section", reason=f"reached max_per_section ({config.edition.max_per_section})")
            continue
        if used_secs + c.reading_seconds > max_secs:
            dec.update(status="over_budget", reason="exceeds maximum reading-time budget")
            continue
        if used_secs >= target_secs and score < 6.5:
            dec.update(status="budget_full", reason="target reading-time budget reached")
            continue
        used_secs += c.reading_seconds
        selected_keys.add(c.story_key)
        if c.provider_kind == "feed":
            feed_counts[c.source_id] += 1
        elif c.provider_kind == "research":
            res_counts[c.source_id] += 1
        sec_counts[c.section] += 1
        dec.update(selected=True, status="selected")
        selected_rows.append((c, dec))

    section_best: dict[str, float] = {}
    for c, dec in selected_rows:
        s = float(dec.get("score", 0.0))
        if c.section not in section_best or s > section_best[c.section]:
            section_best[c.section] = s
    prioritize_local = config.profile.local_information.policy != "none" and config.profile.local_information.appetite >= 2
    selected_rows.sort(key=lambda pair: (
        0 if (prioritize_local and pair[0].section.casefold() == "local" and section_best[pair[0].section] >= 5.0) else 1,
        -section_best[pair[0].section], pair[0].section.casefold(), -float(pair[1].get("score", 0.0)), pair[0].story_key,
    ))

    items = [
        Item(
            key=c.story_key, source_id=c.source_id, source_name=c.source_name,
            source_priority=int(round(c.base_priority)), source_item_id=c.story_key,
            canonical_url=c.canonical_url, title=c.title, author=None,
            published_at=c.published_at, first_seen_at=now, body_xhtml=c.body_xhtml,
            has_full_feed_content=c.provider_kind == "feed",
            estimated_reading_minutes=max(1, (c.reading_seconds + 30) // 60),
            image=c.image, section=c.section, navigation_title=navigation_title(c.title),
            publication_date_display=c.publication_date_display, language=c.language,
        )
        for c, _ in selected_rows
    ]
    ledger = [
        {
            "story_key": c.story_key, "canonical_url": c.canonical_url, "doi": c.doi, "title": c.title,
            "language": c.language, "provider": c.provider, "section": c.section,
            "published_at": c.published_at.isoformat() if c.published_at else None,
            "reading_seconds": c.reading_seconds, "update_claims": list(c.update_claims),
            "source_urls": list(c.source_urls), "content_hash": c.content_hash,
            "fresh_since_kagi_batch": c.fresh_since_kagi_batch, "continuity": dec["continuity"],
            "has_image": bool(c.image and c.image.data),
        }
        for c, dec in selected_rows
    ]
    edition_id = "urn:sha256:" + _sha256(json.dumps({
        "issue_date": str(issue_date), "profile": config.profile_name,
        "items": [(i.key, i.language, i.section, i.body_xhtml) for i in items],
    }, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    edition = Edition(
        id=edition_id, profile_name=config.profile_name, generated_at=now,
        publication_date=issue_date, target_reading_minutes=config.edition.target_minutes,
        items=tuple(items), reading_time_seconds=used_secs,
    )
    return edition, ledger, decisions, merge_notes, used_secs


def _default_snapshot_dir(parent: Path, now: datetime) -> Path:
    base = parent / "snapshot"
    if not base.exists():
        return base
    stamp = now.strftime("%H%M%S")
    cand, counter = parent / f"snapshot-{stamp}", 1
    while cand.exists():
        cand = parent / f"snapshot-{stamp}-{counter}"
        counter += 1
    return cand


def _fetch_missing_selected_images(
    target_snapshot: Path, candidates: list[UnifiedCandidate], decisions: list[dict[str, Any]],
    config: AguConfig, pub: PublicationConfig, now: datetime,
) -> bool:
    selected_keys = {d["story_key"] for d in decisions if d.get("selected")}
    selected = [c for c in candidates if c.story_key in selected_keys]
    added = False
    kagi_dir = target_snapshot / "kagi"
    kagi_to_fetch = [
        c.raw_story for c in selected
        if c.provider_kind == "kagi" and c.raw_story and c.raw_story.image_candidates and not (c.image and c.image.data)
    ]
    if kagi_to_fetch and (kagi_dir / "manifest.json").exists():
        try:
            if any(row.get("status") == "embedded" for row in capture_kagi_images(kagi_dir, kagi_to_fetch)):
                added = True
        except Exception:
            pass
    feed_by_id = {f.id: f for f in config.feeds}
    existing_hrefs = {c.image.href for c in selected if c.image and c.image.data}
    missing_feeds = tuple(
        Item(
            key=c.story_key, source_id=c.source_id, source_name=c.source_name, source_priority=0,
            source_item_id=c.story_key, canonical_url=c.canonical_url, title=c.title, author=None,
            published_at=c.published_at, first_seen_at=now, body_xhtml=c.body_xhtml,
        )
        for c in selected
        if c.provider_kind == "feed" and c.canonical_url and c.source_id in feed_by_id and not (c.image and c.image.data)
    )
    if missing_feeds:
        if fetched := asyncio.run(embed_selected_feed_images(missing_feeds, feed_by_id, pub, existing_hrefs=existing_hrefs)):
            _save_selected_feed_images(target_snapshot, fetched)
            added = True
    return added


def build_edition(
    config: AguConfig,
    *,
    as_of: datetime | None = None,
    output_path: Path | None = None,
    snapshot_dir: Path | None = None,
    review: bool = False,
    publish_kobo: Path | None = None,
    no_kobo: bool = False,
) -> dict[str, Any]:
    """Capture live enabled sources, compose a multilingual morning EPUB, commit SQLite state."""
    now = (as_of or datetime.now(UTC)).astimezone(UTC)
    issue_date = now.astimezone(ZoneInfo(config.edition.timezone)).date()
    pub = _publication_config(config.edition)
    if review:
        pub = replace(pub, title=f"{pub.title} (Review)", title_page_title=f"{pub.title} (Review)")

    target_epub = Path(output_path) if output_path else (config.edition.output_dir / issue_date.isoformat() / default_output_path(pub, now).name)
    target_snapshot = Path(snapshot_dir) if snapshot_dir else _default_snapshot_dir(target_epub.parent, now)

    with AguState(config.edition.state_db) as state:
        capture_unified_snapshot(config, target_snapshot, state, as_of=now, update_feed_cache=not review)
        candidates, prior_state, meta = load_unified_snapshot(target_snapshot, config)
        edition, ledger, decisions, merge_notes, used_secs = compose_unified(candidates, config, prior_state, now=now, issue_date=issue_date)
        if config.edition.fetch_images and edition.items:
            if _fetch_missing_selected_images(target_snapshot, candidates, decisions, config, pub, now):
                candidates, prior_state, meta = load_unified_snapshot(target_snapshot, config)
                edition, ledger, decisions, merge_notes, used_secs = compose_unified(candidates, config, prior_state, now=now, issue_date=issue_date)

        build_epub(edition, pub, target_epub)
        epub_sha256 = _sha256(target_epub.read_bytes())
        if not review:
            state.record_edition(
                edition_id=edition.id, issue_date=issue_date.isoformat(), generated_at=now,
                title=pub.title, epub_path=target_epub, epub_sha256=epub_sha256,
                snapshot_dir=target_snapshot, reading_seconds=used_secs, stories=ledger,
                kagi_batch_id=meta.get("kagi_batch_id"), kagi_batch_created_at=meta.get("kagi_batch_created_at"),
            )

    kobo_record: dict[str, Any] | None = None
    if (kobo_dir := None if (review or no_kobo) else (publish_kobo or config.kobo_state_dir)) is not None:
        store = KoboSyncStore(Path(kobo_dir))
        slug = re.sub(r"[^a-z0-9-]+", "-", config.profile_name.casefold()).strip("-") or "default"
        published = store.publish(target_epub, profile=slug, day=issue_date.isoformat())
        pruned_count = len(store.prune(config.kobo_keep_latest, profile=slug)) if config.kobo_keep_latest is not None else 0
        kobo_record = {
            "state_dir": str(Path(kobo_dir).resolve()), "book_id": published.book_id,
            "title": published.title, "pruned_count": pruned_count,
        }

    report = _build_report(
        edition=edition, epub_path=target_epub, epub_sha256=epub_sha256, meta=meta,
        ledger_stories=ledger, decisions=decisions, merge_notes=merge_notes,
        used_seconds=used_secs, config=config, replay=False, review=review, kobo_record=kobo_record,
    )
    _atomic_json(target_epub.parent / "diagnostics.json", report)
    return report


def replay_edition(config: AguConfig, snapshot_dir: Path, *, output_path: Path | None = None) -> dict[str, Any]:
    """Deterministically rebuild an EPUB from an immutable snapshot with zero network or DB writes."""
    root = Path(snapshot_dir)
    candidates, prior_state, meta = load_unified_snapshot(root, config)
    now = _parse_iso(meta.get("captured_at")) or datetime.now(UTC)
    issue_date = now.astimezone(ZoneInfo(config.edition.timezone)).date()
    pub = _publication_config(config.edition)
    target_epub = Path(output_path) if output_path else (root.parent / f"replay-{default_output_path(pub, now).name}")

    edition, ledger, decisions, merge_notes, used_secs = compose_unified(candidates, config, prior_state, now=now, issue_date=issue_date)
    build_epub(edition, pub, target_epub)
    epub_sha256 = _sha256(target_epub.read_bytes())

    report = _build_report(
        edition=edition, epub_path=target_epub, epub_sha256=epub_sha256, meta=meta,
        ledger_stories=ledger, decisions=decisions, merge_notes=merge_notes,
        used_seconds=used_secs, config=config, replay=True, review=True, kobo_record=None,
    )
    _atomic_json(target_epub.parent / "replay-diagnostics.json", report)
    return report


def _build_report(
    *, edition: Edition, epub_path: Path, epub_sha256: str, meta: dict[str, Any],
    ledger_stories: list[dict[str, Any]], decisions: list[dict[str, Any]],
    merge_notes: list[dict[str, Any]], used_seconds: int, config: AguConfig,
    replay: bool, review: bool, kobo_record: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "edition_id": edition.id, "issue_date": edition.publication_date.isoformat(),
        "generated_at": edition.generated_at.isoformat(), "epub_path": str(epub_path.resolve()),
        "epub_sha256": epub_sha256, "snapshot_path": meta["snapshot_path"],
        "reading_seconds": used_seconds, "target_seconds": config.edition.target_minutes * 60,
        "maximum_seconds": config.edition.maximum_minutes * 60,
        "story_count": len(ledger_stories), "candidate_count": len(decisions),
        "merged_duplicates": merge_notes,
        "fresh_since_kagi_count": sum(1 for s in ledger_stories if s.get("fresh_since_kagi_batch")),
        "languages": dict(Counter(s["language"] for s in ledger_stories)),
        "providers": dict(Counter(s["provider"] for s in ledger_stories)),
        "kagi_batch_id": meta.get("kagi_batch_id"), "kagi_batch_created_at": meta.get("kagi_batch_created_at"),
        "kagi_error": meta.get("kagi_error"), "research_errors": meta.get("research_errors", []),
        "feed_health": meta.get("feed_health", []),
        "selected_stories": [
            {k: s.get(k, False if k == "has_image" else None) for k in (
                "story_key", "title", "section", "provider", "language", "reading_seconds",
                "fresh_since_kagi_batch", "continuity", "has_image", "canonical_url",
            )}
            for s in ledger_stories
        ],
        "decisions": decisions, "state_db": str(config.edition.state_db.resolve()),
        "state_written": not review and not replay, "replay": replay, "review": review, "kobo": kobo_record,
    }
