"""Local-only settings app (`agu setup` / `agu init --web`) for agu.toml.

Binds strictly to loopback (127.0.0.1 / localhost), requires a per-session CSRF token
and same-origin header on every POST, validates every rendered configuration through
``load_agu_config`` before saving, and performs atomic file replacement with backup.
Zero cloud services, zero external assets, zero hardcoded personal profiles.
"""
from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
from importlib import resources
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading
import tomllib
from typing import Any
from urllib.parse import urlsplit
import webbrowser

from .feeds_manage import parse_opml_bytes, slugify_feed_id
from .http_client import validate_public_url
from .reading_time import normalize_language_tag
from .unified import (
    AguConfig,
    _LOCAL_USEFUL_CATEGORY_TERMS,
    load_agu_config,
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_BARE_TOML_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+\Z")
_FEED_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
_MAX_BODY_BYTES = 1_000_000

BROAD_INTEREST_KEYS: frozenset[str] = frozenset({
    "world_affairs",
    "science",
    "culture_arts",
    "business_economy",
    "health_medicine",
    "environment_climate",
    "education",
    "philosophy",
    "technology",
    "architecture",
})

TOPIC_SUGGESTIONS: tuple[tuple[str, str], ...] = (
    ("world_affairs", "World Affairs"),
    ("science", "Science"),
    ("culture_arts", "Culture & Arts"),
    ("business_economy", "Economics & Business"),
    ("health_medicine", "Health & Medicine"),
    ("environment_climate", "Climate & Environment"),
    ("education", "Education"),
    ("philosophy", "Philosophy"),
    ("psychology", "Psychology"),
    ("architecture", "Architecture"),
    ("design", "Design"),
    ("craftsmanship", "Craftsmanship"),
    ("technology", "Technology"),
    ("artificial_intelligence", "AI & Models"),
    ("open_source", "Open Source"),
    ("unusual_science", "Unusual Science"),
    ("neuroscience", "Neuroscience"),
    ("pedagogy", "Teaching & Pedagogy"),
    ("robotics", "Robotics"),
)

LANGUAGE_CHOICES: tuple[tuple[str, str], ...] = (
    ("en", "English"),
    ("sq", "Shqip"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("es", "Español"),
    ("it", "Italiano"),
    ("pt", "Português"),
    ("nl", "Nederlands"),
    ("ja", "日本語"),
    ("zh", "中文"),
    ("ko", "한국어"),
)

LOCAL_CATEGORY_LABELS: dict[str, str] = {
    "education": "Schools & education",
    "university": "Universities",
    "science_research": "Science & labs",
    "technology_engineering": "Tech & engineering",
    "startups": "Startups & builders",
    "maker_spaces": "Workshops & makerspaces",
    "student_opportunities": "Student opportunities",
    "scholarships_grants": "Scholarships & grants",
    "conferences_workshops": "Talks & conferences",
    "public_events": "Public events & festivals",
    "design_art_culture": "Art, museums & culture",
    "civic_infrastructure": "Transit, roads & power",
    "public_services": "Weather & public services",
    "local_economy": "Local economy & jobs",
}

STARTER_FEEDS: tuple[dict[str, Any], ...] = (
    {
        "id": "bbc-world",
        "name": "BBC World",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "language": "en",
        "section": "World",
        "topics": ["world_affairs"],
        "priority": 2,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
    },
    {
        "id": "quanta",
        "name": "Quanta Magazine",
        "url": "https://www.quantamagazine.org/feed/",
        "language": "en",
        "section": "Science",
        "topics": ["science", "unusual_science"],
        "priority": 2,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
    },
    {
        "id": "guardian-culture",
        "name": "The Guardian Culture",
        "url": "https://www.theguardian.com/culture/rss",
        "language": "en",
        "section": "Culture & Arts",
        "topics": ["culture_arts"],
        "priority": 1,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
    },
    {
        "id": "aeon",
        "name": "Aeon Essays",
        "url": "https://aeon.co/feed.rss",
        "language": "en",
        "section": "Ideas & Culture",
        "topics": ["philosophy", "culture_arts"],
        "priority": 1,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
    },
    {
        "id": "lwn",
        "name": "LWN.net",
        "url": "https://lwn.net/headlines/rss",
        "language": "en",
        "section": "Software & Linux",
        "topics": ["open_source"],
        "priority": 1,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
    },
)

LOCAL_USEFUL_CATEGORIES: tuple[str, ...] = tuple(_LOCAL_USEFUL_CATEGORY_TERMS.keys())
RESEARCH_SOURCES: tuple[tuple[str, str], ...] = (
    ("openalex", "OpenAlex"),
    ("pubmed", "PubMed"),
    ("eric", "ERIC"),
    ("plos", "PLOS"),
    ("arxiv", "arXiv"),
    ("github", "GitHub"),
)
RESEARCH_SOURCE_IDS: tuple[str, ...] = tuple(code for code, _ in RESEARCH_SOURCES)
KAGI_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("world", "World"),
    ("business", "Business"),
    ("science", "Science"),
    ("tech", "Tech"),
    ("ai", "AI"),
    ("linux", "Linux"),
)


_FONT_ASSETS: tuple[str, ...] = (
    "inter-latin-wght-normal.woff2",
    "inter-latin-ext-wght-normal.woff2",
)


def _read_asset_text(name: str) -> str:
    return resources.files("ereader_digest").joinpath("assets", "setup", name).read_text(encoding="utf-8")


def _read_asset_bytes(name: str) -> bytes:
    return resources.files("ereader_digest").joinpath("assets", "setup", name).read_bytes()


def blank_form_state() -> dict[str, Any]:
    """Return a true start-from-zero configuration state with nothing pre-chosen."""
    return {
        "edition": {
            "title": "agu",
            "timezone": "UTC",
            "language": "en",
            "languages": ["en"],
            "minimum_minutes": 8,
            "target_minutes": 11,
            "maximum_minutes": 14,
            "lookback_hours": 36,
            "output_dir": "output",
            "state_db": "var/agu.sqlite3",
            "fetch_images": True,
            "grayscale_images": False,
            "strict_licensed_text": False,
            "max_per_feed": 3,
            "max_per_section": 6,
            "font_scale": 1.0,
            "cover_style": "aperture",
        },
        "profile": {
            "city": "",
            "country_region": "World",
            "nearby_regions": [],
            "world_news_appetite": 1,
            "exclusions": [],
            "broad_interests": {},
            "specific_interests": {},
            "preferred_sources": [],
            "tools": [],
            "contextual_interests": {},
            "local_information": {
                "appetite": 0,
                "policy": "none",
                "useful_categories": [],
            },
        },
        "providers": {
            "kagi": {
                "enabled": False,
                "categories": ["world", "science", "business"],
                "language": "en",
            },
            "research": {
                "enabled": False,
                "sources": list(RESEARCH_SOURCE_IDS),
                "window_days": 14,
            },
        },
        "kobo": {
            "enabled": False,
            "state_dir": "var/kobo",
            "keep_latest": 14,
        },
        "feeds": [],
    }


def default_form_state() -> dict[str, Any]:
    """Return a balanced, region-neutral starter configuration that builds out of the box."""
    state = blank_form_state()
    state["profile"]["broad_interests"] = {
        "world_affairs": 2,
        "science": 2,
        "culture_arts": 2,
    }
    state["feeds"] = [dict(feed) for feed in STARTER_FEEDS[:2]]
    return state


def load_form_state(config_path: Path | None, *, fresh: bool = False) -> tuple[dict[str, Any], bool]:
    """Hydrate form state from an existing agu.toml if present, else blank/neutral state."""
    if fresh:
        return blank_form_state(), False
    if config_path is None or not config_path.is_file():
        return default_form_state(), False

    resolved = config_path.resolve()
    with resolved.open("rb") as handle:
        raw = tomllib.load(handle)
    cfg = load_agu_config(resolved)

    edition_raw = raw.get("edition", {}) if isinstance(raw.get("edition"), dict) else {}
    kobo_raw = raw.get("kobo", {}) if isinstance(raw.get("kobo"), dict) else {}

    state: dict[str, Any] = {
        "edition": {
            "title": cfg.edition.title,
            "timezone": cfg.edition.timezone,
            "language": cfg.edition.language,
            "languages": list(cfg.edition.languages),
            "minimum_minutes": cfg.edition.minimum_minutes,
            "target_minutes": cfg.edition.target_minutes,
            "maximum_minutes": cfg.edition.maximum_minutes,
            "lookback_hours": cfg.edition.lookback_hours,
            "output_dir": str(edition_raw.get("output_dir") or "output"),
            "state_db": str(edition_raw.get("state_db") or "var/agu.sqlite3"),
            "fetch_images": cfg.edition.fetch_images,
            "grayscale_images": cfg.edition.grayscale_images,
            "strict_licensed_text": cfg.edition.strict_licensed_text,
            "max_per_feed": cfg.edition.max_per_feed,
            "max_per_section": cfg.edition.max_per_section,
            "font_scale": cfg.edition.font_scale,
            "cover_style": cfg.edition.cover_style or "none",
        },
        "profile": {
            "city": cfg.profile.city or "",
            "country_region": cfg.profile.country_region,
            "nearby_regions": list(cfg.profile.nearby_regions),
            "world_news_appetite": cfg.profile.world_news_appetite,
            "exclusions": list(cfg.profile.exclusions),
            "broad_interests": dict(cfg.profile.broad_interests),
            "specific_interests": dict(cfg.profile.specific_interests),
            "preferred_sources": list(cfg.profile.preferred_sources),
            "tools": list(cfg.profile.tools),
            "contextual_interests": {k: list(v) for k, v in cfg.profile.contextual_interests.items()},
            "local_information": {
                "appetite": cfg.profile.local_information.appetite,
                "policy": cfg.profile.local_information.policy,
                "useful_categories": list(cfg.profile.local_information.useful_categories),
            },
        },
        "providers": {
            "kagi": {
                "enabled": cfg.kagi.enabled,
                "categories": list(cfg.kagi.categories),
                "language": cfg.kagi.language,
            },
            "research": {
                "enabled": cfg.research.enabled,
                "sources": list(cfg.research.sources),
                "window_days": cfg.research.window_days,
            },
        },
        "kobo": {
            "enabled": cfg.kobo_state_dir is not None,
            "state_dir": str(kobo_raw.get("state_dir") or "var/kobo"),
            "keep_latest": cfg.kobo_keep_latest if cfg.kobo_keep_latest is not None else 14,
        },
        "feeds": [
            {
                "id": feed.id,
                "name": feed.name,
                "url": feed.url,
                "language": feed.language or "",
                "section": feed.section or "",
                "topics": list(feed.topics),
                "priority": feed.priority,
                "extract_linked_pages": feed.extract_linked_pages,
                "trusted_image_hosts": list(feed.trusted_image_hosts),
            }
            for feed in cfg.feeds
        ],
    }
    return state, True


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _toml_key(name: str) -> str:
    clean = name.strip()
    if not clean:
        raise ValueError("TOML key must not be empty")
    if _BARE_TOML_KEY_RE.fullmatch(clean):
        return clean
    return json.dumps(clean, ensure_ascii=False)


def _toml_str_list(values: list[str]) -> str:
    return "[" + ", ".join(_toml_str(item) for item in values) + "]"


def _clean_str_list(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
    elif isinstance(raw, list):
        items = [str(part).strip() for part in raw if isinstance(part, (str, int, float))]
    else:
        raise ValueError("expected a list of strings")
    return list(dict.fromkeys(item for item in items if item))


def _clean_int(raw: object, name: str, default: int, *, minimum: int, maximum: int) -> int:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ValueError(f"{name} must be an integer")
    try:
        value = int(raw)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be an integer") from error
    if value < minimum or value > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _clean_float(raw: object, name: str, default: float, *, minimum: float, maximum: float) -> float:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        raise ValueError(f"{name} must be a number")
    try:
        value = float(raw)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be a number") from error
    if value < minimum or value > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _clean_weights(raw: object, label: str) -> dict[str, int]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{label} must be a mapping")
    cleaned: dict[str, int] = {}
    seen_folded: set[str] = set()
    for raw_key, raw_weight in raw.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            continue
        key = raw_key.strip()
        weight = _clean_int(raw_weight, f"{label}.{key}", 0, minimum=0, maximum=3)
        if weight == 0:
            continue
        folded = key.casefold()
        if folded == "world" or folded in seen_folded:
            continue
        seen_folded.add(folded)
        cleaned[key] = weight
    return cleaned


def _unique_feed_id(raw_id: str, name: str, url: str, used: set[str]) -> str:
    candidate = raw_id.strip().lower()
    if not candidate or not _FEED_ID_RE.fullmatch(candidate):
        candidate = slugify_feed_id(name, url)
    if candidate not in used:
        used.add(candidate)
        return candidate
    suffix = 2
    while f"{candidate}-{suffix}" in used:
        suffix += 1
    chosen = f"{candidate}-{suffix}"
    used.add(chosen)
    return chosen


def render_agu_toml(payload: dict[str, Any]) -> str:
    """Render structured setup form state into clean, deterministic agu.toml text."""
    if not isinstance(payload, dict):
        raise ValueError("setup payload must be a JSON object")

    ed = payload.get("edition") if isinstance(payload.get("edition"), dict) else {}
    prof = payload.get("profile") if isinstance(payload.get("profile"), dict) else {}
    prov = payload.get("providers") if isinstance(payload.get("providers"), dict) else {}
    kobo = payload.get("kobo") if isinstance(payload.get("kobo"), dict) else {}
    raw_feeds = payload.get("feeds") if isinstance(payload.get("feeds"), list) else []

    title = str(ed.get("title") or "agu").strip() or "agu"
    timezone = str(ed.get("timezone") or "UTC").strip() or "UTC"
    raw_langs = _clean_str_list(ed.get("languages")) or ["en"]
    languages: list[str] = []
    for raw_tag in raw_langs:
        tag = normalize_language_tag(raw_tag)
        if tag is None:
            raise ValueError(f"invalid language code: {raw_tag!r}")
        if tag not in languages:
            languages.append(tag)
    primary_raw = str(ed.get("language") or languages[0]).strip()
    primary_lang = normalize_language_tag(primary_raw)
    if primary_lang is None:
        raise ValueError(f"invalid primary language code: {primary_raw!r}")
    if primary_lang not in languages:
        languages.insert(0, primary_lang)

    min_min = _clean_int(ed.get("minimum_minutes"), "minimum_minutes", 8, minimum=1, maximum=120)
    target_min = _clean_int(ed.get("target_minutes"), "target_minutes", 11, minimum=1, maximum=120)
    max_min = _clean_int(ed.get("maximum_minutes"), "maximum_minutes", 14, minimum=1, maximum=120)
    if not min_min <= target_min <= max_min:
        raise ValueError("reading minutes must satisfy minimum <= target <= maximum")

    lookback = _clean_int(ed.get("lookback_hours"), "lookback_hours", 36, minimum=1, maximum=720)
    output_dir = str(ed.get("output_dir") or "output").strip() or "output"
    state_db = str(ed.get("state_db") or "var/agu.sqlite3").strip() or "var/agu.sqlite3"
    fetch_images = bool(ed.get("fetch_images", True))
    grayscale_images = bool(ed.get("grayscale_images", False))
    strict_licensed = bool(ed.get("strict_licensed_text", False))
    max_per_feed = _clean_int(ed.get("max_per_feed"), "max_per_feed", 3, minimum=1, maximum=25)
    max_per_section = _clean_int(ed.get("max_per_section"), "max_per_section", 6, minimum=1, maximum=40)
    font_scale = _clean_float(ed.get("font_scale"), "font_scale", 1.0, minimum=0.5, maximum=3.0)
    cover_style = str(ed.get("cover_style") or "aperture").strip().lower()
    if cover_style not in {"aperture", "broadsheet", "none"}:
        raise ValueError("cover_style must be 'aperture', 'broadsheet', or 'none'")

    city = str(prof.get("city") or "").strip()
    country_region = str(prof.get("country_region") or "World").strip() or "World"
    nearby_regions = _clean_str_list(prof.get("nearby_regions"))
    exclusions = _clean_str_list(prof.get("exclusions"))
    preferred_sources = _clean_str_list(prof.get("preferred_sources"))
    tools = _clean_str_list(prof.get("tools"))
    world_appetite = _clean_int(prof.get("world_news_appetite"), "world_news_appetite", 1, minimum=0, maximum=3)

    broad = _clean_weights(prof.get("broad_interests"), "broad_interests")
    specific = _clean_weights(prof.get("specific_interests"), "specific_interests")
    specific_folded = {k.casefold() for k in specific}
    broad = {k: v for k, v in broad.items() if k.casefold() not in specific_folded}

    raw_ctx = prof.get("contextual_interests") if isinstance(prof.get("contextual_interests"), dict) else {}
    contextual: dict[str, list[str]] = {}
    for ctx_key, ctx_vals in raw_ctx.items():
        if not isinstance(ctx_key, str) or not ctx_key.strip():
            continue
        cleaned_terms = _clean_str_list(ctx_vals)
        if cleaned_terms:
            contextual[ctx_key.strip().casefold()] = cleaned_terms

    local_raw = prof.get("local_information") if isinstance(prof.get("local_information"), dict) else {}
    local_appetite = _clean_int(local_raw.get("appetite"), "local_information.appetite", 0, minimum=0, maximum=3)
    local_policy = str(local_raw.get("policy") or ("ordinary" if local_appetite else "none")).strip()
    if local_policy not in {"ordinary", "utility_only", "exception_only", "none"}:
        raise ValueError(f"unknown local policy: {local_policy!r}")
    if local_appetite == 0 and local_policy != "none":
        local_policy = "none"
    local_categories = _clean_str_list(local_raw.get("useful_categories"))

    kagi_raw = prov.get("kagi") if isinstance(prov.get("kagi"), dict) else {}
    kagi_enabled = bool(kagi_raw.get("enabled", False))
    kagi_categories = _clean_str_list(kagi_raw.get("categories")) or ["world", "science", "business"]
    kagi_lang = normalize_language_tag(str(kagi_raw.get("language") or primary_lang)) or primary_lang

    res_raw = prov.get("research") if isinstance(prov.get("research"), dict) else {}
    res_enabled = bool(res_raw.get("enabled", False))
    res_sources = [src for src in _clean_str_list(res_raw.get("sources")) if src in RESEARCH_SOURCE_IDS]
    if not res_sources:
        res_sources = list(RESEARCH_SOURCE_IDS)
    res_window = _clean_int(res_raw.get("window_days"), "research.window_days", 14, minimum=1, maximum=90)

    kobo_enabled = bool(kobo.get("enabled", False))
    kobo_state_dir = str(kobo.get("state_dir") or "var/kobo").strip()
    kobo_keep_latest = _clean_int(kobo.get("keep_latest"), "kobo.keep_latest", 14, minimum=1, maximum=365)

    lines: list[str] = [
        "# agu configuration — created with agu setup.",
        "# Build an edition:   agu build --config agu.toml",
        "# Check offline:      agu doctor --config agu.toml",
        "# Replay offline:     agu replay output/<date>/snapshot --config agu.toml",
        "",
        "[edition]",
        f"title = {_toml_str(title)}",
        f"timezone = {_toml_str(timezone)}",
        f"language = {_toml_str(primary_lang)}",
        f"languages = {_toml_str_list(languages)}",
        f"minimum_minutes = {min_min}",
        f"target_minutes = {target_min}",
        f"maximum_minutes = {max_min}",
        f"lookback_hours = {lookback}",
        f"output_dir = {_toml_str(output_dir)}",
        f"state_db = {_toml_str(state_db)}",
        f"fetch_images = {'true' if fetch_images else 'false'}",
    ]
    if grayscale_images:
        lines.append("grayscale_images = true")
    lines.extend([
        f"strict_licensed_text = {'true' if strict_licensed else 'false'}",
        f"max_per_feed = {max_per_feed}",
        f"max_per_section = {max_per_section}",
    ])
    if abs(font_scale - 1.0) > 1e-6:
        lines.append(f"font_scale = {font_scale:.2f}")
    lines.append(f"cover_style = {_toml_str(cover_style)}")

    lines.extend(["", "[profile]"])
    if city:
        lines.append(f"city = {_toml_str(city)}")
    lines.append(f"country_region = {_toml_str(country_region)}")
    if nearby_regions:
        lines.append(f"nearby_regions = {_toml_str_list(nearby_regions)}")
    if exclusions:
        lines.append(f"exclusions = {_toml_str_list(exclusions)}")
    if preferred_sources:
        lines.append(f"preferred_sources = {_toml_str_list(preferred_sources)}")
    if tools:
        lines.append(f"tools = {_toml_str_list(tools)}")
    lines.append(f"world_news_appetite = {world_appetite}")

    if broad:
        lines.extend(["", "[profile.broad_interests]"])
        for key, weight in broad.items():
            lines.append(f"{_toml_key(key)} = {weight}")

    if specific:
        lines.extend(["", "[profile.specific_interests]"])
        for key, weight in specific.items():
            lines.append(f"{_toml_key(key)} = {weight}")

    if contextual:
        lines.extend(["", "[profile.contextual_interests]"])
        for key, terms in contextual.items():
            lines.append(f"{_toml_key(key)} = {_toml_str_list(terms)}")

    lines.extend([
        "",
        "[profile.local_information]",
        f"appetite = {local_appetite}",
        f"policy = {_toml_str(local_policy)}",
    ])
    if local_categories:
        lines.append(f"useful_categories = {_toml_str_list(local_categories)}")

    lines.extend([
        "",
        "[providers.kagi]",
        f"enabled = {'true' if kagi_enabled else 'false'}",
        f"categories = {_toml_str_list(kagi_categories)}",
        f"language = {_toml_str(kagi_lang)}",
        "",
        "[providers.research]",
        f"enabled = {'true' if res_enabled else 'false'}",
        f"sources = {_toml_str_list(res_sources)}",
        f"window_days = {res_window}",
        "",
        "[kobo]",
    ])
    if kobo_enabled and kobo_state_dir:
        lines.append(f"state_dir = {_toml_str(kobo_state_dir)}")
        lines.append(f"keep_latest = {kobo_keep_latest}")
    else:
        lines.append("# state_dir = \"var/kobo\"")
        lines.append(f"# keep_latest = {kobo_keep_latest}")

    used_ids: set[str] = set()
    for index, entry in enumerate(raw_feeds, start=1):
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        name = str(entry.get("name") or "").strip()
        if not url and not name:
            continue
        if not url:
            raise ValueError(f"feed #{index} ({name}) is missing a URL")
        validated_url = validate_public_url(url)
        if not name:
            name = urlsplit(validated_url).hostname or validated_url
        feed_id = _unique_feed_id(str(entry.get("id") or ""), name, validated_url, used_ids)
        priority = _clean_int(entry.get("priority"), f"feed {feed_id} priority", 1, minimum=0, maximum=3)
        extract = bool(entry.get("extract_linked_pages", False))
        raw_lang = str(entry.get("language") or "").strip()
        lang = normalize_language_tag(raw_lang) if raw_lang else None
        if raw_lang and lang is None:
            raise ValueError(f"feed {feed_id!r} has invalid language code: {raw_lang!r}")
        section = str(entry.get("section") or "").strip()
        topics = _clean_str_list(entry.get("topics"))
        trusted_hosts = _clean_str_list(entry.get("trusted_image_hosts"))

        lines.extend([
            "",
            "[[feeds]]",
            f"id = {_toml_str(feed_id)}",
            f"name = {_toml_str(name)}",
            f"url = {_toml_str(validated_url)}",
        ])
        if lang:
            lines.append(f"language = {_toml_str(lang)}")
        if section:
            lines.append(f"section = {_toml_str(section)}")
        if topics:
            lines.append(f"topics = {_toml_str_list(topics)}")
        lines.append(f"priority = {priority}")
        lines.append(f"extract_linked_pages = {'true' if extract else 'false'}")
        if trusted_hosts:
            lines.append(f"trusted_image_hosts = {_toml_str_list(trusted_hosts)}")

    return "\n".join(lines) + "\n"


def validate_form_state(payload: dict[str, Any], *, base_dir: Path | None = None) -> tuple[str, AguConfig]:
    """Render TOML and prove it passes ``load_agu_config`` cleanly."""
    toml_text = render_agu_toml(payload)
    check_dir = base_dir if (base_dir is not None and base_dir.is_dir()) else None
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=check_dir,
            prefix=".agu-setup-check-",
            suffix=".toml",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(toml_text.encode("utf-8"))
            handle.flush()
        cfg = load_agu_config(tmp_path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return toml_text, cfg


def save_agu_toml(target: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and atomically write agu.toml, saving a .bak backup if overwriting."""
    resolved = Path(target).resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    toml_text = render_agu_toml(payload)

    tmp_path: Path | None = None
    backup_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=resolved.parent,
            prefix=f".{resolved.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(toml_text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        cfg = load_agu_config(tmp_path)
        if resolved.exists():
            backup_path = resolved.with_suffix(resolved.suffix + ".bak")
            shutil.copy2(resolved, backup_path)
        tmp_path.replace(resolved)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)

    return {
        "ok": True,
        "path": str(resolved),
        "backup": str(backup_path) if backup_path else None,
        "toml": toml_text,
        "summary": {
            "title": cfg.edition.title,
            "languages": list(cfg.edition.languages),
            "feed_count": len(cfg.feeds),
            "kagi_enabled": cfg.kagi.enabled,
            "research_enabled": cfg.research.enabled,
            "kobo_enabled": cfg.kobo_state_dir is not None,
        },
    }


def _schema_payload() -> dict[str, Any]:
    return {
        "broad_keys": sorted(BROAD_INTEREST_KEYS),
        "topics": [{"key": k, "label": label} for k, label in TOPIC_SUGGESTIONS],
        "languages": [{"code": code, "label": label} for code, label in LANGUAGE_CHOICES],
        "local_categories": [
            {"key": key, "label": LOCAL_CATEGORY_LABELS.get(key, key.replace("_", " ").title())}
            for key in LOCAL_USEFUL_CATEGORIES
        ],
        "research_sources": [{"id": code, "label": label} for code, label in RESEARCH_SOURCES],
        "kagi_categories": [{"id": code, "label": label} for code, label in KAGI_CATEGORIES],
        "starter_feeds": [dict(f) for f in STARTER_FEEDS],
    }


def _safe_json_for_script(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def _render_setup_html(bootstrap: dict[str, Any], *, inline_assets: bool = False) -> bytes:
    template = _read_asset_text("index.html")
    if inline_assets:
        css_text = _read_asset_text("setup.css")
        for font_name in _FONT_ASSETS:
            font_b64 = base64.b64encode(_read_asset_bytes(font_name)).decode("ascii")
            css_text = css_text.replace(f"/assets/{font_name}", f"data:font/woff2;base64,{font_b64}")
        css_block = "<style>\n" + css_text + "\n</style>"
        js_block = "<script>\n" + _read_asset_text("setup.js") + "\n</script>"
    else:
        css_block = '<link rel="stylesheet" href="/assets/setup.css"/>'
        js_block = '<script src="/assets/setup.js" defer></script>'
    rendered = (
        template
        .replace("<!--AGU_CSS-->", css_block)
        .replace("<!--AGU_BOOTSTRAP-->", _safe_json_for_script(bootstrap))
        .replace("<!--AGU_JS-->", js_block)
    )
    return rendered.encode("utf-8")


def _validate_loopback(host: str) -> None:
    if host not in _LOOPBACK_HOSTS:
        raise ValueError("agu setup only binds to loopback (127.0.0.1 / localhost / ::1)")


def make_setup_server(
    config_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    fresh: bool = False,
) -> tuple[ThreadingHTTPServer, str, str]:
    """Create a loopback-only HTTP server for creating or editing agu.toml."""
    _validate_loopback(host)
    target = Path(config_path).resolve()
    csrf_token = secrets.token_hex(16)
    css_bytes = _read_asset_bytes("setup.css")
    js_bytes = _read_asset_bytes("setup.js")
    font_bytes = {f"/assets/{name}": _read_asset_bytes(name) for name in _FONT_ASSETS}

    class SetupServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, format: str, *args: object) -> None:
            pass

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'; frame-ancestors 'none'",
            )
            self.end_headers()
            if body:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send(status, raw, "application/json; charset=utf-8")

        def _read_json(self) -> dict[str, Any] | None:
            raw_len = self.headers.get("Content-Length", "0")
            if not raw_len.isdigit():
                self._send_json(400, {"ok": False, "error": "invalid Content-Length"})
                return None
            length = int(raw_len)
            if length > _MAX_BODY_BYTES:
                self._send_json(413, {"ok": False, "error": "request body too large"})
                return None
            raw = self.rfile.read(length) if length else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeError):
                self._send_json(400, {"ok": False, "error": "invalid JSON payload"})
                return None
            if not isinstance(parsed, dict):
                self._send_json(400, {"ok": False, "error": "JSON body must be an object"})
                return None
            return parsed

        def _check_post_security(self) -> bool:
            provided = (self.headers.get("X-Agu-Csrf") or "").strip()
            if not hmac.compare_digest(provided.encode("utf-8"), csrf_token.encode("ascii")):
                self._send_json(403, {"ok": False, "error": "missing or invalid CSRF token"})
                return False
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                allowed = {
                    f"http://127.0.0.1:{self.server.server_port}",
                    f"http://localhost:{self.server.server_port}",
                    f"http://[::1]:{self.server.server_port}",
                }
                if origin not in allowed:
                    self._send_json(403, {"ok": False, "error": "cross-origin POST denied"})
                    return False
            return True

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path in {"/", "/index.html"}:
                state, exists = load_form_state(target, fresh=fresh)
                bootstrap = {
                    "csrf": csrf_token,
                    "target_path": str(target),
                    "target_name": target.name,
                    "exists": exists,
                    "fresh": fresh,
                    "state": state,
                    "schema": _schema_payload(),
                }
                self._send(200, _render_setup_html(bootstrap), "text/html; charset=utf-8")
                return
            if path == "/assets/setup.css":
                self._send(200, css_bytes, "text/css; charset=utf-8")
                return
            if path == "/assets/setup.js":
                self._send(200, js_bytes, "application/javascript; charset=utf-8")
                return
            if path in font_bytes:
                self._send(200, font_bytes[path], "font/woff2")
                return
            if path == "/api/state":
                state, exists = load_form_state(target, fresh=fresh)
                self._send_json(200, {
                    "ok": True,
                    "target_path": str(target),
                    "target_name": target.name,
                    "exists": exists,
                    "fresh": fresh,
                    "state": state,
                    "schema": _schema_payload(),
                })
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            if not self._check_post_security():
                return
            path = urlsplit(self.path).path
            payload = self._read_json()
            if payload is None:
                return

            if path == "/api/validate":
                rendered_toml = ""
                try:
                    rendered_toml = render_agu_toml(payload)
                    toml_text, cfg = validate_form_state(payload, base_dir=target.parent)
                except ValueError as error:
                    self._send_json(200, {"ok": False, "error": str(error), "toml": rendered_toml})
                    return
                self._send_json(200, {
                    "ok": True,
                    "toml": toml_text,
                    "summary": {
                        "title": cfg.edition.title,
                        "languages": list(cfg.edition.languages),
                        "feed_count": len(cfg.feeds),
                        "kagi_enabled": cfg.kagi.enabled,
                        "research_enabled": cfg.research.enabled,
                        "kobo_enabled": cfg.kobo_state_dir is not None,
                    },
                })
                return

            if path == "/api/save":
                try:
                    result = save_agu_toml(target, payload)
                except (OSError, ValueError) as error:
                    self._send_json(400, {"ok": False, "error": str(error)})
                    return
                self._send_json(200, result)
                return

            if path == "/api/parse-opml":
                raw_opml = payload.get("opml")
                if not isinstance(raw_opml, str) or not raw_opml.strip():
                    self._send_json(400, {"ok": False, "error": "OPML content is empty"})
                    return
                default_lang = str(payload.get("default_language") or "").strip() or None
                try:
                    feeds = parse_opml_bytes(raw_opml.encode("utf-8"), default_language=default_lang)
                except ValueError as error:
                    self._send_json(400, {"ok": False, "error": str(error)})
                    return
                self._send_json(200, {
                    "ok": True,
                    "feeds": [
                        {
                            "id": f.id,
                            "name": f.name,
                            "url": f.url,
                            "language": f.language or "",
                            "section": f.section or "",
                            "topics": list(f.topics),
                            "priority": f.priority,
                            "extract_linked_pages": f.extract_linked_pages,
                            "trusted_image_hosts": list(f.trusted_image_hosts),
                        }
                        for f in feeds
                    ],
                })
                return

            if path == "/api/shutdown":
                self._send_json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return

            self._send_json(404, {"ok": False, "error": "not found"})

    server = SetupServer((host, port), Handler)
    display_host = f"[{host}]" if ":" in host else host
    url = f"http://{display_host}:{server.server_port}/"
    return server, url, csrf_token


def run_setup_wizard(
    config_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    open_browser: bool = True,
    fresh: bool = False,
) -> int:
    """Launch the localhost settings app, open browser, and serve until stopped."""
    server, url, _ = make_setup_server(config_path, host=host, port=port, fresh=fresh)
    mode = "fresh" if fresh else "settings"
    print(f"agu setup ({mode}) listening at {url} (loopback only; Ctrl-C or Stop server to exit)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
