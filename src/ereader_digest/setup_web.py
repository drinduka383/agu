"""Local-only settings studio (`agu setup` / `agu init --web`) for agu.toml.

Binds strictly to loopback (127.0.0.1 / localhost), requires a per-session CSRF token
and same-origin header on every POST, validates every rendered configuration through
``load_agu_config`` before saving, and performs atomic file replacement with backup.
Zero cloud services, zero external assets, zero hardcoded personal profiles.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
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


def _render_setup_html(bootstrap: dict[str, Any]) -> bytes:
    bootstrap_json = _safe_json_for_script(bootstrap)
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>agu — Settings</title>
<style>
:root {{
  --bg: #ffffff;
  --surface: #f6f6f6;
  --surface-2: #ededed;
  --ink: #0a0a0a;
  --muted: #666666;
  --subtle: #8f8f8f;
  --line: #e8e8e8;
  --line-strong: #d0d0d0;
  --ok: #15803d;
  --err: #b91c1c;
  --font: "Inter", "Helvetica Neue", Helvetica, Arial, system-ui, sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font);
  font-size: 14px;
  line-height: 1.45;
  -webkit-font-smoothing: antialiased;
}}
.page {{
  max-width: 680px;
  margin: 0 auto;
  padding: 40px 24px 32px;
}}
header.head {{
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 18px;
  border-bottom: 1px solid var(--ink);
  margin-bottom: 32px;
}}
.head-left {{
  display: flex;
  align-items: baseline;
  gap: 12px;
}}
.brand {{
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.04em;
  margin: 0;
}}
.file-label {{
  font-size: 12px;
  color: var(--muted);
  font-family: var(--mono);
}}

section.group {{
  margin-bottom: 34px;
}}
h2.group-title {{
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--subtle);
  margin: 0 0 6px;
}}
.rows {{
  border-top: 1px solid var(--line);
}}
.row {{
  padding: 15px 0;
  border-bottom: 1px solid var(--line);
}}
.row-main {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
}}
.row-copy {{
  min-width: 0;
  flex: 1;
}}
.row-label {{
  font-size: 14px;
  font-weight: 500;
  color: var(--ink);
  margin: 0;
}}
.row-desc {{
  font-size: 13px;
  color: var(--muted);
  margin: 2px 0 0;
  line-height: 1.4;
}}
.row-ctrl {{
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}}
.row-sub {{
  margin-top: 12px;
}}
.row-indent {{
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 12px;
}}
@media (max-width: 580px) {{
  .page {{ padding: 24px 16px 120px; }}
  .row-main {{ flex-direction: column; align-items: stretch; gap: 10px; }}
  .row-ctrl {{ justify-content: flex-start; }}
}}

/* Sleek segmented control */
.seg {{
  display: inline-flex;
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: 4px;
  padding: 2px;
  gap: 2px;
}}
.seg button {{
  border: none;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  padding: 5px 10px;
  border-radius: 3px;
  cursor: pointer;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}}
.seg button:hover {{ color: var(--ink); }}
.seg button.active {{
  background: var(--ink);
  color: var(--bg);
}}

/* Sleek monochrome switch */
.switch {{
  position: relative;
  display: inline-block;
  width: 36px;
  height: 20px;
  cursor: pointer;
  flex-shrink: 0;
}}
.switch input {{ opacity: 0; width: 0; height: 0; position: absolute; }}
.switch .track {{
  position: absolute;
  inset: 0;
  border-radius: 999px;
  background: #d4d4d4;
  transition: background 0.14s;
}}
.switch .track::after {{
  content: "";
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  transition: transform 0.14s;
}}
.switch input:checked + .track {{ background: var(--ink); }}
.switch input:checked + .track::after {{ transform: translateX(16px); }}

/* Inputs & selects */
input[type="text"], input[type="number"], input[type="url"], select {{
  font: inherit;
  font-size: 13px;
  color: var(--ink);
  background: var(--bg);
  border: 1px solid var(--line-strong);
  border-radius: 4px;
  padding: 6px 10px;
  min-width: 0;
}}
input:focus, select:focus {{
  outline: 1.5px solid var(--ink);
  outline-offset: -1px;
  border-color: var(--ink);
}}
.input-sm {{ width: 190px; }}
.input-num {{ width: 78px; font-variant-numeric: tabular-nums; }}

/* Selected tags — only what the user chose */
.tags {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}}
.tag {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--line-strong);
  border-radius: 4px;
  background: var(--surface);
  color: var(--ink);
  font-size: 12px;
  font-weight: 500;
  padding: 4px 8px;
}}
.tag.core {{
  background: var(--ink);
  border-color: var(--ink);
  color: var(--bg);
}}
.tag button {{
  border: none;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 12px;
  padding: 0;
  cursor: pointer;
  opacity: 0.7;
  line-height: 1;
}}
.tag button:hover {{ opacity: 1; }}
.tag .tag-label {{
  cursor: pointer;
}}

/* Quiet buttons & links */
.btn {{
  border: 1px solid var(--line-strong);
  border-radius: 4px;
  background: var(--bg);
  color: var(--ink);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  padding: 6px 11px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}}
.btn:hover:not(:disabled) {{ background: var(--surface); border-color: var(--ink); }}
.btn.primary {{
  background: var(--ink);
  border-color: var(--ink);
  color: var(--bg);
  font-weight: 600;
  padding: 7px 14px;
}}
.btn.primary:hover:not(:disabled) {{ background: #262626; }}
.btn.text {{
  border: none;
  background: transparent;
  color: var(--muted);
  padding: 4px 6px;
}}
.btn.text:hover:not(:disabled) {{ color: var(--ink); background: var(--surface); }}
.btn:disabled {{ opacity: 0.35; cursor: not-allowed; }}

.inline-add {{
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}}
.inline-add input[type="text"],
.inline-add input[type="url"] {{
  flex: 1;
  min-width: 180px;
}}

/* Disclosure picker (hidden until user asks) */
.picker-box {{
  margin-top: 10px;
  padding: 10px;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 4px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}}
.pick-btn {{
  border: 1px solid var(--line-strong);
  border-radius: 4px;
  background: var(--bg);
  color: var(--ink);
  font: inherit;
  font-size: 12px;
  padding: 4px 9px;
  cursor: pointer;
}}
.pick-btn:hover {{ border-color: var(--ink); }}

/* Compact feed list */
.feed-list {{
  margin-bottom: 10px;
  border-top: 1px solid var(--line);
}}
.feed-row {{
  padding: 9px 0;
  border-bottom: 1px solid var(--line);
}}
.feed-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}}
.feed-meta {{
  min-width: 0;
}}
.feed-meta strong {{
  font-size: 13px;
  font-weight: 500;
  display: block;
}}
.feed-meta span {{
  font-size: 12px;
  color: var(--muted);
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.feed-edit {{
  margin-top: 10px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}}
.mini-field {{
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 11px;
  font-weight: 500;
  color: var(--muted);
}}
.grid-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}}
.grid-3 {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}}
@media (max-width: 560px) {{
  .grid-2, .grid-3, .feed-edit {{ grid-template-columns: 1fr; }}
  .input-sm {{ width: 100%; }}
}}

.saved-box {{
  margin-top: 16px;
  padding: 14px;
  border: 1px solid var(--line-strong);
  border-radius: 4px;
  background: var(--surface);
  font-size: 13px;
}}
.cmd-row {{
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}}
.cmd-row code {{
  flex: 1;
  font-family: var(--mono);
  font-size: 12px;
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 4px;
  padding: 6px 8px;
  overflow-x: auto;
}}
.toml-box {{
  margin-top: 16px;
  background: #0a0a0a;
  color: #f4f4f4;
  font-family: var(--mono);
  font-size: 11px;
  line-height: 1.45;
  padding: 12px;
  border-radius: 4px;
  max-height: 300px;
  overflow: auto;
  white-space: pre;
}}

/* Sticky bottom bar */
footer.bar {{
  position: sticky;
  bottom: 0;
  background: rgba(255, 255, 255, 0.96);
  backdrop-filter: blur(8px);
  border-top: 1px solid var(--line);
  z-index: 20;
}}
.bar-inner {{
  max-width: 680px;
  margin: 0 auto;
  padding: 12px 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}}
.bar-status {{
  font-size: 12px;
  color: var(--muted);
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.bar-status.ok {{ color: var(--ok); }}
.bar-status.err {{ color: var(--err); }}
.bar-actions {{
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}}
input[type="checkbox"] {{ accent-color: var(--ink); }}
</style>
</head>
<body>
<div class="page">
  <header class="head">
    <div class="head-left">
      <h1 class="brand">agu</h1>
      <span class="file-label" id="file-label"></span>
    </div>
    <button type="button" class="btn text" id="stop-btn">Stop server</button>
  </header>

  <div id="settings-root"></div>
  <div id="saved-slot"></div>
  <pre class="toml-box" id="toml-box" style="display:none;"></pre>
</div>

<footer class="bar">
  <div class="bar-inner">
    <span class="bar-status" id="bar-status">Checking...</span>
    <div class="bar-actions">
      <button type="button" class="btn text" id="toml-toggle">View TOML</button>
      <button type="button" class="btn" id="download-btn" disabled>Download</button>
      <button type="button" class="btn primary" id="save-btn" disabled>Save</button>
    </div>
  </div>
</footer>

<script type="application/json" id="agu-bootstrap">{bootstrap_json}</script>
<script>
(() => {{
  const boot = JSON.parse(document.getElementById("agu-bootstrap").textContent);
  const csrf = boot.csrf;
  const schema = boot.schema;
  const state = boot.state;

  const broadKeySet = new Set(schema.broad_keys || []);
  const topicLabels = new Map(schema.topics.map((t) => [t.key, t.label]));
  const langLabels = new Map(schema.languages.map((l) => [l.code, l.label]));
  const localCatLabels = new Map(schema.local_categories.map((c) => [c.key, c.label]));
  const resLabels = new Map(schema.research_sources.map((s) => [s.id, s.label]));
  const kagiLabels = new Map(schema.kagi_categories.map((c) => [c.id, c.label]));

  let isValid = false;
  let lastError = "";
  let lastToml = "";
  let savedResult = null;
  let validateTimer = null;

  // UI disclosure states (everything collapsed by default so screen stays clean)
  let showCustomPace = false;
  let showTopicSuggestions = false;
  let showStarterFeeds = false;
  let showToml = false;
  const editingFeeds = new Set();

  if (!boot.exists && state.edition.timezone === "UTC") {{
    try {{
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (tz && tz.includes("/")) state.edition.timezone = tz;
    }} catch (_) {{}}
  }}

  const $ = (id) => document.getElementById(id);
  $("file-label").textContent = (boot.fresh ? "fresh · " : "") + boot.target_name;

  function el(tag, attrs, ...children) {{
    const node = document.createElement(tag);
    if (attrs) {{
      for (const [k, v] of Object.entries(attrs)) {{
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
        else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v === true ? "" : String(v));
      }}
    }}
    for (const c of children) {{
      if (c === null || c === undefined || c === false) continue;
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }}
    return node;
  }}

  function prettyTopic(key) {{
    return topicLabels.get(key) || key.replace(/_/g, " ").replace(/\\b\\w/g, (c) => c.toUpperCase());
  }}

  function allTopics() {{
    const out = [];
    for (const [k, w] of Object.entries(state.profile.broad_interests || {{}})) out.push({{ key: k, weight: Number(w), bucket: "broad" }});
    for (const [k, w] of Object.entries(state.profile.specific_interests || {{}})) out.push({{ key: k, weight: Number(w), bucket: "specific" }});
    return out;
  }}

  function addTopic(raw) {{
    const key = raw.trim().toLowerCase().replace(/\\s+/g, "_");
    if (!key || key === "world") return;
    if (broadKeySet.has(key)) {{
      delete state.profile.specific_interests[key];
      state.profile.broad_interests[key] = state.profile.broad_interests[key] || 2;
    }} else {{
      delete state.profile.broad_interests[key];
      state.profile.specific_interests[key] = state.profile.specific_interests[key] || 2;
    }}
    render();
    scheduleValidate();
  }}

  function toggleTopicCore(item) {{
    const map = item.bucket === "broad" ? state.profile.broad_interests : state.profile.specific_interests;
    map[item.key] = item.weight === 3 ? 2 : 3;
    render();
    scheduleValidate();
  }}

  function removeTopic(item) {{
    const map = item.bucket === "broad" ? state.profile.broad_interests : state.profile.specific_interests;
    delete map[item.key];
    render();
    scheduleValidate();
  }}

  function makeSwitch(checked, onChange) {{
    const inp = el("input", {{ type: "checkbox", checked }});
    inp.addEventListener("change", () => {{ onChange(inp.checked); render(); scheduleValidate(); }});
    return el("label", {{ class: "switch" }}, inp, el("span", {{ class: "track" }}));
  }}

  function makeRow(label, desc, ctrl, sub) {{
    return el("div", {{ class: "row" }},
      el("div", {{ class: "row-main" }},
        el("div", {{ class: "row-copy" }},
          el("p", {{ class: "row-label", text: label }}),
          desc ? el("p", {{ class: "row-desc", text: desc }}) : null
        ),
        ctrl ? el("div", {{ class: "row-ctrl" }}, ctrl) : null
      ),
      sub ? el("div", {{ class: "row-sub" }}, sub) : null
    );
  }}

  function makeSeg(options, current, onPick) {{
    const wrap = el("div", {{ class: "seg" }});
    for (const opt of options) {{
      wrap.appendChild(el("button", {{
        type: "button",
        class: opt.value === current ? "active" : "",
        text: opt.label,
        onclick: () => {{ onPick(opt.value); render(); scheduleValidate(); }},
      }}));
    }}
    return wrap;
  }}

  function renderReading() {{
    const presets = [
      {{ value: "brief", label: "Brief 7m", min: 6, target: 7, max: 9 }},
      {{ value: "classic", label: "Classic 11m", min: 8, target: 11, max: 14 }},
      {{ value: "long", label: "Long 16m", min: 12, target: 16, max: 20 }},
    ];
    const matched = presets.find((p) =>
      state.edition.minimum_minutes === p.min
      && state.edition.target_minutes === p.target
      && state.edition.maximum_minutes === p.max
    );
    const paceSeg = makeSeg(presets, matched ? matched.value : "", (val) => {{
      const p = presets.find((x) => x.value === val);
      if (!p) return;
      state.edition.minimum_minutes = p.min;
      state.edition.target_minutes = p.target;
      state.edition.maximum_minutes = p.max;
      showCustomPace = false;
    }});
    const customBtn = el("button", {{
      type: "button",
      class: "btn text",
      text: showCustomPace ? "Hide" : "Custom",
      onclick: () => {{ showCustomPace = !showCustomPace; render(); }},
    }});
    const customSub = showCustomPace ? el("div", {{ class: "grid-3" }},
      miniNum("Min (minutes)", state.edition.minimum_minutes, 1, 120, (v) => {{ state.edition.minimum_minutes = v; }}),
      miniNum("Target (minutes)", state.edition.target_minutes, 1, 120, (v) => {{ state.edition.target_minutes = v; }}),
      miniNum("Max (minutes)", state.edition.maximum_minutes, 1, 120, (v) => {{ state.edition.maximum_minutes = v; }})
    ) : null;

    // Languages: show only selected + clean Add dropdown
    const langs = state.edition.languages || ["en"];
    const langTags = el("div", {{ class: "tags" }});
    langs.forEach((code, idx) => {{
      langTags.appendChild(el("span", {{ class: "tag" }},
        langLabels.get(code) || code,
        langs.length > 1 ? el("button", {{
          type: "button",
          text: "×",
          title: "Remove",
          onclick: () => {{
            state.edition.languages.splice(idx, 1);
            state.edition.language = state.edition.languages[0];
            render();
            scheduleValidate();
          }},
        }}) : null
      ));
    }});
    const langSelect = el("select", {{
      onchange: (e) => {{
        const code = e.target.value;
        if (code && !state.edition.languages.includes(code)) {{
          state.edition.languages.push(code);
          render();
          scheduleValidate();
        }}
        e.target.value = "";
      }},
    }}, el("option", {{ value: "", text: "+ Add language" }}));
    for (const l of schema.languages) {{
      if (!langs.includes(l.code)) langSelect.appendChild(el("option", {{ value: l.code, text: l.label }}));
    }}
    const customLangIn = el("input", {{ type: "text", placeholder: "Or type code (sv, pl, ar)...", style: "max-width:190px;" }});
    customLangIn.addEventListener("keydown", (e) => {{
      if (e.key === "Enter") {{
        e.preventDefault();
        const c = customLangIn.value.trim();
        if (c && !state.edition.languages.includes(c)) {{
          state.edition.languages.push(c);
          customLangIn.value = "";
          render();
          scheduleValidate();
        }}
      }}
    }});

    const titleIn = el("input", {{
      type: "text",
      class: "input-sm",
      value: state.edition.title || "agu",
      placeholder: "agu",
      oninput: (e) => {{ state.edition.title = e.target.value; scheduleValidate(); }},
    }});
    const tzIn = el("input", {{
      type: "text",
      class: "input-sm",
      value: state.edition.timezone || "UTC",
      placeholder: "Europe/Berlin",
      oninput: (e) => {{ state.edition.timezone = e.target.value; scheduleValidate(); }},
    }});

    return el("section", {{ class: "group" }},
      el("h2", {{ class: "group-title", text: "Reading" }}),
      el("div", {{ class: "rows" }},
        makeRow(
          "Reading length",
          "Target time for each morning edition. No filler is ever added to reach it.",
          el("div", {{ class: "row-ctrl" }}, paceSeg, customBtn),
          customSub
        ),
        makeRow(
          "Languages",
          "Articles remain in their original language with matching e-reader hyphenation.",
          null,
          el("div", null, langTags, el("div", {{ class: "inline-add" }}, langSelect, customLangIn))
        ),
        makeRow("Edition title", "Shown on your cover and title page.", titleIn),
        makeRow("Timezone", "Sets your daily issue date and freshness window.", tzIn)
      )
    );
  }}

  function renderInterests() {{
    const chosen = allTopics();
    const tagsEl = chosen.length ? el("div", {{ class: "tags" }}) : null;
    if (tagsEl) {{
      for (const item of chosen) {{
        tagsEl.appendChild(el("span", {{ class: "tag" + (item.weight === 3 ? " core" : "") }},
          el("span", {{
            class: "tag-label",
            text: (item.weight === 3 ? "Core · " : "") + prettyTopic(item.key),
            title: "Click to toggle Core priority",
            onclick: () => toggleTopicCore(item),
          }}),
          el("button", {{ type: "button", text: "×", title: "Remove", onclick: () => removeTopic(item) }})
        ));
      }}
    }}

    const topicIn = el("input", {{ type: "text", placeholder: "Type any topic and press Enter (e.g. architecture, cinema, biology)" }});
    const doAddTopic = () => {{ addTopic(topicIn.value); topicIn.value = ""; }};
    topicIn.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); doAddTopic(); }} }});

    const chosenKeys = new Set(chosen.map((x) => x.key));
    const remaining = schema.topics.filter((t) => !chosenKeys.has(t.key));
    const picker = (showTopicSuggestions && remaining.length) ? el("div", {{ class: "picker-box" }},
      ...remaining.map((t) => el("button", {{
        type: "button",
        class: "pick-btn",
        text: "+ " + t.label,
        onclick: () => addTopic(t.key),
      }}))
    ) : null;

    const worldSeg = makeSeg([
      {{ value: 0, label: "Off" }},
      {{ value: 1, label: "Light" }},
      {{ value: 2, label: "Regular" }},
      {{ value: 3, label: "Core" }},
    ], Number(state.profile.world_news_appetite || 0), (v) => {{ state.profile.world_news_appetite = v; }});

    const exList = state.profile.exclusions || [];
    const exTags = exList.length ? el("div", {{ class: "tags" }},
      ...exList.map((term, idx) => el("span", {{ class: "tag" }},
        term,
        el("button", {{
          type: "button",
          text: "×",
          onclick: () => {{ state.profile.exclusions.splice(idx, 1); render(); scheduleValidate(); }},
        }})
      ))
    ) : null;
    const exIn = el("input", {{ type: "text", placeholder: "Add a word or phrase to block and press Enter" }});
    const doAddEx = () => {{
      const v = exIn.value.trim();
      if (!v) return;
      if (!state.profile.exclusions.includes(v)) state.profile.exclusions.push(v);
      exIn.value = "";
      render();
      scheduleValidate();
    }};
    exIn.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); doAddEx(); }} }});

    return el("section", {{ class: "group" }},
      el("h2", {{ class: "group-title", text: "Interests" }}),
      el("div", {{ class: "rows" }},
        makeRow(
          "Topics",
          "Add subjects you care about. Click any added tag to mark it as Core priority.",
          null,
          el("div", null,
            tagsEl,
            el("div", {{ class: "inline-add" }},
              topicIn,
              el("button", {{ type: "button", class: "btn", text: "Add", onclick: doAddTopic }}),
              el("button", {{
                type: "button",
                class: "btn text",
                text: showTopicSuggestions ? "Hide suggestions" : "Suggestions",
                onclick: () => {{ showTopicSuggestions = !showTopicSuggestions; render(); }},
              }})
            ),
            picker
          )
        ),
        makeRow("World news", "Include major international developments alongside your topics.", worldSeg),
        makeRow(
          "Exclusions",
          "Never include stories matching these words or phrases.",
          null,
          el("div", null, exTags, el("div", {{ class: "inline-add" }}, exIn, el("button", {{ type: "button", class: "btn", text: "Block", onclick: doAddEx }})))
        )
      )
    );
  }}

  function renderLocal() {{
    const policy = state.profile.local_information.policy || "none";
    const policySelect = el("select", {{
      onchange: (e) => {{
        const p = e.target.value;
        state.profile.local_information.policy = p;
        state.profile.local_information.appetite = p === "none" ? 0 : (p === "ordinary" ? 3 : (p === "utility_only" ? 2 : 1));
        render();
        scheduleValidate();
      }},
    }},
      el("option", {{ value: "none", text: "Off", selected: policy === "none" }}),
      el("option", {{ value: "utility_only", text: "Practical & civic", selected: policy === "utility_only" }}),
      el("option", {{ value: "ordinary", text: "Full local news", selected: policy === "ordinary" }}),
      el("option", {{ value: "exception_only", text: "Major stories only", selected: policy === "exception_only" }})
    );

    const rows = [
      makeRow("Local news", "Include civic updates or everyday reporting from where you live.", policySelect),
    ];

    if (policy !== "none") {{
      const cityIn = el("input", {{
        type: "text",
        placeholder: "City (e.g. Lisbon)",
        value: state.profile.city || "",
        oninput: (e) => {{ state.profile.city = e.target.value; scheduleValidate(); }},
      }});
      const countryIn = el("input", {{
        type: "text",
        placeholder: "Country or region",
        value: state.profile.country_region === "World" ? "" : state.profile.country_region,
        oninput: (e) => {{ state.profile.country_region = e.target.value.trim() || "World"; scheduleValidate(); }},
      }});
      const nearbyIn = el("input", {{
        type: "text",
        class: "input-sm",
        placeholder: "e.g. Iberia, Balkans",
        value: (state.profile.nearby_regions || []).join(", "),
        oninput: (e) => {{
          state.profile.nearby_regions = e.target.value.split(",").map((s) => s.trim()).filter(Boolean);
          scheduleValidate();
        }},
      }});

      const selectedCats = state.profile.local_information.useful_categories || [];
      const catTags = selectedCats.length ? el("div", {{ class: "tags" }},
        ...selectedCats.map((k, idx) => el("span", {{ class: "tag" }},
          localCatLabels.get(k) || k,
          el("button", {{
            type: "button",
            text: "×",
            onclick: () => {{ state.profile.local_information.useful_categories.splice(idx, 1); render(); scheduleValidate(); }},
          }})
        ))
      ) : null;
      const catSelect = el("select", {{
        onchange: (e) => {{
          const k = e.target.value;
          if (k && !state.profile.local_information.useful_categories.includes(k)) {{
            state.profile.local_information.useful_categories.push(k);
            render();
            scheduleValidate();
          }}
          e.target.value = "";
        }},
      }}, el("option", {{ value: "", text: "+ Add local category" }}));
      for (const c of schema.local_categories) {{
        if (!selectedCats.includes(c.key)) catSelect.appendChild(el("option", {{ value: c.key, text: c.label }}));
      }}

      rows.push(
        makeRow("Location", "City and country used to recognize local stories.", null, el("div", {{ class: "grid-2" }}, cityIn, countryIn)),
        makeRow("Nearby regions", "Optional surrounding region, comma-separated.", nearbyIn),
        makeRow("Useful local categories", "Civic topics to prioritize when local news is active.", null, el("div", null, catTags, catSelect))
      );
    }}

    return el("section", {{ class: "group" }},
      el("h2", {{ class: "group-title", text: "Local" }}),
      el("div", {{ class: "rows" }}, ...rows)
    );
  }}

  function renderSources() {{
    const feedList = state.feeds.length ? el("div", {{ class: "feed-list" }}) : null;
    if (feedList) {{
      state.feeds.forEach((feed, idx) => {{
        const editKey = idx + ":" + (feed.url || "");
        const open = editingFeeds.has(editKey);
        const row = el("div", {{ class: "feed-row" }},
          el("div", {{ class: "feed-head" }},
            el("div", {{ class: "feed-meta" }},
              el("strong", {{ text: feed.name || "Untitled feed" }}),
              el("span", {{ text: (feed.section ? feed.section + " · " : "") + (feed.url || "") }})
            ),
            el("div", {{ class: "row-ctrl" }},
              el("button", {{
                type: "button",
                class: "btn text",
                text: open ? "Done" : "Edit",
                onclick: () => {{
                  if (open) editingFeeds.delete(editKey);
                  else editingFeeds.add(editKey);
                  render();
                }},
              }}),
              el("button", {{
                type: "button",
                class: "btn text",
                text: "Remove",
                onclick: () => {{ state.feeds.splice(idx, 1); render(); scheduleValidate(); }},
              }})
            )
          )
        );
        if (open) {{
          const extBox = el("input", {{ type: "checkbox", checked: Boolean(feed.extract_linked_pages) }});
          extBox.addEventListener("change", () => {{ feed.extract_linked_pages = extBox.checked; scheduleValidate(); }});
          row.appendChild(el("div", {{ class: "feed-edit" }},
            miniText("Name", feed.name || "", (v) => {{ feed.name = v; }}),
            miniText("Section", feed.section || "", (v) => {{ feed.section = v; }}),
            miniText("Language", feed.language || "", (v) => {{ feed.language = v; }}),
            miniNum("Priority (0–3)", feed.priority ?? 1, 0, 3, (v) => {{ feed.priority = v; }}),
            el("label", {{ style: "grid-column:1 / -1;display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted);" }},
              extBox, "Fetch full linked article page (for teaser-only feeds)"
            )
          ));
        }}
        feedList.appendChild(row);
      }});
    }}

    const urlIn = el("input", {{ type: "url", placeholder: "Paste an RSS or Atom feed URL..." }});
    const doAddFeed = () => {{
      const u = urlIn.value.trim();
      if (!u) return;
      state.feeds.push({{
        id: "",
        name: u.replace(/^https?:\\/\\//, "").split("/")[0].replace(/^www\\./, ""),
        url: u,
        language: state.edition.language || "en",
        section: "",
        topics: [],
        priority: 1,
        extract_linked_pages: false,
        trusted_image_hosts: [],
      }});
      urlIn.value = "";
      render();
      scheduleValidate();
    }};
    urlIn.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); doAddFeed(); }} }});

    const opmlIn = el("input", {{ type: "file", accept: ".opml,.xml,text/xml,application/xml", style: "display:none;" }});
    opmlIn.addEventListener("change", async (e) => {{
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const text = await file.text();
      e.target.value = "";
      const res = await postJson("/api/parse-opml", {{ opml: text, default_language: state.edition.language || "" }});
      if (!res.ok) {{
        lastError = res.error || "OPML import failed.";
        renderStatus();
        return;
      }}
      const seen = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
      for (const f of res.feeds) {{
        const k = (f.url || "").trim().toLowerCase();
        if (!k || seen.has(k)) continue;
        seen.add(k);
        state.feeds.push(f);
      }}
      render();
      scheduleValidate();
    }});

    const existingUrls = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
    const availStarters = schema.starter_feeds.filter((f) => !existingUrls.has(f.url.toLowerCase()));
    const starterPicker = (showStarterFeeds && availStarters.length) ? el("div", {{ class: "picker-box" }},
      ...availStarters.map((sf) => el("button", {{
        type: "button",
        class: "pick-btn",
        text: "+ " + sf.name,
        onclick: () => {{ state.feeds.push(Object.assign({{}}, sf)); render(); scheduleValidate(); }},
      }}))
    ) : null;

    // Kagi News sub-row (only visible when enabled)
    let kagiSub = null;
    if (state.providers.kagi.enabled) {{
      const cats = state.providers.kagi.categories || [];
      const kTags = el("div", {{ class: "tags" }},
        ...cats.map((c, idx) => el("span", {{ class: "tag" }},
          kagiLabels.get(c) || c,
          cats.length > 1 ? el("button", {{
            type: "button",
            text: "×",
            onclick: () => {{ state.providers.kagi.categories.splice(idx, 1); render(); scheduleValidate(); }},
          }}) : null
        ))
      );
      const kSelect = el("select", {{
        onchange: (e) => {{
          const c = e.target.value;
          if (c && !state.providers.kagi.categories.includes(c)) {{
            state.providers.kagi.categories.push(c);
            render();
            scheduleValidate();
          }}
          e.target.value = "";
        }},
      }}, el("option", {{ value: "", text: "+ Add category" }}));
      for (const c of schema.kagi_categories) {{
        if (!cats.includes(c.id)) kSelect.appendChild(el("option", {{ value: c.id, text: c.label }}));
      }}
      const kCustom = el("input", {{ type: "text", placeholder: "Or custom feed (e.g. kosovo, japan)...", style: "max-width:220px;" }});
      kCustom.addEventListener("keydown", (e) => {{
        if (e.key === "Enter") {{
          e.preventDefault();
          const v = kCustom.value.trim().toLowerCase();
          if (v && !state.providers.kagi.categories.includes(v)) {{
            state.providers.kagi.categories.push(v);
            kCustom.value = "";
            render();
            scheduleValidate();
          }}
        }}
      }});
      kagiSub = el("div", {{ class: "row-indent" }}, kTags, el("div", {{ class: "inline-add" }}, kSelect, kCustom));
    }}

    // Research sub-row (only visible when enabled)
    let resSub = null;
    if (state.providers.research.enabled) {{
      const srcs = state.providers.research.sources || [];
      const rTags = el("div", {{ class: "tags" }},
        ...srcs.map((s, idx) => el("span", {{ class: "tag" }},
          resLabels.get(s) || s,
          srcs.length > 1 ? el("button", {{
            type: "button",
            text: "×",
            onclick: () => {{ state.providers.research.sources.splice(idx, 1); render(); scheduleValidate(); }},
          }}) : null
        ))
      );
      const rSelect = el("select", {{
        onchange: (e) => {{
          const s = e.target.value;
          if (s && !state.providers.research.sources.includes(s)) {{
            state.providers.research.sources.push(s);
            render();
            scheduleValidate();
          }}
          e.target.value = "";
        }},
      }}, el("option", {{ value: "", text: "+ Add archive" }}));
      for (const s of schema.research_sources) {{
        if (!srcs.includes(s.id)) rSelect.appendChild(el("option", {{ value: s.id, text: s.label }}));
      }}
      const winIn = el("input", {{
        type: "number",
        class: "input-num",
        min: "1",
        max: "90",
        value: String(state.providers.research.window_days || 14),
        oninput: (e) => {{ state.providers.research.window_days = Number(e.target.value); scheduleValidate(); }},
      }});
      resSub = el("div", {{ class: "row-indent" }},
        rTags,
        el("div", {{ class: "inline-add" }},
          rSelect,
          el("span", {{ style: "font-size:12px;color:var(--muted);margin-left:auto;", text: "Lookback days" }}),
          winIn
        )
      );
    }}

    return el("section", {{ class: "group" }},
      el("h2", {{ class: "group-title", text: "Sources" }}),
      el("div", {{ class: "rows" }},
        makeRow(
          "Websites & RSS feeds",
          "Direct feeds stay fresh right up to morning build time in their original voice.",
          null,
          el("div", null,
            feedList,
            el("div", {{ class: "inline-add" }},
              urlIn,
              el("button", {{ type: "button", class: "btn", text: "Add", onclick: doAddFeed }}),
              el("label", {{ class: "btn", style: "cursor:pointer;" }}, "Import OPML", opmlIn),
              availStarters.length ? el("button", {{
                type: "button",
                class: "btn text",
                text: showStarterFeeds ? "Hide examples" : "Examples",
                onclick: () => {{ showStarterFeeds = !showStarterFeeds; render(); }},
              }}) : null
            ),
            starterPicker
          )
        ),
        makeRow(
          "Kagi News briefs",
          "Optional curated multi-source daily summaries. Noncommercial.",
          makeSwitch(Boolean(state.providers.kagi.enabled), (on) => {{ state.providers.kagi.enabled = on; }}),
          kagiSub
        ),
        makeRow(
          "Research & publications",
          "Optional academic abstracts and open-source releases matched to your topics.",
          makeSwitch(Boolean(state.providers.research.enabled), (on) => {{ state.providers.research.enabled = on; }}),
          resSub
        )
      )
    );
  }}

  function renderDelivery() {{
    const basicCover = state.edition.cover_style === "none";
    const rows = [
      makeRow(
        "Basic cover",
        'Use a plain centered "agu" title page in Inter instead of the morning poster cover.',
        makeSwitch(basicCover, (on) => {{ state.edition.cover_style = on ? "none" : "aperture"; }})
      ),
      makeRow(
        "Article photos",
        "Embed selected images from stories inside your EPUB.",
        makeSwitch(Boolean(state.edition.fetch_images), (on) => {{ state.edition.fetch_images = on; }})
      ),
    ];

    if (state.edition.fetch_images) {{
      rows.push(makeRow(
        "Grayscale photos",
        "Convert embedded story photos to monochrome for crisp e-ink rendering.",
        makeSwitch(Boolean(state.edition.grayscale_images), (on) => {{ state.edition.grayscale_images = on; }})
      ));
    }}

    let koboSub = null;
    if (state.kobo.enabled) {{
      koboSub = el("div", {{ class: "row-indent grid-2" }},
        miniText("Kobo store folder", state.kobo.state_dir || "var/kobo", (v) => {{ state.kobo.state_dir = v; }}),
        miniNum("Keep latest unpinned issues", state.kobo.keep_latest || 14, 1, 365, (v) => {{ state.kobo.keep_latest = v; }})
      );
    }}
    rows.push(makeRow(
      "Auto-publish to Kobo Sync",
      "Deliver each morning build to your Kobo shelf and prune old unpinned issues. Editions in Kobo Collections stay forever.",
      makeSwitch(Boolean(state.kobo.enabled), (on) => {{ state.kobo.enabled = on; }}),
      koboSub
    ));

    return el("section", {{ class: "group" }},
      el("h2", {{ class: "group-title", text: "Delivery" }}),
      el("div", {{ class: "rows" }}, ...rows)
    );
  }}

  function miniText(label, value, onChange) {{
    const inp = el("input", {{
      type: "text",
      value: value || "",
      oninput: (e) => {{ onChange(e.target.value); scheduleValidate(); }},
    }});
    return el("label", {{ class: "mini-field" }}, label, inp);
  }}

  function miniNum(label, value, min, max, onChange) {{
    const inp = el("input", {{
      type: "number",
      value: String(value),
      min: String(min),
      max: String(max),
      oninput: (e) => {{ onChange(Number(e.target.value)); scheduleValidate(); }},
    }});
    return el("label", {{ class: "mini-field" }}, label, inp);
  }}

  function renderSaved() {{
    const slot = $("saved-slot");
    slot.textContent = "";
    if (!savedResult) return;
    const box = el("div", {{ class: "saved-box" }},
      el("strong", {{ text: "Saved to " + savedResult.path }})
    );
    for (const cmd of [
      "agu doctor --config " + savedResult.path,
      "agu build --config " + savedResult.path,
    ]) {{
      const copyBtn = el("button", {{
        type: "button",
        class: "btn",
        text: "Copy",
        onclick: async () => {{
          try {{
            await navigator.clipboard.writeText(cmd);
            copyBtn.textContent = "Copied";
            setTimeout(() => {{ copyBtn.textContent = "Copy"; }}, 1400);
          }} catch (_) {{}}
        }},
      }});
      box.appendChild(el("div", {{ class: "cmd-row" }}, el("code", {{ text: cmd }}), copyBtn));
    }}
    slot.appendChild(box);
  }}

  function renderStatus() {{
    const bar = $("bar-status");
    const hasSource = state.feeds.some((f) => (f.url || "").trim())
      || state.providers.kagi.enabled
      || state.providers.research.enabled;
    if (savedResult) {{
      bar.className = "bar-status ok";
      bar.textContent = "Saved to " + boot.target_name;
    }} else if (isValid) {{
      bar.className = "bar-status ok";
      bar.textContent = "Valid · ready to save";
    }} else if (!hasSource) {{
      bar.className = "bar-status";
      bar.textContent = "Add a feed or turn on a source to save.";
    }} else {{
      bar.className = "bar-status err";
      bar.textContent = lastError || "Check your settings.";
    }}
    $("save-btn").disabled = !isValid;
    $("download-btn").disabled = !lastToml;
    $("toml-box").textContent = lastToml;
    $("toml-box").style.display = showToml ? "block" : "none";
    $("toml-toggle").textContent = showToml ? "Hide TOML" : "View TOML";
  }}

  function render() {{
    const root = $("settings-root");
    root.textContent = "";
    root.append(
      renderReading(),
      renderInterests(),
      renderLocal(),
      renderSources(),
      renderDelivery()
    );
    renderSaved();
    renderStatus();
  }}

  async function postJson(path, payload) {{
    try {{
      const res = await fetch(path, {{
        method: "POST",
        headers: {{ "Content-Type": "application/json", "X-Agu-Csrf": csrf }},
        body: JSON.stringify(payload),
      }});
      return await res.json();
    }} catch (err) {{
      return {{ ok: false, error: String(err) }};
    }}
  }}

  function scheduleValidate() {{
    savedResult = null;
    clearTimeout(validateTimer);
    validateTimer = setTimeout(runValidate, 150);
  }}

  async function runValidate() {{
    const res = await postJson("/api/validate", state);
    if (res.ok) {{
      isValid = true;
      lastError = "";
      lastToml = res.toml;
    }} else {{
      isValid = false;
      lastError = res.error || "Invalid configuration";
      if (res.toml) lastToml = res.toml;
    }}
    renderStatus();
  }}

  $("save-btn").addEventListener("click", async () => {{
    const res = await postJson("/api/save", state);
    if (!res.ok) {{
      isValid = false;
      lastError = res.error || "Save failed.";
      renderStatus();
      return;
    }}
    savedResult = res;
    isValid = true;
    lastToml = res.toml;
    renderSaved();
    renderStatus();
  }});

  $("download-btn").addEventListener("click", () => {{
    if (!lastToml) return;
    const blob = new Blob([lastToml], {{ type: "application/toml;charset=utf-8" }});
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = boot.target_name || "agu.toml";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }});

  $("toml-toggle").addEventListener("click", () => {{
    showToml = !showToml;
    renderStatus();
    if (showToml) $("toml-box").scrollIntoView({{ behavior: "smooth", block: "nearest" }});
  }});

  $("stop-btn").addEventListener("click", async () => {{
    await postJson("/api/shutdown", {{}});
    $("bar-status").className = "bar-status ok";
    $("bar-status").textContent = "Server stopped. You can close this tab.";
    $("save-btn").disabled = true;
    $("stop-btn").disabled = true;
  }});

  render();
  runValidate();
}})();
</script>
</body>
</html>"""
    return doc.encode("utf-8")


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
                "default-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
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
    """Launch the localhost settings page, open browser, and serve until stopped."""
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
