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
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import _feed, load_reader_profile
from .continuity import multilingual_update_claims, new_update_claims, title_tokens, token_jaccard
from .discovery import (
    Budgets,
    capture as capture_discovery,
    compile_plan,
    has_term,
    normalize_snapshot,
    profile_topic_matches,
    terms as profile_terms,
)
from .epub import build_epub, default_output_path
from .extract import extract_linked_pages
from .feeds import FeedResult, fetch_feeds
from .images import embed_article_images, embed_selected_feed_images
from .kaagu.adapter import (
    canonical_source_url,
    capture_selected_images as capture_kagi_images,
    capture_snapshot as capture_kagi_snapshot,
    load_snapshot as load_kagi_snapshot,
)
from .kaagu.supplemental import (
    DEFAULT_CONFIG as DEFAULT_SUPPLEMENTAL_CONFIG,
    PROVIDERS as SUPPLEMENTAL_PROVIDERS,
    capture_standalone_supplemental_snapshot,
    load_supplemental_snapshot,
)
from .story_render import (
    _AI_MECHANISM,
    editorial_information_value,
    has_ai_mechanism,
    matches_exclusion_term as _matches_exclusion_term,
    navigation_title,
    profile_relevance,
    rendered_story_cost,
    source_text_is_reusable,
    story_from_signal,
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
)
from .presentation import morning_item
from .profile import compile_reader_profile
from .reading_time import (
    detect_script_language,
    effective_word_count,
    estimate_reading_seconds,
    normalize_language_tag,
    plain_text,
)
from .state import AguState, dedupe_url_key, match_prior_story

SNAPSHOT_SCHEMA = 2
SNAPSHOT_KIND = "agu-unified-edition"
SELECTED_IMAGE_CACHE_SCHEMA = 1
SELECTED_IMAGE_CACHE_PATH = Path("selected-images/manifest.json")
_DEFAULT_KAGI_CATEGORIES = ("world", "tech", "science")
_DISCOVERY_RESEARCH_SOURCES = frozenset({"openalex", "github"})
_SUPPLEMENTAL_RESEARCH_SOURCES = frozenset(SUPPLEMENTAL_PROVIDERS)
_ALL_RESEARCH_SOURCES = _DISCOVERY_RESEARCH_SOURCES | _SUPPLEMENTAL_RESEARCH_SOURCES
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s<>\"']+", re.I)
_MAX_UNDATED_PER_FEED = 8
_PASS1_MIN_SCORE = 6.0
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
    supplemental_config: Path = DEFAULT_SUPPLEMENTAL_CONFIG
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


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(_json_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _resolve_path(base: Path, raw: object, default: str) -> Path:
    value = default if raw is None else raw
    if not isinstance(value, str) or not value.strip():
        raise ValueError("configured path must be non-empty text")
    path = Path(value).expanduser()
    return (base / path).resolve() if not path.is_absolute() else path.resolve()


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
    if value is None:
        return None
    months = (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    )
    return f"{value.day} {months[value.month - 1]} {value.year}"


def _base_lang(tag: str | None) -> str:
    if not tag:
        return "en"
    return tag.split("-", 1)[0].casefold()


def load_agu_config(path: str | Path) -> AguConfig:
    """Load a unified self-hosted agu.toml configuration."""
    config_path = Path(path).resolve()
    with config_path.open("rb") as handle:
        data = tomllib.load(handle)
    if not isinstance(data, dict):
        raise ValueError("agu config must be a TOML table")
    base = config_path.parent

    edition_raw = data.get("edition", {})
    if not isinstance(edition_raw, dict):
        raise ValueError("[edition] must be a table")
    title = str(edition_raw.get("title", "agu")).strip() or "agu"
    timezone = str(edition_raw.get("timezone", "UTC")).strip()
    try:
        ZoneInfo(timezone)
    except ZoneInfoNotFoundError as error:
        raise ValueError(f"unknown timezone: {timezone}") from error

    primary_lang = normalize_language_tag(str(edition_raw.get("language", "en")))
    if not primary_lang:
        raise ValueError("edition.language must be a valid BCP-47 language tag")
    raw_langs = _str_list(edition_raw, "languages", default=(primary_lang,))
    languages = tuple(
        tag
        for raw in raw_langs
        if (tag := normalize_language_tag(raw)) is not None
    )
    if len(languages) != len(raw_langs) or not languages:
        raise ValueError("edition.languages must contain valid BCP-47 language tags")

    target_minutes = _int_opt(edition_raw, "target_minutes", 11, minimum=1)
    minimum_minutes = _int_opt(edition_raw, "minimum_minutes", min(8, target_minutes), minimum=1)
    maximum_minutes = _int_opt(edition_raw, "maximum_minutes", max(target_minutes, target_minutes + 3), minimum=1)
    if not minimum_minutes <= target_minutes <= maximum_minutes:
        raise ValueError("edition reading minutes must satisfy minimum <= target <= maximum")

    font_scale = _float_opt(edition_raw, "font_scale", 1.0, minimum=0.5)
    if font_scale > 3.0:
        raise ValueError("font_scale must be at most 3.0")

    raw_cover_style = str(edition_raw.get("cover_style", "") or "").strip().lower()
    if raw_cover_style in {"", "none"}:
        cover_style: str | None = None
    elif raw_cover_style in {"aperture", "broadsheet"}:
        cover_style = raw_cover_style
    else:
        raise ValueError("edition.cover_style must be 'none', 'aperture', or 'broadsheet'")

    edition = EditionSettings(
        title=title,
        timezone=timezone,
        language=primary_lang,
        languages=languages,
        minimum_minutes=minimum_minutes,
        target_minutes=target_minutes,
        maximum_minutes=maximum_minutes,
        lookback_hours=_int_opt(edition_raw, "lookback_hours", 36, minimum=1, maximum=720),
        output_dir=_resolve_path(base, edition_raw.get("output_dir"), "output"),
        state_db=_resolve_path(base, edition_raw.get("state_db"), "var/agu.sqlite3"),
        fetch_images=_bool_opt(edition_raw, "fetch_images", True),
        strict_licensed_text=_bool_opt(edition_raw, "strict_licensed_text", False),
        max_per_feed=_int_opt(edition_raw, "max_per_feed", 3, minimum=1),
        max_per_section=_int_opt(edition_raw, "max_per_section", 6, minimum=1),
        max_article_seconds=(
            _int_opt(edition_raw, "max_article_seconds", 240, minimum=30)
            if "max_article_seconds" in edition_raw
            else None
        ),
        font_scale=font_scale,
        cover_style=cover_style,
        grayscale_images=_bool_opt(edition_raw, "grayscale_images", False),
        concurrency=_int_opt(edition_raw, "concurrency", 3, minimum=1, maximum=10),
        connect_timeout_seconds=_float_opt(edition_raw, "connect_timeout_seconds", 5.0, minimum=0.1),
        read_timeout_seconds=_float_opt(edition_raw, "read_timeout_seconds", 20.0, minimum=0.1),
        max_response_bytes=_int_opt(edition_raw, "max_response_bytes", 5_000_000, minimum=1024),
    )

    profile_raw = data.get("profile", {})
    if not isinstance(profile_raw, dict):
        raise ValueError("[profile] must be a table")
    profile_name = config_path.stem
    if "path" in profile_raw:
        profile_path = _resolve_path(base, profile_raw["path"], "")
        profile = load_reader_profile(profile_path)
        profile_name = profile_path.stem
    elif profile_raw:
        local_raw = profile_raw.get("local_information", {})
        if not isinstance(local_raw, dict):
            raise ValueError("[profile.local_information] must be a table")
        profile_langs = _str_list(profile_raw, "languages", default=edition.languages)
        profile = compile_reader_profile(
            city=profile_raw.get("city"),
            country_region=str(profile_raw.get("country_region") or "World"),
            languages=profile_langs,
            minimum_reading_minutes=edition.minimum_minutes,
            target_reading_minutes=edition.target_minutes,
            maximum_reading_minutes=edition.maximum_minutes,
            broad_interests=profile_raw.get("broad_interests", {}),
            specific_interests=profile_raw.get("specific_interests", {}),
            exclusions=_str_list(profile_raw, "exclusions"),
            world_news_appetite=_int_opt(profile_raw, "world_news_appetite", 1, minimum=0, maximum=3),
            local_information=LocalInformationPreferences(
                appetite=_int_opt(local_raw, "appetite", 0, minimum=0, maximum=3),
                policy=str(local_raw.get("policy", "none")),
                useful_categories=_str_list(local_raw, "useful_categories"),
            ),
            preferred_sources=_str_list(profile_raw, "preferred_sources"),
            nearby_regions=_str_list(profile_raw, "nearby_regions"),
            tools=_str_list(profile_raw, "tools"),
            contextual_interests=profile_raw.get("contextual_interests"),
        )
    else:
        profile = compile_reader_profile(
            city=None,
            country_region="World",
            languages=edition.languages,
            minimum_reading_minutes=edition.minimum_minutes,
            target_reading_minutes=edition.target_minutes,
            maximum_reading_minutes=edition.maximum_minutes,
            broad_interests={"world_affairs": 1, "technology": 1, "science": 1},
            specific_interests={},
            exclusions=(),
            world_news_appetite=1,
            local_information=LocalInformationPreferences(),
        )

    feeds_raw = data.get("feeds", [])
    if not isinstance(feeds_raw, list):
        raise ValueError("[[feeds]] must be an array of tables")
    feeds = tuple(_feed(entry) for entry in feeds_raw)
    if len({feed.id for feed in feeds}) != len(feeds):
        raise ValueError("feed IDs must be unique")

    providers_raw = data.get("providers", {})
    if not isinstance(providers_raw, dict):
        raise ValueError("[providers] must be a table")

    kagi_raw = providers_raw.get("kagi", {})
    if not isinstance(kagi_raw, dict):
        raise ValueError("[providers.kagi] must be a table")
    kagi = KagiProviderConfig(
        enabled=_bool_opt(kagi_raw, "enabled", False),
        categories=_str_list(kagi_raw, "categories", default=_DEFAULT_KAGI_CATEGORIES),
        language=normalize_language_tag(str(kagi_raw.get("language", edition.language))) or "en",
    )

    research_raw = providers_raw.get("research", {})
    if not isinstance(research_raw, dict):
        raise ValueError("[providers.research] must be a table")
    sources = _str_list(
        research_raw,
        "sources",
        default=("arxiv", "openalex", "github", "pubmed", "eric", "plos"),
    )
    unknown_sources = set(sources) - _ALL_RESEARCH_SOURCES
    if unknown_sources:
        raise ValueError("unknown research provider(s): " + ", ".join(sorted(unknown_sources)))
    supp_cfg = (
        _resolve_path(base, research_raw["supplemental_config"], "")
        if "supplemental_config" in research_raw
        else DEFAULT_SUPPLEMENTAL_CONFIG
    )
    research = ResearchProviderConfig(
        enabled=_bool_opt(research_raw, "enabled", False),
        sources=sources,
        window_days=_int_opt(research_raw, "window_days", 14, minimum=1, maximum=90),
        supplemental_config=supp_cfg,
        request_delay=_float_opt(research_raw, "request_delay", 1.0, minimum=0.0),
    )

    kobo_raw = data.get("kobo", {})
    if not isinstance(kobo_raw, dict):
        raise ValueError("[kobo] must be a table")
    kobo_state_dir = (
        _resolve_path(base, kobo_raw["state_dir"], "")
        if kobo_raw.get("state_dir")
        else None
    )
    kobo_keep_latest = (
        _int_opt(kobo_raw, "keep_latest", 14, minimum=1)
        if "keep_latest" in kobo_raw
        else None
    )

    if not feeds and not kagi.enabled and not research.enabled:
        raise ValueError("enable at least one source: [[feeds]], [providers.kagi], or [providers.research]")

    return AguConfig(
        edition=edition,
        profile=profile,
        feeds=feeds,
        kagi=kagi,
        research=research,
        kobo_state_dir=kobo_state_dir,
        kobo_keep_latest=kobo_keep_latest,
        profile_name=profile_name,
    )


def _publication_config(edition: EditionSettings) -> PublicationConfig:
    return PublicationConfig(
        title=edition.title,
        language=edition.language,
        timezone=edition.timezone,
        hours=edition.lookback_hours,
        max_items=200,
        output_dir=edition.output_dir,
        database=edition.state_db,
        concurrency=edition.concurrency,
        connect_timeout_seconds=edition.connect_timeout_seconds,
        read_timeout_seconds=edition.read_timeout_seconds,
        max_response_bytes=edition.max_response_bytes,
        title_page_title=edition.title,
        font_scale=edition.font_scale,
        cover_style=edition.cover_style,
        grayscale_images=edition.grayscale_images,
    )


def _serialize_item(item: Item, snapshot_dir: Path) -> dict[str, Any]:
    image_record: dict[str, Any] | None = None
    if item.image and item.image.data:
        images_dir = snapshot_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        rel = item.image.href
        target = snapshot_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(item.image.data)
        image_record = {
            "source_url": item.image.source_url,
            "alt": item.image.alt,
            "caption": item.image.caption,
            "media_type": item.image.media_type,
            "width": item.image.width,
            "height": item.image.height,
            "credit": item.image.credit,
            "source_page_url": item.image.source_page_url,
            "file": rel,
            "sha256": _sha256(item.image.data),
        }
    return {
        "key": item.key,
        "source_id": item.source_id,
        "source_name": item.source_name,
        "source_priority": item.source_priority,
        "source_item_id": item.source_item_id,
        "canonical_url": item.canonical_url,
        "title": item.title,
        "author": item.author,
        "published_at": item.published_at.isoformat() if item.published_at else None,
        "first_seen_at": item.first_seen_at.isoformat(),
        "body_xhtml": item.body_xhtml,
        "has_full_feed_content": item.has_full_feed_content,
        "estimated_reading_minutes": item.estimated_reading_minutes,
        "section": item.section,
        "language": item.language,
        "image": image_record,
    }


def _deserialize_item(row: dict[str, Any], snapshot_dir: Path) -> Item:
    image: ArticleImage | None = None
    raw_img = row.get("image")
    if isinstance(raw_img, dict) and raw_img.get("file"):
        img_path = snapshot_dir / str(raw_img["file"])
        data = img_path.read_bytes()
        if raw_img.get("sha256") and _sha256(data) != raw_img["sha256"]:
            raise ValueError(f"snapshot image checksum mismatch: {raw_img['file']}")
        image = ArticleImage(
            source_url=str(raw_img["source_url"]),
            alt=str(raw_img.get("alt", "")),
            caption=str(raw_img.get("caption", "")),
            data=data,
            media_type=str(raw_img["media_type"]),
            width=int(raw_img["width"]),
            height=int(raw_img["height"]),
            credit=str(raw_img.get("credit", "")),
            source_page_url=raw_img.get("source_page_url"),
        )
    return Item(
        key=str(row["key"]),
        source_id=str(row["source_id"]),
        source_name=str(row["source_name"]),
        source_priority=int(row.get("source_priority", 0)),
        source_item_id=row.get("source_item_id"),
        canonical_url=row.get("canonical_url"),
        title=str(row["title"]),
        author=row.get("author"),
        published_at=_parse_iso(row.get("published_at")),
        first_seen_at=_parse_iso(row.get("first_seen_at")) or datetime.now(UTC),
        body_xhtml=str(row.get("body_xhtml", "")),
        has_full_feed_content=bool(row.get("has_full_feed_content", False)),
        estimated_reading_minutes=int(row.get("estimated_reading_minutes", 1)),
        image=image,
        section=row.get("section"),
        language=row.get("language"),
    )


def _capture_feeds_sync(
    config: AguConfig,
    state: AguState,
    now: datetime,
    *,
    update_cache: bool,
) -> tuple[tuple[Item, ...], list[dict[str, Any]], int]:
    if not config.feeds:
        return (), [], 0
    pub = _publication_config(config.edition)
    cached = state.source_states()
    results: tuple[FeedResult, ...] = asyncio.run(fetch_feeds(config.feeds, cached, pub, now))
    if update_cache:
        state.save_feed_results(results, now)
    feed_by_id = {feed.id: feed for feed in config.feeds}
    cutoff = now - timedelta(hours=config.edition.lookback_hours)
    fresh_items: list[Item] = []
    health: list[dict[str, Any]] = []
    for result in results:
        health.append({
            "feed_id": result.feed.id,
            "name": result.feed.name,
            "url": result.feed.url,
            "language": result.feed.language,
            "section": result.feed.section,
            "not_modified": result.not_modified,
            "entry_count": len(result.items),
            "error": result.error,
        })
        undated_kept = 0
        for item in result.items:
            stamp = item.published_at or item.first_seen_at
            if stamp > now + timedelta(minutes=15):
                continue
            if item.published_at is not None and item.published_at < cutoff:
                continue
            if item.published_at is None:
                undated_kept += 1
                if undated_kept > _MAX_UNDATED_PER_FEED:
                    continue
            fresh_items.append(item)

    extracted_items, article_failures = asyncio.run(
        extract_linked_pages(tuple(fresh_items), feed_by_id, pub)
    )
    if config.edition.fetch_images and extracted_items:
        extracted_items = asyncio.run(embed_article_images(extracted_items, feed_by_id, pub))
    cleaned = tuple(morning_item(item) for item in extracted_items)
    return cleaned, health, article_failures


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
    if destination.exists():
        raise FileExistsError(f"snapshot destination already exists: {destination}")
    staging = destination.with_name(destination.name + ".tmp")
    if staging.exists():
        raise FileExistsError(f"snapshot staging path already exists: {staging}")

    now = (as_of or datetime.now(UTC)).astimezone(UTC)
    prior_state = state.continuity_snapshot()
    staging.mkdir(parents=True)
    try:
        state_input_path = staging / "state-input.json"
        _atomic_json(state_input_path, prior_state)

        feed_items, feed_health, article_failures = _capture_feeds_sync(
            config, state, now, update_cache=update_feed_cache
        )
        feeds_payload = {
            "captured_at": now.isoformat(),
            "feed_health": feed_health,
            "article_failures": article_failures,
            "items": [_serialize_item(item, staging) for item in feed_items],
        }
        feeds_path = staging / "feeds.json"
        _atomic_json(feeds_path, feeds_payload)

        kagi_manifest_rel: str | None = None
        kagi_manifest_sha: str | None = None
        kagi_error: str | None = None
        if config.kagi.enabled:
            try:
                capture_kagi_snapshot(
                    config.kagi.categories,
                    staging / "kagi",
                    language=config.kagi.language,
                    timeout_seconds=config.edition.read_timeout_seconds,
                )
                kagi_manifest_rel = "kagi/manifest.json"
                kagi_manifest_sha = _sha256((staging / kagi_manifest_rel).read_bytes())
            except Exception as error:
                kagi_error = f"{type(error).__name__}: {error}"

        discovery_rel: str | None = None
        discovery_sha: str | None = None
        supplemental_rel: str | None = None
        supplemental_sha: str | None = None
        research_errors: list[str] = []

        if config.research.enabled:
            wanted = set(config.research.sources)
            disc_sources = tuple(sorted(wanted & _DISCOVERY_RESEARCH_SOURCES))
            supp_sources = tuple(p for p in SUPPLEMENTAL_PROVIDERS if p in wanted)
            if disc_sources:
                try:
                    disc_profile = replace(config.profile, enabled_providers=disc_sources)
                    plan = compile_plan(
                        disc_profile,
                        now,
                        hours=min(720, config.research.window_days * 24),
                        budgets=Budgets(),
                    )
                    asyncio.run(capture_discovery(plan, staging / "discovery.json", enrich_pages=False))
                    discovery_rel = "discovery.json"
                    discovery_sha = _sha256((staging / discovery_rel).read_bytes())
                except Exception as error:
                    research_errors.append(f"discovery: {type(error).__name__}: {error}")
            if supp_sources:
                try:
                    capture_standalone_supplemental_snapshot(
                        staging / "supplemental",
                        config_path=config.research.supplemental_config,
                        captured_at=now,
                        request_delay=config.research.request_delay,
                        providers=supp_sources,
                    )
                    supplemental_rel = "supplemental/manifest.json"
                    supplemental_sha = _sha256((staging / supplemental_rel).read_bytes())
                except Exception as error:
                    research_errors.append(f"supplemental: {type(error).__name__}: {error}")

        manifest = {
            "schema": SNAPSHOT_SCHEMA,
            "kind": SNAPSHOT_KIND,
            "created_at": now.isoformat(),
            "timezone": config.edition.timezone,
            "state_input_file": "state-input.json",
            "state_input_sha256": _sha256(state_input_path.read_bytes()),
            "feeds_file": "feeds.json",
            "feeds_sha256": _sha256(feeds_path.read_bytes()),
            "kagi_manifest": kagi_manifest_rel,
            "kagi_manifest_sha256": kagi_manifest_sha,
            "kagi_error": kagi_error,
            "discovery_file": discovery_rel,
            "discovery_sha256": discovery_sha,
            "supplemental_manifest": supplemental_rel,
            "supplemental_manifest_sha256": supplemental_sha,
            "research_errors": research_errors,
        }
        _atomic_json(staging / "manifest.json", manifest)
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
    body_xhtml = item.body_xhtml
    if strict_licensed_text:
        body_xhtml = f"<p>{html.escape(item.source_name)}: linked article metadata only.</p>"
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
    rendered_for_cost = f"{item.title} {item.source_name} {display_date or ''} {body_plain} {caption} Read original"
    cost = estimate_reading_seconds(rendered_for_cost, words_per_minute=200)
    words = 0 if placeholder else effective_word_count(f"{item.title} {body_plain}")
    claims = tuple(multilingual_update_claims(f"{item.title}. {body_plain}", language))
    source_urls = (canon,) if canon else ()
    fresh_since_kagi = bool(
        kagi_batch_created_at is not None
        and item.published_at is not None
        and item.published_at > kagi_batch_created_at
    )
    is_local = section.casefold() in {"local", "city", "regional"} or (
        feed is not None and any(t.casefold() == "local" for t in feed.topics)
    )
    return UnifiedCandidate(
        story_key=f"feed:{item.source_id}:{item.key}",
        provider=f"feed:{item.source_id}",
        provider_kind="feed",
        source_id=item.source_id,
        source_name=item.source_name,
        section=section,
        title=item.title,
        language=language,
        canonical_url=canon,
        source_urls=source_urls,
        doi=None,
        published_at=item.published_at,
        publication_date_display=display_date,
        body_xhtml=body_xhtml,
        plain_text=body_plain,
        image=item.image,
        reading_seconds=cost,
        effective_words=words,
        update_claims=claims,
        content_hash=_sha256(f"{item.title}\n{body_xhtml}".encode("utf-8")),
        base_priority=float(item.source_priority),
        topics=feed.topics if feed else (),
        is_local=is_local,
        fresh_since_kagi_batch=fresh_since_kagi,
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
    working_story = story
    if strict_licensed_text and provider_kind == "research" and not source_text_is_reusable(provider, metadata):
        working_story = replace(story, content_blocks=(), image_candidates=())
    cost, body_xhtml = rendered_story_cost(working_story)
    body_plain = plain_text(body_xhtml)
    language = (
        normalize_language_tag(working_story.language)
        or detect_script_language(f"{working_story.title} {body_plain}", fallback=default_language)
    )
    urls = tuple(sorted({
        canon
        for item in working_story.source_items
        if item.canonical_url and (canon := canonical_source_url(item.canonical_url))
    }))
    canonical = urls[0] if urls else None
    rep = working_story.source_items[0] if working_story.source_items else None
    source_name = rep.source_name if rep else provider
    section = (
        next((p.group_label for p in working_story.provenance if p.group_label), None)
        if provider_kind == "kagi"
        else "Research & Releases"
    ) or "News"
    place_set = {place.casefold() for place in local_places if place}
    is_local = working_story.scope == "local" or (
        provider_kind == "kagi" and section.casefold() in place_set
    )
    if provider_kind == "kagi" and is_local:
        section = "Local"
    published = working_story.published_at if working_story.source_items else None
    display_date = metadata.get("publication_date_display") or _display_date(published)
    image = next((img for img in working_story.image_candidates if img.data), None)
    words = effective_word_count(f"{working_story.title} {body_plain}")
    claims = tuple(multilingual_update_claims(f"{working_story.title}. {body_plain}", language))
    rank = working_story.provenance[0].provider_rank if working_story.provenance else None
    base_priority = max(0.0, 2.0 - (rank - 1) * 0.15) if isinstance(rank, int) and rank > 0 else 0.5
    fresh_since_kagi = bool(
        provider_kind != "kagi"
        and kagi_batch_created_at is not None
        and published is not None
        and published > kagi_batch_created_at
    )
    return UnifiedCandidate(
        story_key=working_story.id,
        provider=provider,
        provider_kind=provider_kind,
        source_id=provider,
        source_name=source_name,
        section=section,
        title=working_story.title,
        language=language,
        canonical_url=canonical,
        source_urls=urls,
        doi=_extract_doi(working_story),
        published_at=published,
        publication_date_display=display_date,
        body_xhtml=body_xhtml,
        plain_text=body_plain,
        image=image,
        reading_seconds=cost,
        effective_words=words,
        update_claims=claims,
        content_hash=_sha256(f"{working_story.title}\n{body_xhtml}".encode("utf-8")),
        base_priority=base_priority,
        topics=working_story.topics,
        is_local=is_local,
        fresh_since_kagi_batch=fresh_since_kagi,
        merged_providers=(provider,),
        raw_story=working_story,
    )


def _load_selected_feed_image_cache(root: Path) -> dict[str, ArticleImage]:
    manifest_path = root / SELECTED_IMAGE_CACHE_PATH
    if not manifest_path.exists():
        return {}
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    if payload.get("schema") != SELECTED_IMAGE_CACHE_SCHEMA or not isinstance(payload.get("entries"), dict):
        raise ValueError("unsupported selected image cache format")
    hydrated: dict[str, ArticleImage] = {}
    for story_key, entry in payload["entries"].items():
        if not isinstance(entry, dict) or entry.get("status") != "embedded":
            continue
        rel = Path(str(entry.get("path", "")))
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("selected image cache path is unsafe")
        data = (root / rel).read_bytes()
        if _sha256(data) != entry.get("sha256") or entry.get("media_type") not in {"image/jpeg", "image/png"}:
            raise ValueError(f"selected image cache checksum mismatch: {rel}")
        hydrated[str(story_key)] = ArticleImage(
            source_url=str(entry["source_url"]),
            alt=str(entry.get("alt", "")),
            caption=str(entry.get("caption", "")),
            data=data,
            media_type=str(entry["media_type"]),
            width=int(entry.get("width", 0)),
            height=int(entry.get("height", 0)),
            credit=str(entry.get("credit", "")),
            source_page_url=entry.get("source_page_url"),
        )
    return hydrated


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
        ext = "jpg" if image.media_type == "image/jpeg" else "png"
        rel = Path("selected-images") / f"{digest}.{ext}"
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_bytes(image.data)
            tmp.replace(target)
        entries[story_key] = {
            "status": "embedded",
            "path": rel.as_posix(),
            "sha256": digest,
            "source_url": image.source_url,
            "alt": image.alt,
            "caption": image.caption,
            "media_type": image.media_type,
            "width": image.width,
            "height": image.height,
            "credit": image.credit,
            "source_page_url": image.source_page_url,
        }
    _atomic_json(manifest_path, {"schema": SELECTED_IMAGE_CACHE_SCHEMA, "entries": entries})


def load_unified_snapshot(
    snapshot_dir: Path,
    config: AguConfig,
) -> tuple[list[UnifiedCandidate], dict[str, Any], dict[str, Any]]:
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

    state_input_path = _verify(str(manifest["state_input_file"]), str(manifest["state_input_sha256"]))
    prior_state = json.loads(state_input_path.read_text(encoding="utf-8"))

    feeds_path = _verify(str(manifest["feeds_file"]), str(manifest["feeds_sha256"]))
    feeds_data = json.loads(feeds_path.read_text(encoding="utf-8"))

    kagi_batch_id: str | None = None
    kagi_batch_created_at: datetime | None = None
    kagi_stories: tuple[Story, ...] = ()
    if manifest.get("kagi_manifest"):
        _verify(str(manifest["kagi_manifest"]), str(manifest["kagi_manifest_sha256"]))
        kagi_corpus = load_kagi_snapshot(root / "kagi")
        kagi_batch_id = kagi_corpus.batch_id
        kagi_batch_created_at = kagi_corpus.created_at
        kagi_stories = kagi_corpus.stories

    selected_feed_images = _load_selected_feed_image_cache(root)
    candidates: list[UnifiedCandidate] = []
    feed_by_id = {feed.id: feed for feed in config.feeds}
    for row in feeds_data.get("items", ()):
        item = _deserialize_item(row, root)
        story_key = f"feed:{item.source_id}:{item.key}"
        if (item.image is None or not item.image.data) and story_key in selected_feed_images:
            item = replace(item, image=selected_feed_images[story_key])
        candidates.append(
            _feed_item_to_candidate(
                item,
                feed_by_id.get(item.source_id),
                default_language=config.edition.language,
                kagi_batch_created_at=kagi_batch_created_at,
                strict_licensed_text=config.edition.strict_licensed_text,
            )
        )

    local_places = tuple(
        place
        for place in (config.profile.city, config.profile.country_region, *config.profile.nearby_regions)
        if place
    )
    for story in kagi_stories:
        candidates.append(
            _story_to_candidate(
                story,
                provider_kind="kagi",
                default_language=config.edition.language,
                kagi_batch_created_at=kagi_batch_created_at,
                strict_licensed_text=config.edition.strict_licensed_text,
                local_places=local_places,
            )
        )

    captured_at = _parse_iso(manifest.get("created_at")) or datetime.now(UTC)
    if manifest.get("discovery_file"):
        disc_path = _verify(str(manifest["discovery_file"]), str(manifest["discovery_sha256"]))
        disc_payload = json.loads(disc_path.read_text(encoding="utf-8"))
        for signal in normalize_snapshot(disc_payload):
            try:
                story = story_from_signal(signal, captured_at)
                if not config.edition.strict_licensed_text and signal.text.strip() and not story.content_blocks:
                    from .models import StoryContentBlock
                    story = replace(story, content_blocks=(StoryContentBlock("summary", signal.text.strip()),))
                candidates.append(
                    _story_to_candidate(
                        story,
                        provider_kind="research",
                        default_language=config.edition.language,
                        kagi_batch_created_at=kagi_batch_created_at,
                        strict_licensed_text=config.edition.strict_licensed_text,
                    )
                )
            except ValueError:
                continue

    if manifest.get("supplemental_manifest"):
        _verify(str(manifest["supplemental_manifest"]), str(manifest["supplemental_manifest_sha256"]))
        supp = load_supplemental_snapshot(root / "supplemental")
        for story in supp.stories:
            candidates.append(
                _story_to_candidate(
                    story,
                    provider_kind="research",
                    default_language=config.edition.language,
                    kagi_batch_created_at=kagi_batch_created_at,
                    strict_licensed_text=config.edition.strict_licensed_text,
                )
            )

    meta = {
        "snapshot_path": str(root.resolve()),
        "captured_at": captured_at.isoformat(),
        "kagi_batch_id": kagi_batch_id,
        "kagi_batch_created_at": kagi_batch_created_at.isoformat() if kagi_batch_created_at else None,
        "kagi_error": manifest.get("kagi_error"),
        "research_errors": manifest.get("research_errors", []),
        "feed_health": feeds_data.get("feed_health", []),
        "article_failures": feeds_data.get("article_failures", 0),
    }
    return candidates, prior_state, meta


def _candidates_overlap(left: UnifiedCandidate, right: UnifiedCandidate) -> bool:
    if left.doi and right.doi and left.doi.casefold() == right.doi.casefold():
        return True
    left_urls = {norm for url in (left.canonical_url, *left.source_urls) if (norm := dedupe_url_key(url))}
    right_urls = {norm for url in (right.canonical_url, *right.source_urls) if (norm := dedupe_url_key(url))}
    if left_urls and right_urls and (left_urls & right_urls):
        return True
    if left.published_at and right.published_at:
        if abs((left.published_at - right.published_at).total_seconds()) > 48 * 3600:
            return False
    lt = title_tokens(left.title)
    rt = title_tokens(right.title)
    shared = len(lt & rt)
    if shared >= 3 and (token_jaccard(lt, rt) >= 0.60 or shared / min(len(lt), len(rt)) >= 0.75):
        return True
    return False


def deduplicate_candidates(
    candidates: list[UnifiedCandidate],
    preferred_languages: tuple[str, ...],
) -> tuple[list[UnifiedCandidate], list[dict[str, Any]]]:
    """Merge cross-provider duplicates while preserving original-language voice and freshness."""
    preferred_non_en = {_base_lang(lang) for lang in preferred_languages if _base_lang(lang) != "en"}

    # Precompute normalized identity keys once (O(N)) and use inverted posting lists
    # to avoid O(N^2) pairwise token comparisons across large multi-provider snapshots.
    groups: list[list[UnifiedCandidate]] = []
    group_meta: list[list[tuple[str | None, set[str], set[str], float | None]]] = []
    by_doi: dict[str, set[int]] = {}
    by_url: dict[str, set[int]] = {}
    by_token: dict[str, set[int]] = {}

    for candidate in candidates:
        c_doi = candidate.doi.casefold() if candidate.doi else None
        c_urls = {
            norm
            for url in (candidate.canonical_url, *candidate.source_urls)
            if (norm := dedupe_url_key(url))
        }
        c_tokens = title_tokens(candidate.title)
        c_ts = candidate.published_at.timestamp() if candidate.published_at else None

        candidate_group_ids: set[int] = set()
        if c_doi and c_doi in by_doi:
            candidate_group_ids.update(by_doi[c_doi])
        for url_key in c_urls:
            if url_key in by_url:
                candidate_group_ids.update(by_url[url_key])
        if len(c_tokens) >= 3:
            token_hits: Counter[int] = Counter()
            for tok in c_tokens:
                for gid in by_token.get(tok, ()):
                    token_hits[gid] += 1
            for gid, hits in token_hits.items():
                if hits >= 3:
                    candidate_group_ids.add(gid)

        matched_gid: int | None = None
        for gid in sorted(candidate_group_ids):
            for m_doi, m_urls, m_tokens, m_ts in group_meta[gid]:
                if c_doi and m_doi and c_doi == m_doi:
                    matched_gid = gid
                    break
                if c_urls and m_urls and (c_urls & m_urls):
                    matched_gid = gid
                    break
                if c_ts is not None and m_ts is not None and abs(c_ts - m_ts) > 48 * 3600:
                    continue
                shared = len(c_tokens & m_tokens)
                if shared >= 3 and (
                    token_jaccard(c_tokens, m_tokens) >= 0.60
                    or shared / min(len(c_tokens), len(m_tokens)) >= 0.75
                ):
                    matched_gid = gid
                    break
            if matched_gid is not None:
                break

        if matched_gid is None:
            matched_gid = len(groups)
            groups.append([candidate])
            group_meta.append([(c_doi, c_urls, c_tokens, c_ts)])
        else:
            groups[matched_gid].append(candidate)
            group_meta[matched_gid].append((c_doi, c_urls, c_tokens, c_ts))

        if c_doi:
            by_doi.setdefault(c_doi, set()).add(matched_gid)
        for url_key in c_urls:
            by_url.setdefault(url_key, set()).add(matched_gid)
        for tok in c_tokens:
            by_token.setdefault(tok, set()).add(matched_gid)

    merged: list[UnifiedCandidate] = []
    merge_notes: list[dict[str, Any]] = []
    for group in groups:
        if len(group) == 1:
            merged.append(group[0])
            continue

        def _winner_key(c: UnifiedCandidate) -> tuple[int, int, int, float, str]:
            original_lang_direct = int(
                c.provider_kind == "feed"
                and _base_lang(c.language) in preferred_non_en
                and c.effective_words >= 25
            )
            fresh_direct = int(c.provider_kind == "feed" and c.fresh_since_kagi_batch and c.effective_words >= 25)
            richness = min(c.effective_words, 500) + (60 if c.image and c.image.data else 0)
            return (original_lang_direct, fresh_direct, richness, c.base_priority, c.story_key)

        winner = max(group, key=_winner_key)
        all_urls = tuple(sorted({url for member in group for url in (member.canonical_url, *member.source_urls) if url}))
        all_providers = tuple(dict.fromkeys(member.provider for member in group))
        fresh = any(member.fresh_since_kagi_batch for member in group)
        doi = winner.doi or next((member.doi for member in group if member.doi), None)
        merged_candidate = replace(
            winner,
            source_urls=all_urls,
            merged_providers=all_providers,
            fresh_since_kagi_batch=fresh,
            doi=doi,
        )
        merged.append(merged_candidate)
        merge_notes.append({
            "kept_story_key": winner.story_key,
            "kept_provider": winner.provider,
            "kept_language": winner.language,
            "merged_providers": list(all_providers),
            "title": winner.title,
        })
    return merged, merge_notes


def _local_civic_adjustment(
    text: str,
    *,
    title: str,
    is_local: bool,
    local_hit: bool,
    profile: ReaderProfile,
    has_specific_match: bool,
) -> tuple[float, bool]:
    """Reward configured useful local categories and demote partisan rows when politics_government == 0."""
    useful_hit = False
    title_useful_hit = False
    if (is_local or local_hit) and profile.local_information.useful_categories:
        for category in profile.local_information.useful_categories:
            vocab = _LOCAL_USEFUL_CATEGORY_TERMS.get(category, (category.replace("_", " "),))
            if has_term(title, vocab):
                useful_hit = True
                title_useful_hit = True
                break
            if has_term(text, vocab):
                useful_hit = True
    partisan_title = has_term(title, _PARTISAN_POLITICS_TERMS)
    partisan_text = partisan_title or has_term(text, _PARTISAN_POLITICS_TERMS)
    if (
        profile.broad_interests.get("politics_government", 1) == 0
        and not has_specific_match
        and partisan_title
        and not title_useful_hit
    ):
        return -1.6, False
    adjustment = 1.1 if useful_hit else 0.0
    if (
        profile.broad_interests.get("politics_government", 1) == 0
        and not has_specific_match
        and not useful_hit
        and partisan_text
    ):
        adjustment -= 1.6
    return round(adjustment, 3), useful_hit


def _profile_boost(candidate: UnifiedCandidate, profile: ReaderProfile) -> tuple[float, list[str]]:
    text = f"{candidate.title} {candidate.plain_text}"
    contributions: list[tuple[float, str, bool]] = []
    seen_topics: set[str] = set()
    specific_table = profile.specific_interests or profile.interests

    for is_specific, table, mult in (
        (True, specific_table, 1.0),
        (False, profile.broad_interests, 0.45),
    ):
        for topic, weight in table.items():
            if weight <= 0 or topic in seen_topics:
                continue
            vocab = profile_terms(topic)
            if not profile_topic_matches(text, topic, title=candidate.title):
                continue
            context = profile.contextual_interests.get(topic, ())
            if context and not has_term(text, tuple(context)):
                continue
            if topic == "artificial_intelligence" and not has_ai_mechanism(text, candidate.title):
                continue
            seen_topics.add(topic)
            title_hit = has_term(candidate.title, vocab)
            contribution = round(weight * mult * (1.35 if title_hit else 0.9), 3)
            contributions.append((contribution, topic, is_specific))

    contributions.sort(key=lambda row: (-row[0], row[1]))
    matched = [topic for _, topic, _ in contributions]
    has_specific = any(is_spec for _, _, is_spec in contributions)
    top_score = sum(
        contrib * (1.0 if idx == 0 else 0.5 if idx == 1 else 0.25)
        for idx, (contrib, _, _) in enumerate(contributions[:3])
    )

    is_non_english = _base_lang(candidate.language) != "en"
    feed_tag_bonus = 0.0
    if candidate.topics:
        if is_non_english and not contributions:
            # Non-English specialist feeds cannot rely on English keyword tables alone.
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
            # For English feeds with real content hits, configured feed topics are a small tiebreaker.
            for topic in candidate.topics:
                if specific_table.get(topic, 0) > 0:
                    feed_tag_bonus += 0.15
                elif profile.broad_interests.get(topic, 0) > 0:
                    feed_tag_bonus += 0.08
            feed_tag_bonus = min(feed_tag_bonus, 0.30)

    places = tuple(
        place for place in (profile.city, profile.country_region, *profile.nearby_regions)
        if place
    )
    local_allowed = profile.local_information.policy != "none" and profile.local_information.appetite > 0
    local_hit = bool(
        local_allowed
        and (
            (places and has_term(text, places))
            or (candidate.is_local and is_non_english)
        )
    )
    local_score = 0.0
    if local_hit:
        matched.append("local_place")
        local_score = 0.8 * profile.local_information.appetite

    civic_adj, useful_hit = _local_civic_adjustment(
        text,
        title=candidate.title,
        is_local=candidate.is_local,
        local_hit=local_hit,
        profile=profile,
        has_specific_match=has_specific,
    )
    if useful_hit and "local_useful" not in matched:
        matched.append("local_useful")

    total = max(0.0, top_score + feed_tag_bonus + local_score + civic_adj)
    return round(total, 3), matched


def _score_candidate(
    candidate: UnifiedCandidate,
    profile: ReaderProfile,
    now: datetime,
) -> tuple[bool, float, str, list[str]]:
    """Provider-fair, multilingual scoring across direct feeds, Kagi briefings, and research."""
    if candidate.effective_words < 12 and candidate.provider_kind == "feed":
        return False, 0.0, "headline_only_thin_entry", []

    if candidate.provider_kind == "research":
        if candidate.published_at is not None:
            age_days = max(0.0, (now - candidate.published_at).total_seconds() / 86400.0)
            recency = 1.4 if age_days <= 7 else 0.9 if age_days <= 21 else 0.3 if age_days <= 60 else -0.8
        else:
            recency = 0.0
    elif candidate.published_at is not None:
        age_hours = max(0.0, (now - candidate.published_at).total_seconds() / 3600.0)
        recency = 1.2 if age_hours <= 12 else 0.8 if age_hours <= 24 else 0.4 if age_hours <= 48 else 0.1
    else:
        # Undated feed entries must not masquerade as fresh 24-hour items.
        recency = 0.15

    if candidate.provider_kind == "feed":
        boost, matched = _profile_boost(candidate, profile)
        priority_bonus = min(max(candidate.base_priority, 0.0), 3.0) * 0.45
        if candidate.effective_words >= 180:
            length_adj = 0.7
        elif candidate.effective_words >= 100:
            length_adj = 0.2
        elif candidate.is_local:
            length_adj = -0.6 if candidate.effective_words < 40 else 0.0
        elif _base_lang(candidate.language) == "en":
            length_adj = -3.5 if candidate.effective_words < 65 else -2.2
        else:
            length_adj = -1.0 if candidate.effective_words < 40 else 0.0

        if matched:
            fresh_bonus = 0.45 if candidate.fresh_since_kagi_batch else 0.0
            score = 2.6 + boost + priority_bonus + recency + length_adj + fresh_bonus
            reason = "fresh_since_kagi_batch" if candidate.fresh_since_kagi_batch else "direct_feed_matched"
        else:
            # Admitted at low fallback score for bare feed-only configs; never outranks real matches.
            score = max(0.5, 1.5 + priority_bonus + recency * 0.5 + length_adj)
            reason = "direct_feed_unmatched"
        return True, round(score, 3), reason, matched

    if candidate.provider_kind == "kagi" and candidate.raw_story is not None:
        rel = profile_relevance(candidate.raw_story, profile)
        info = editorial_information_value(candidate.raw_story)
        matched = [m["interest"] for m in rel.get("matched_interests", ()) if m.get("gate_qualified")]
        has_specific = any(m.get("level") == "specific" for m in rel.get("matched_interests", ()))
        local_hit = bool(rel.get("local_relevance", {}).get("qualifies")) or (
            candidate.is_local
            and profile.local_information.policy != "none"
            and profile.local_information.appetite > 0
        )
        civic_adj, useful_hit = _local_civic_adjustment(
            f"{candidate.title} {candidate.plain_text}",
            title=candidate.title,
            is_local=candidate.is_local,
            local_hit=local_hit,
            profile=profile,
            has_specific_match=has_specific,
        )
        if useful_hit and "local_useful" not in matched:
            matched.append("local_useful")
        if rel.get("passed") or local_hit:
            info_bonus = 1.4 if info["level"] == "substantial" else 0.7 if info["level"] == "supported" else 0.0
            base_rel = float(rel["score"]) if rel.get("passed") else round(0.8 * profile.local_information.appetite, 3)
            score = max(1.0, 2.8 + base_rel + civic_adj + info_bonus + candidate.base_priority * 0.5 + recency * 0.6)
            reason = str(rel["reason"]) if rel.get("passed") else "matches configured local area"
            return True, round(score, 3), reason, matched
        if profile.world_news_appetite > 0 and info["level"] in {"substantial", "supported"}:
            info_bonus = 0.6 if info["level"] == "substantial" else 0.2
            score = max(
                1.0,
                2.4 + profile.world_news_appetite * 1.1 + info_bonus + candidate.base_priority * 0.5 + recency * 0.4 + min(0.0, civic_adj),
            )
            return True, round(score, 3), "world_news_digest", ["world"]
        return False, 0.0, str(rel.get("reason", "below_profile_threshold")), matched

    # Research / releases must match reader interests so unrelated papers never slip in.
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
        score = 2.5 + boost + recency * 0.4
        return True, round(score, 3), "profile_topic_match", matched
    return False, 0.0, "no_profile_interest_match", []


def _section_order_key(section: str) -> tuple[int, str]:
    lowered = section.casefold()
    if lowered in {"local", "city", "regional"}:
        return (0, lowered)
    if lowered in {"world", "world news", "news"}:
        return (1, lowered)
    if lowered in {"research & releases", "curiosities", "science", "technology", "tech"}:
        return (3, lowered)
    return (2, lowered)


def compose_unified(
    candidates: list[UnifiedCandidate],
    config: AguConfig,
    prior_state: dict[str, Any],
    *,
    now: datetime,
    issue_date: Any,
) -> tuple[Edition, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:
    """Filter, score, deduplicate, and pack stories into a finite multilingual Edition."""
    allowed_langs = {_base_lang(lang) for lang in (*config.edition.languages, *config.profile.languages)}
    deduped, merge_notes = deduplicate_candidates(candidates, config.edition.languages)

    evaluated: list[tuple[float, UnifiedCandidate, dict[str, Any]]] = []
    decisions: list[dict[str, Any]] = []

    for candidate in deduped:
        content_lower = f"{candidate.title} {candidate.plain_text}".casefold()
        excluded_term = next(
            (term for term in config.profile.exclusions if _matches_exclusion_term(term, content_lower)),
            None,
        )
        decision: dict[str, Any] = {
            "story_key": candidate.story_key,
            "title": candidate.title,
            "provider": candidate.provider,
            "merged_providers": list(candidate.merged_providers),
            "language": candidate.language,
            "section": candidate.section,
            "reading_seconds": candidate.reading_seconds,
            "effective_words": candidate.effective_words,
            "fresh_since_kagi_batch": candidate.fresh_since_kagi_batch,
            "selected": False,
            "continuity": "new",
        }
        if excluded_term:
            decision["status"] = "excluded"
            decision["reason"] = f"matched exclusion: {excluded_term}"
            decisions.append(decision)
            continue

        if candidate.provider_kind != "feed" and allowed_langs and _base_lang(candidate.language) not in allowed_langs:
            decision["status"] = "filtered_language"
            decision["reason"] = f"language {candidate.language} not in configured languages"
            decisions.append(decision)
            continue

        prior_match = match_prior_story(
            prior_state,
            story_key=candidate.story_key,
            canonical_url=candidate.canonical_url,
            doi=candidate.doi,
            source_urls=candidate.source_urls,
            title=candidate.title,
            now=now,
        )
        working = candidate
        if prior_match is not None:
            prior_key, prior_row, match_reason = prior_match
            new_claims = new_update_claims(
                list(candidate.update_claims), list(prior_row.get("update_claims", ()))
            )
            content_changed = (
                candidate.content_hash != prior_row.get("content_hash")
                and candidate.effective_words >= 40
                and bool(new_claims)
            )
            if not new_claims and not content_changed:
                decision["status"] = "suppressed_repeat"
                decision["continuity"] = "repeat"
                decision["prior_story_key"] = prior_key
                decision["reason"] = f"already published ({match_reason})"
                decisions.append(decision)
                continue
            decision["continuity"] = "material_update"
            decision["prior_story_key"] = prior_key
            working = replace(
                candidate,
                story_key=prior_key,
                body_xhtml='<p class="editorial-label">Update</p>' + candidate.body_xhtml,
            )

        admitted, score, reason, matched_topics = _score_candidate(working, config.profile, now)
        decision["score"] = score
        decision["matched_topics"] = matched_topics
        decision["reason"] = reason
        if not admitted:
            decision["status"] = "filtered_relevance"
            decisions.append(decision)
            continue

        decision["status"] = "eligible"
        decisions.append(decision)
        evaluated.append((score, working, decision))

    evaluated.sort(
        key=lambda row: (
            -row[0],
            -(row[1].published_at.timestamp() if row[1].published_at else 0.0),
            row[1].story_key,
        )
    )

    target_seconds = config.edition.target_minutes * 60
    maximum_seconds = config.edition.maximum_minutes * 60
    article_cap_seconds = (
        config.edition.max_article_seconds
        if config.edition.max_article_seconds is not None
        else min(maximum_seconds, max(180, int(target_seconds * 0.35)))
    )
    used_seconds = 0
    feed_counts: Counter[str] = Counter()
    research_provider_counts: Counter[str] = Counter()
    section_counts: Counter[str] = Counter()
    selected_rows: list[tuple[UnifiedCandidate, dict[str, Any]]] = []
    selected_keys: set[str] = set()
    research_providers_in_pool = {
        candidate.source_id
        for _, candidate, _ in evaluated
        if candidate.provider_kind == "research"
    }
    research_provider_cap = 1 if len(research_providers_in_pool) >= 2 else config.edition.max_per_feed
    has_substantive_pool = any(score >= _PASS1_MIN_SCORE for score, _, _ in evaluated)

    def _try_admit(candidate: UnifiedCandidate, decision: dict[str, Any]) -> bool:
        nonlocal used_seconds
        if candidate.story_key in selected_keys:
            return False
        if candidate.reading_seconds > article_cap_seconds:
            decision["status"] = "too_long"
            decision["reason"] = f"exceeds single-article morning cap ({article_cap_seconds}s)"
            return False
        if candidate.provider_kind == "feed" and feed_counts[candidate.source_id] >= config.edition.max_per_feed:
            decision["status"] = "capped_feed"
            decision["reason"] = f"reached max_per_feed ({config.edition.max_per_feed})"
            return False
        if (
            candidate.provider_kind == "research"
            and research_provider_counts[candidate.source_id] >= research_provider_cap
        ):
            decision["status"] = "capped_provider"
            decision["reason"] = f"reached research provider diversity cap ({research_provider_cap})"
            return False
        if section_counts[candidate.section] >= config.edition.max_per_section:
            decision["status"] = "capped_section"
            decision["reason"] = f"reached max_per_section ({config.edition.max_per_section})"
            return False
        cost = candidate.reading_seconds
        if used_seconds + cost > maximum_seconds:
            decision["status"] = "over_budget"
            decision["reason"] = "exceeds maximum reading-time budget"
            return False
        if used_seconds >= target_seconds:
            decision["status"] = "budget_full"
            decision["reason"] = "target reading-time budget reached"
            return False

        used_seconds += cost
        selected_keys.add(candidate.story_key)
        if candidate.provider_kind == "feed":
            feed_counts[candidate.source_id] += 1
        elif candidate.provider_kind == "research":
            research_provider_counts[candidate.source_id] += 1
        section_counts[candidate.section] += 1
        decision["selected"] = True
        decision["status"] = "selected"
        selected_rows.append((candidate, decision))
        return True

    # Pass 1: give each section with a genuinely relevant lead story a fair first slot.
    # Readers with high local appetite (>= 2) get their best qualifying local story reserved first.
    seen_sections: set[str] = set()
    if (
        config.profile.local_information.policy != "none"
        and config.profile.local_information.appetite >= 2
    ):
        for score, candidate, decision in evaluated:
            if has_substantive_pool and score < _PASS1_MIN_SCORE:
                continue
            if not (candidate.is_local or candidate.section.casefold() == "local"):
                continue
            if _try_admit(candidate, decision):
                seen_sections.add(candidate.section.casefold())
                break

    for score, candidate, decision in evaluated:
        if has_substantive_pool and score < _PASS1_MIN_SCORE:
            continue
        sec_key = candidate.section.casefold()
        if sec_key in seen_sections:
            continue
        if _try_admit(candidate, decision):
            seen_sections.add(sec_key)

    # Pass 2: fill remaining finite reading budget by strongest overall score without low-value filler.
    for score, candidate, decision in evaluated:
        if candidate.reading_seconds > article_cap_seconds:
            if decision["status"] == "eligible":
                decision["status"] = "too_long"
                decision["reason"] = f"exceeds single-article morning cap ({article_cap_seconds}s)"
            continue
        if has_substantive_pool and score < 4.5:
            if decision["status"] == "eligible":
                decision["status"] = "filtered_low_score"
                decision["reason"] = "below edition quality floor (underfill preferred over filler)"
            continue
        _try_admit(candidate, decision)

    # Calm section ordering: Local -> World/News -> Custom feed sections -> Research & Releases
    selected_rows.sort(
        key=lambda pair: (
            _section_order_key(pair[0].section),
            -float(pair[1].get("score", 0.0)),
            pair[0].story_key,
        )
    )

    items: list[Item] = []
    ledger_stories: list[dict[str, Any]] = []
    for candidate, decision in selected_rows:
        items.append(
            Item(
                key=candidate.story_key,
                source_id=candidate.source_id,
                source_name=candidate.source_name,
                source_priority=int(round(candidate.base_priority)),
                source_item_id=candidate.story_key,
                canonical_url=candidate.canonical_url,
                title=candidate.title,
                author=None,
                published_at=candidate.published_at,
                first_seen_at=now,
                body_xhtml=candidate.body_xhtml,
                has_full_feed_content=candidate.provider_kind == "feed",
                estimated_reading_minutes=max(1, (candidate.reading_seconds + 30) // 60),
                image=candidate.image,
                section=candidate.section,
                navigation_title=navigation_title(candidate.title),
                publication_date_display=candidate.publication_date_display,
                language=candidate.language,
            )
        )
        ledger_stories.append({
            "story_key": candidate.story_key,
            "canonical_url": candidate.canonical_url,
            "doi": candidate.doi,
            "title": candidate.title,
            "language": candidate.language,
            "provider": candidate.provider,
            "section": candidate.section,
            "published_at": candidate.published_at.isoformat() if candidate.published_at else None,
            "reading_seconds": candidate.reading_seconds,
            "update_claims": list(candidate.update_claims),
            "source_urls": list(candidate.source_urls),
            "content_hash": candidate.content_hash,
            "fresh_since_kagi_batch": candidate.fresh_since_kagi_batch,
            "continuity": decision["continuity"],
            "has_image": bool(candidate.image and candidate.image.data),
        })

    identity_payload = {
        "issue_date": str(issue_date),
        "profile": config.profile_name,
        "items": [
            (item.key, item.language, item.section, item.body_xhtml)
            for item in items
        ],
    }
    edition_id = "urn:sha256:" + _sha256(
        json.dumps(identity_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    edition = Edition(
        id=edition_id,
        profile_name=config.profile_name,
        generated_at=now,
        publication_date=issue_date,
        target_reading_minutes=config.edition.target_minutes,
        items=tuple(items),
        reading_time_seconds=used_seconds,
    )
    return edition, ledger_stories, decisions, merge_notes, used_seconds


def _default_snapshot_dir(parent: Path, now: datetime) -> Path:
    base = parent / "snapshot"
    if not base.exists():
        return base
    stamp = now.strftime("%H%M%S")
    candidate = parent / f"snapshot-{stamp}"
    counter = 1
    while candidate.exists():
        candidate = parent / f"snapshot-{stamp}-{counter}"
        counter += 1
    return candidate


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
    tz = ZoneInfo(config.edition.timezone)
    issue_date = now.astimezone(tz).date()
    pub = _publication_config(config.edition)
    if review:
        pub = replace(pub, title=f"{pub.title} (Review)", title_page_title=f"{pub.title} (Review)")

    target_epub = Path(output_path) if output_path else (config.edition.output_dir / issue_date.isoformat() / default_output_path(pub, now).name)
    target_snapshot = Path(snapshot_dir) if snapshot_dir else _default_snapshot_dir(target_epub.parent, now)

    with AguState(config.edition.state_db) as state:
        capture_unified_snapshot(
            config,
            target_snapshot,
            state,
            as_of=now,
            update_feed_cache=not review,
        )
        candidates, prior_state, meta = load_unified_snapshot(target_snapshot, config)
        edition, ledger_stories, decisions, merge_notes, used_seconds = compose_unified(
            candidates, config, prior_state, now=now, issue_date=issue_date
        )
        if config.edition.fetch_images and edition.items:
            selected_orig_keys = {d["story_key"] for d in decisions if d.get("selected")}
            selected_candidates = [c for c in candidates if c.story_key in selected_orig_keys]
            images_added = False

            kagi_dir = target_snapshot / "kagi"
            kagi_to_fetch = [
                c.raw_story
                for c in selected_candidates
                if c.provider_kind == "kagi"
                and c.raw_story is not None
                and c.raw_story.image_candidates
                and not (c.image and c.image.data)
            ]
            if kagi_to_fetch and (kagi_dir / "manifest.json").exists():
                try:
                    kagi_img_results = capture_kagi_images(kagi_dir, kagi_to_fetch)
                    if any(row.get("status") == "embedded" for row in kagi_img_results):
                        images_added = True
                except Exception:
                    pass

            feed_by_id = {feed.id: feed for feed in config.feeds}
            existing_hrefs = {
                c.image.href for c in selected_candidates if c.image and c.image.data
            }
            missing_feed_items = tuple(
                Item(
                    key=c.story_key,
                    source_id=c.source_id,
                    source_name=c.source_name,
                    source_priority=0,
                    source_item_id=c.story_key,
                    canonical_url=c.canonical_url,
                    title=c.title,
                    author=None,
                    published_at=c.published_at,
                    first_seen_at=now,
                    body_xhtml=c.body_xhtml,
                )
                for c in selected_candidates
                if c.provider_kind == "feed"
                and c.canonical_url
                and c.source_id in feed_by_id
                and not (c.image and c.image.data)
            )
            if missing_feed_items:
                fetched_feed_images = asyncio.run(
                    embed_selected_feed_images(
                        missing_feed_items, feed_by_id, pub, existing_hrefs=existing_hrefs
                    )
                )
                if fetched_feed_images:
                    _save_selected_feed_images(target_snapshot, fetched_feed_images)
                    images_added = True

            if images_added:
                candidates, prior_state, meta = load_unified_snapshot(target_snapshot, config)
                edition, ledger_stories, decisions, merge_notes, used_seconds = compose_unified(
                    candidates, config, prior_state, now=now, issue_date=issue_date
                )

        build_epub(edition, pub, target_epub)
        epub_sha256 = _sha256(target_epub.read_bytes())

        if not review:
            state.record_edition(
                edition_id=edition.id,
                issue_date=issue_date.isoformat(),
                generated_at=now,
                title=pub.title,
                epub_path=target_epub,
                epub_sha256=epub_sha256,
                snapshot_dir=target_snapshot,
                reading_seconds=used_seconds,
                stories=ledger_stories,
                kagi_batch_id=meta.get("kagi_batch_id"),
                kagi_batch_created_at=meta.get("kagi_batch_created_at"),
            )

    kobo_record: dict[str, Any] | None = None
    kobo_dir = None if (review or no_kobo) else (publish_kobo or config.kobo_state_dir)
    if kobo_dir is not None:
        store = KoboSyncStore(Path(kobo_dir))
        profile_slug = re.sub(r"[^a-z0-9-]+", "-", config.profile_name.casefold()).strip("-") or "default"
        published = store.publish(target_epub, profile=profile_slug, day=issue_date.isoformat())
        pruned_count = 0
        if config.kobo_keep_latest is not None:
            pruned_count = len(store.prune(config.kobo_keep_latest, profile=profile_slug))
        kobo_record = {
            "state_dir": str(Path(kobo_dir).resolve()),
            "book_id": published.book_id,
            "title": published.title,
            "pruned_count": pruned_count,
        }

    report = _build_report(
        edition=edition,
        epub_path=target_epub,
        epub_sha256=epub_sha256,
        meta=meta,
        ledger_stories=ledger_stories,
        decisions=decisions,
        merge_notes=merge_notes,
        used_seconds=used_seconds,
        config=config,
        replay=False,
        review=review,
        kobo_record=kobo_record,
    )
    _atomic_json(target_epub.parent / "diagnostics.json", report)
    return report


def replay_edition(
    config: AguConfig,
    snapshot_dir: Path,
    *,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Deterministically rebuild an EPUB from an immutable snapshot with zero network or DB writes."""
    root = Path(snapshot_dir)
    candidates, prior_state, meta = load_unified_snapshot(root, config)
    now = _parse_iso(meta.get("captured_at")) or datetime.now(UTC)
    tz = ZoneInfo(config.edition.timezone)
    issue_date = now.astimezone(tz).date()
    pub = _publication_config(config.edition)
    target_epub = Path(output_path) if output_path else (root.parent / f"replay-{default_output_path(pub, now).name}")

    edition, ledger_stories, decisions, merge_notes, used_seconds = compose_unified(
        candidates, config, prior_state, now=now, issue_date=issue_date
    )
    build_epub(edition, pub, target_epub)
    epub_sha256 = _sha256(target_epub.read_bytes())

    report = _build_report(
        edition=edition,
        epub_path=target_epub,
        epub_sha256=epub_sha256,
        meta=meta,
        ledger_stories=ledger_stories,
        decisions=decisions,
        merge_notes=merge_notes,
        used_seconds=used_seconds,
        config=config,
        replay=True,
        review=True,
        kobo_record=None,
    )
    _atomic_json(target_epub.parent / "replay-diagnostics.json", report)
    return report


def _build_report(
    *,
    edition: Edition,
    epub_path: Path,
    epub_sha256: str,
    meta: dict[str, Any],
    ledger_stories: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    merge_notes: list[dict[str, Any]],
    used_seconds: int,
    config: AguConfig,
    replay: bool,
    review: bool,
    kobo_record: dict[str, Any] | None,
) -> dict[str, Any]:
    languages = Counter(story["language"] for story in ledger_stories)
    providers = Counter(story["provider"] for story in ledger_stories)
    return {
        "edition_id": edition.id,
        "issue_date": edition.publication_date.isoformat(),
        "generated_at": edition.generated_at.isoformat(),
        "epub_path": str(epub_path.resolve()),
        "epub_sha256": epub_sha256,
        "snapshot_path": meta["snapshot_path"],
        "reading_seconds": used_seconds,
        "target_seconds": config.edition.target_minutes * 60,
        "maximum_seconds": config.edition.maximum_minutes * 60,
        "story_count": len(ledger_stories),
        "candidate_count": len(decisions),
        "merged_duplicates": merge_notes,
        "fresh_since_kagi_count": sum(1 for s in ledger_stories if s.get("fresh_since_kagi_batch")),
        "languages": dict(languages),
        "providers": dict(providers),
        "kagi_batch_id": meta.get("kagi_batch_id"),
        "kagi_batch_created_at": meta.get("kagi_batch_created_at"),
        "kagi_error": meta.get("kagi_error"),
        "research_errors": meta.get("research_errors", []),
        "feed_health": meta.get("feed_health", []),
        "selected_stories": [
            {
                "story_key": s["story_key"],
                "title": s["title"],
                "section": s["section"],
                "provider": s["provider"],
                "language": s["language"],
                "reading_seconds": s["reading_seconds"],
                "fresh_since_kagi_batch": s["fresh_since_kagi_batch"],
                "continuity": s["continuity"],
                "has_image": s.get("has_image", False),
                "canonical_url": s["canonical_url"],
            }
            for s in ledger_stories
        ],
        "decisions": decisions,
        "state_db": str(config.edition.state_db.resolve()),
        "state_written": not review and not replay,
        "replay": replay,
        "review": review,
        "kobo": kobo_record,
    }
