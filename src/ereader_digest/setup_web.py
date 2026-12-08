"""Local-only editorial setup studio (`agu setup` / `agu init --web`) for agu.toml.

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

BROAD_INTERESTS: tuple[tuple[str, str], ...] = (
    ("science", "Science"),
    ("technology", "Technology"),
    ("education", "Education"),
    ("culture_arts", "Culture & Arts"),
    ("engineering", "Engineering"),
    ("biomedical", "Health & Medicine"),
    ("philosophy", "Philosophy"),
    ("psychology", "Psychology"),
    ("design", "Design"),
    ("architecture", "Architecture"),
)

SPECIFIC_INTEREST_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Computing & Open Source", (
        ("open_source", "Open Source"),
        ("software_projects", "Software Craft"),
        ("artificial_intelligence", "AI & Models"),
        ("computer_architecture", "Computer Architecture"),
        ("semiconductors", "Semiconductors"),
        ("risc_v", "RISC-V"),
        ("fpga", "FPGAs"),
        ("interfaces", "Human Interfaces"),
    )),
    ("Robotics & Hardware", (
        ("robotics", "Robotics"),
        ("biorobotics", "Biorobotics"),
        ("mechatronics", "Mechatronics"),
        ("actuators", "Actuators"),
        ("control_systems", "Control Systems"),
        ("biomechanics", "Biomechanics"),
        ("prosthetics", "Prosthetics"),
        ("haptics", "Haptics"),
    )),
    ("Science & Learning", (
        ("unusual_science", "Unusual Science"),
        ("neuroscience", "Neuroscience"),
        ("bioinformatics", "Bioinformatics"),
        ("cognitive_science", "Cognitive Science"),
        ("pedagogy", "Teaching & Pedagogy"),
        ("engineering_education", "Engineering Education"),
    )),
    ("Craft & Ideas", (
        ("craftsmanship", "Craftsmanship"),
        ("physical_computing", "Physical Computing"),
        ("technical_art", "Technical Art"),
        ("religious_philosophy", "Philosophy of Religion"),
        ("mindfulness", "Contemplative Practice"),
    )),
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
    "maker_spaces": "Makerspaces & workshops",
    "student_opportunities": "Student opportunities",
    "scholarships_grants": "Scholarships & grants",
    "conferences_workshops": "Talks & conferences",
    "public_events": "Public events & festivals",
    "design_art_culture": "Art, museums & culture",
    "civic_infrastructure": "Transit, roads & power",
    "public_services": "Weather & public services",
    "local_economy": "Local economy & jobs",
}

EXCLUSION_SUGGESTIONS: tuple[str, ...] = (
    "celebrity gossip",
    "crime",
    "sports betting",
    "influencers",
    "clickbait",
    "reality tv",
)

STARTER_FEEDS: tuple[dict[str, Any], ...] = (
    {
        "id": "lwn",
        "name": "LWN.net",
        "url": "https://lwn.net/headlines/rss",
        "language": "en",
        "section": "Software & Linux",
        "topics": ["open_source"],
        "priority": 2,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
        "blurb": "Linux kernel & free software journalism",
    },
    {
        "id": "mit-research",
        "name": "MIT News Research",
        "url": "https://news.mit.edu/rss/research",
        "language": "en",
        "section": "Science & Technology",
        "topics": ["science", "technology"],
        "priority": 2,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
        "blurb": "Science, engineering, and lab breakthroughs",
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
        "blurb": "Deep math, physics, biology, and computing",
    },
    {
        "id": "ars-technica",
        "name": "Ars Technica",
        "url": "https://feeds.arstechnica.com/arstechnica/index",
        "language": "en",
        "section": "Technology",
        "topics": ["technology", "science"],
        "priority": 1,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
        "blurb": "Technology, policy, space, and science",
    },
)

LOCAL_USEFUL_CATEGORIES: tuple[str, ...] = tuple(_LOCAL_USEFUL_CATEGORY_TERMS.keys())
RESEARCH_SOURCES: tuple[tuple[str, str], ...] = (
    ("arxiv", "arXiv preprints"),
    ("openalex", "OpenAlex papers"),
    ("pubmed", "PubMed biomedical"),
    ("github", "GitHub releases"),
    ("eric", "ERIC education"),
    ("plos", "PLOS open science"),
)
RESEARCH_SOURCE_IDS: tuple[str, ...] = tuple(code for code, _ in RESEARCH_SOURCES)
KAGI_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("world", "World"),
    ("tech", "Tech"),
    ("science", "Science"),
    ("ai", "AI"),
    ("linux", "Linux & OSS"),
    ("business", "Business"),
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
                "categories": ["world", "tech", "science"],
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
    """Return a clean, region-neutral starter configuration that builds out of the box."""
    state = blank_form_state()
    state["profile"]["broad_interests"] = {
        "science": 2,
        "technology": 2,
        "culture_arts": 1,
    }
    state["profile"]["specific_interests"] = {
        "open_source": 2,
    }
    state["feeds"] = [
        {k: v for k, v in feed.items() if k != "blurb"}
        for feed in STARTER_FEEDS[:2]
    ]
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
    kagi_categories = _clean_str_list(kagi_raw.get("categories")) or ["world", "tech", "science"]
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
        "broad_interests": [{"key": k, "label": label} for k, label in BROAD_INTERESTS],
        "specific_groups": [
            {"group": group, "topics": [{"key": k, "label": label} for k, label in items]}
            for group, items in SPECIFIC_INTEREST_GROUPS
        ],
        "languages": [{"code": code, "label": label} for code, label in LANGUAGE_CHOICES],
        "local_useful_categories": [
            {"key": key, "label": LOCAL_CATEGORY_LABELS.get(key, key.replace("_", " ").title())}
            for key in LOCAL_USEFUL_CATEGORIES
        ],
        "exclusions": list(EXCLUSION_SUGGESTIONS),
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
<title>agu — Compose Your Morning Paper</title>
<style>
:root {{
  --canvas: #f4f1ea;
  --sheet: #ffffff;
  --subtle: #f8f6f1;
  --ink: #171614;
  --ink-soft: #4e4a44;
  --muted: #827c73;
  --line: #e4dfd5;
  --line-strong: #c8c1b4;
  --accent: #191816;
  --accent-text: #fbfaf7;
  --star: #9a6700;
  --star-bg: #fdf6e2;
  --ok-bg: #edf5ef;
  --ok-ink: #18512b;
  --ok-line: #b7d9c1;
  --err-bg: #fbf0ee;
  --err-ink: #8f2318;
  --err-line: #e5b7b1;
  --serif: "Iowan Old Style", "Palatino Linotype", Georgia, "Times New Roman", serif;
  --sans: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", system-ui, sans-serif;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  --radius: 12px;
  --radius-sm: 8px;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--canvas);
  color: var(--ink);
  font-family: var(--sans);
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}}
header.topbar {{
  background: var(--sheet);
  border-bottom: 1px solid var(--line);
  position: sticky;
  top: 0;
  z-index: 20;
}}
.topbar-inner {{
  max-width: 1140px;
  margin: 0 auto;
  padding: 14px 24px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}}
.brand-wrap {{
  display: flex;
  align-items: baseline;
  gap: 12px;
}}
.brand {{
  font-family: var(--serif);
  font-size: 1.6rem;
  font-weight: 700;
  letter-spacing: -0.03em;
  margin: 0;
  line-height: 1;
}}
.mode-tag {{
  font-size: 0.78rem;
  color: var(--ink-soft);
  background: var(--subtle);
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 2px 10px;
}}
nav.steps {{
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}}
nav.steps button {{
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: 0.84rem;
  font-weight: 500;
  padding: 6px 12px;
  border-radius: 999px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  transition: background 0.15s, color 0.15s, border-color 0.15s;
}}
nav.steps button:hover {{
  color: var(--ink);
  background: var(--subtle);
}}
nav.steps button.active {{
  background: var(--accent);
  color: var(--accent-text);
  font-weight: 600;
}}
nav.steps button .num {{
  width: 19px;
  height: 19px;
  border-radius: 50%;
  border: 1px solid currentColor;
  font-size: 0.72rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  opacity: 0.85;
}}
nav.steps button.done:not(.active) {{
  color: var(--ink);
}}
nav.steps button.done:not(.active) .num {{
  background: var(--ok-bg);
  color: var(--ok-ink);
  border-color: var(--ok-line);
}}

main.shell {{
  max-width: 1140px;
  margin: 0 auto;
  padding: 28px 24px 56px;
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(300px, 0.85fr);
  gap: 28px;
  align-items: start;
}}
@media (max-width: 900px) {{
  main.shell {{ grid-template-columns: 1fr; padding: 18px 14px 40px; }}
}}

.wizard-card {{
  background: var(--sheet);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  box-shadow: 0 1px 2px rgba(20, 18, 14, 0.03), 0 12px 30px rgba(20, 18, 14, 0.04);
  overflow: hidden;
}}
.step-body {{
  padding: 32px 34px 28px;
}}
@media (max-width: 600px) {{
  .step-body {{ padding: 22px 18px 20px; }}
}}
.step-kicker {{
  font-size: 0.74rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--muted);
  margin: 0 0 6px;
}}
.step-title {{
  font-family: var(--serif);
  font-size: 1.7rem;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.2;
  margin: 0 0 8px;
}}
.step-lead {{
  font-size: 0.96rem;
  color: var(--ink-soft);
  margin: 0 0 26px;
}}
.block {{
  margin-bottom: 26px;
}}
.block:last-child {{ margin-bottom: 0; }}
.block-head {{
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 10px;
}}
.block-title {{
  font-size: 0.9rem;
  font-weight: 600;
  margin: 0;
}}
.block-note {{
  font-size: 0.8rem;
  color: var(--muted);
}}

/* Choice cards */
.cards-3 {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}}
.cards-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}}
@media (max-width: 640px) {{
  .cards-3, .cards-2 {{ grid-template-columns: 1fr; }}
}}
.choice-card {{
  border: 1.5px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--sheet);
  padding: 14px 15px;
  text-align: left;
  cursor: pointer;
  font: inherit;
  color: var(--ink);
  transition: border-color 0.14s, background 0.14s, transform 0.12s;
  display: flex;
  flex-direction: column;
  gap: 3px;
}}
.choice-card:hover {{
  border-color: var(--line-strong);
  background: var(--subtle);
}}
.choice-card.selected {{
  border-color: var(--accent);
  background: var(--subtle);
  box-shadow: inset 0 0 0 1px var(--accent);
}}
.choice-card strong {{
  font-size: 0.95rem;
  font-weight: 600;
}}
.choice-card .meta {{
  font-size: 0.8rem;
  font-weight: 600;
  color: var(--ink-soft);
}}
.choice-card span.desc {{
  font-size: 0.82rem;
  color: var(--muted);
  line-height: 1.35;
}}

/* Pills & Chips */
.pills {{
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}}
.pill {{
  border: 1px solid var(--line-strong);
  background: var(--sheet);
  color: var(--ink);
  border-radius: 999px;
  padding: 6px 13px;
  font: inherit;
  font-size: 0.85rem;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: all 0.12s;
}}
.pill:hover {{ background: var(--subtle); border-color: var(--ink); }}
.pill.selected {{
  background: var(--accent);
  color: var(--accent-text);
  border-color: var(--accent);
}}
.pill.core {{
  background: var(--star-bg);
  color: #5b3c00;
  border-color: #d7b25c;
  font-weight: 600;
}}

/* Topic cards with follow + star */
.topic-grid {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}}
@media (max-width: 600px) {{
  .topic-grid {{ grid-template-columns: 1fr; }}
}}
.topic-tile {{
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 9px 11px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  background: var(--sheet);
  transition: all 0.12s;
}}
.topic-tile.on {{
  border-color: var(--accent);
  background: var(--subtle);
}}
.topic-tile.core {{
  border-color: #c89b32;
  background: var(--star-bg);
}}
.topic-main {{
  border: none;
  background: transparent;
  font: inherit;
  font-size: 0.9rem;
  font-weight: 500;
  color: var(--ink);
  text-align: left;
  cursor: pointer;
  flex: 1;
  padding: 2px 0;
  display: flex;
  align-items: center;
  gap: 8px;
}}
.topic-dot {{
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: 1.5px solid var(--line-strong);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 0.7rem;
  flex-shrink: 0;
}}
.topic-tile.on .topic-dot {{
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-text);
}}
.topic-tile.core .topic-dot {{
  background: var(--star);
  border-color: var(--star);
  color: #fff;
}}
.star-btn {{
  border: 1px solid var(--line);
  background: var(--sheet);
  color: var(--muted);
  border-radius: 6px;
  padding: 3px 8px;
  font: inherit;
  font-size: 0.76rem;
  cursor: pointer;
  white-space: nowrap;
}}
.star-btn:hover {{ border-color: var(--ink); color: var(--ink); }}
.star-btn.starred {{
  background: var(--star);
  border-color: var(--star);
  color: #fff;
  font-weight: 600;
}}

/* Inputs */
.row-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  align-items: end;
}}
.row-3 {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  align-items: end;
}}
@media (max-width: 600px) {{
  .row-2, .row-3 {{ grid-template-columns: 1fr; }}
}}
label.field {{
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 0.83rem;
  font-weight: 600;
  color: var(--ink);
}}
label.field span.sub {{
  font-weight: 400;
  color: var(--muted);
  font-size: 0.78rem;
}}
input[type="text"], input[type="number"], input[type="url"], select {{
  font: inherit;
  font-size: 0.92rem;
  font-weight: 400;
  padding: 9px 11px;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-sm);
  background: var(--sheet);
  color: var(--ink);
  width: 100%;
}}
input:focus, select:focus {{
  outline: 2px solid var(--accent);
  outline-offset: -1px;
  border-color: var(--accent);
}}
.inline-bar {{
  display: flex;
  gap: 8px;
  margin-top: 10px;
}}
.inline-bar input {{ flex: 1; }}

/* Toggle switch rows */
.toggle-panel {{
  border: 1.5px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 16px 18px;
  margin-bottom: 12px;
  background: var(--sheet);
  transition: border-color 0.14s;
}}
.toggle-panel.active {{
  border-color: var(--accent);
  background: var(--subtle);
}}
.toggle-row {{
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  cursor: pointer;
}}
.toggle-row strong {{
  display: block;
  font-size: 0.96rem;
}}
.toggle-row span {{
  display: block;
  font-size: 0.83rem;
  color: var(--ink-soft);
  margin-top: 2px;
}}
.switch {{
  position: relative;
  width: 44px;
  height: 25px;
  flex-shrink: 0;
  margin-top: 2px;
}}
.switch input {{ opacity: 0; width: 0; height: 0; position: absolute; }}
.switch .track {{
  position: absolute;
  inset: 0;
  border-radius: 999px;
  background: #d5d0c6;
  transition: background 0.16s;
}}
.switch .track::after {{
  content: "";
  position: absolute;
  top: 3px;
  left: 3px;
  width: 19px;
  height: 19px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0,0,0,0.2);
  transition: transform 0.16s;
}}
.switch input:checked + .track {{ background: var(--accent); }}
.switch input:checked + .track::after {{ transform: translateX(19px); }}
.toggle-body {{
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--line);
}}

/* Feeds list */
.feed-item {{
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 11px 14px;
  background: var(--sheet);
  margin-bottom: 8px;
}}
.feed-summary {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}}
.feed-info strong {{
  font-size: 0.92rem;
  display: block;
}}
.feed-info small {{
  color: var(--muted);
  font-size: 0.78rem;
  word-break: break-all;
}}
.feed-actions {{
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}}
.feed-details {{
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}}

/* Miniature Cover Cards */
.cover-thumb {{
  height: 116px;
  border-radius: 6px;
  border: 1px solid var(--line-strong);
  margin-bottom: 10px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  position: relative;
}}
.cover-thumb.aperture .top {{
  flex: 1;
  background: #111110;
  color: #f6f4ef;
  padding: 10px 12px;
  display: flex;
  align-items: flex-end;
  font-family: var(--serif);
  font-size: 1.05rem;
  font-weight: 700;
  position: relative;
  overflow: hidden;
}}
.cover-thumb.aperture .top svg,
.mock-cover.aperture .mc-top svg {{
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}}
.cover-thumb.aperture .top span,
.mock-cover.aperture .mc-top .mc-title,
.mock-cover.aperture .mc-top .mc-sub {{
  position: relative;
  z-index: 1;
}}
.cover-thumb.aperture .obi {{
  height: 34px;
  background: #ffffff;
  color: #161513;
  padding: 6px 12px;
  font-size: 0.68rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-top: 1px solid #111;
}}
.cover-thumb.broadsheet {{
  background: #faf8f3;
  padding: 10px 12px;
  justify-content: space-between;
}}
.cover-thumb.broadsheet .mast {{
  font-family: var(--serif);
  font-size: 1.05rem;
  font-weight: 700;
  border-bottom: 2px solid #161513;
  padding-bottom: 4px;
}}
.cover-thumb.broadsheet .lines span {{
  display: block;
  height: 5px;
  background: #d8d2c7;
  margin-top: 6px;
  border-radius: 2px;
}}
.cover-thumb.minimal {{
  background: #ffffff;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 12px;
}}
.cover-thumb.minimal .mast {{
  font-family: var(--serif);
  font-size: 1.08rem;
  font-weight: 600;
}}
.cover-thumb.minimal .date {{
  font-size: 0.7rem;
  color: var(--muted);
  margin-top: 4px;
}}

/* Buttons & Footer */
.btn {{
  border: 1px solid var(--line-strong);
  background: var(--sheet);
  color: var(--ink);
  border-radius: var(--radius-sm);
  padding: 9px 15px;
  font: inherit;
  font-size: 0.88rem;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  white-space: nowrap;
  transition: all 0.12s;
}}
.btn:hover:not(:disabled) {{ border-color: var(--ink); background: var(--subtle); }}
.btn.primary {{
  background: var(--accent);
  color: var(--accent-text);
  border-color: var(--accent);
  font-weight: 600;
}}
.btn.primary:hover:not(:disabled) {{ background: #2d2b27; }}
.btn.ghost {{ border-color: transparent; color: var(--ink-soft); }}
.btn.ghost:hover:not(:disabled) {{ background: var(--subtle); color: var(--ink); }}
.btn.sm {{ padding: 5px 10px; font-size: 0.79rem; }}
.btn:disabled {{ opacity: 0.45; cursor: not-allowed; }}

.step-footer {{
  border-top: 1px solid var(--line);
  background: var(--subtle);
  padding: 16px 34px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}}
@media (max-width: 600px) {{
  .step-footer {{ padding: 14px 18px; }}
}}

/* Right-hand live newspaper preview */
.preview-pane {{
  position: sticky;
  top: 76px;
}}
.preview-card {{
  background: var(--sheet);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 20px;
  box-shadow: 0 1px 2px rgba(20, 18, 14, 0.03), 0 10px 26px rgba(20, 18, 14, 0.04);
}}
.ereader-frame {{
  background: #232220;
  border-radius: 14px;
  padding: 11px 11px 16px;
  margin-bottom: 16px;
  box-shadow: inset 0 1px 1px rgba(255,255,255,0.12);
}}
.ereader-screen {{
  background: #f9f7f2;
  border-radius: 5px;
  overflow: hidden;
  border: 1px solid #0e0e0d;
}}
.mock-cover {{
  min-height: 152px;
  display: flex;
  flex-direction: column;
}}
.mock-cover.aperture .mc-top {{
  flex: 1;
  min-height: 118px;
  background: #111110;
  color: #f6f4ef;
  padding: 16px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  position: relative;
  overflow: hidden;
}}
.mock-cover.aperture .mc-title {{
  font-family: var(--serif);
  font-size: 1.55rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.1;
}}
.mock-cover.aperture .mc-sub {{
  font-size: 0.72rem;
  opacity: 0.75;
  text-transform: uppercase;
  letter-spacing: 0.1em;
}}
.mock-cover.aperture .mc-obi {{
  background: #fff;
  color: #151412;
  padding: 10px 16px;
  font-size: 0.76rem;
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-top: 1px solid #111;
}}
.mock-cover.broadsheet {{
  background: #faf8f3;
  padding: 18px 16px;
}}
.mock-cover.broadsheet .mc-title {{
  font-family: var(--serif);
  font-size: 1.5rem;
  font-weight: 700;
  border-bottom: 2px solid #161513;
  padding-bottom: 6px;
}}
.mock-cover.broadsheet .mc-obi {{
  font-size: 0.76rem;
  color: var(--ink-soft);
  margin-top: 8px;
  display: flex;
  justify-content: space-between;
}}
.mock-cover.minimal {{
  background: #fff;
  padding: 28px 16px;
  text-align: center;
  justify-content: center;
}}
.mock-cover.minimal .mc-title {{
  font-family: var(--serif);
  font-size: 1.5rem;
  font-weight: 600;
}}
.mock-cover.minimal .mc-obi {{
  font-size: 0.76rem;
  color: var(--muted);
  margin-top: 6px;
}}

.summary-list {{
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: 0.84rem;
}}
.summary-list li {{
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px solid var(--line);
}}
.summary-list li:last-child {{ border-bottom: none; }}
.summary-list .k {{ color: var(--muted); flex-shrink: 0; }}
.summary-list .v {{ color: var(--ink); font-weight: 500; text-align: right; }}

.status-box {{
  margin-top: 14px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  font-size: 0.82rem;
  border: 1px solid var(--line);
  background: var(--subtle);
  color: var(--ink-soft);
}}
.status-box.ok {{ background: var(--ok-bg); border-color: var(--ok-line); color: var(--ok-ink); }}
.status-box.err {{ background: var(--err-bg); border-color: var(--err-line); color: var(--err-ink); }}

details.drawer {{
  margin-top: 14px;
  border-top: 1px solid var(--line);
  padding-top: 10px;
}}
details.drawer summary {{
  cursor: pointer;
  font-size: 0.8rem;
  color: var(--muted);
  user-select: none;
}}
details.drawer pre {{
  margin: 10px 0 0;
  padding: 11px;
  border-radius: var(--radius-sm);
  background: #171614;
  color: #f2efe9;
  font-family: var(--mono);
  font-size: 0.72rem;
  line-height: 1.45;
  max-height: 280px;
  overflow: auto;
  white-space: pre;
}}
details.subtle-details {{
  margin-top: 12px;
}}
details.subtle-details summary {{
  cursor: pointer;
  font-size: 0.82rem;
  color: var(--muted);
}}
.saved-card {{
  margin-top: 16px;
  padding: 16px;
  border-radius: var(--radius-sm);
  border: 1.5px solid var(--ok-line);
  background: var(--ok-bg);
  color: var(--ok-ink);
  font-size: 0.86rem;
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
  font-size: 0.76rem;
  background: #fff;
  color: var(--ink);
  border: 1px solid var(--ok-line);
  border-radius: 6px;
  padding: 6px 9px;
  overflow-x: auto;
}}
.group-sub {{
  font-size: 0.75rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
  margin: 14px 0 7px;
}}
.check-line {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 0.88rem;
  cursor: pointer;
  margin-right: 18px;
  margin-top: 8px;
}}
.hidden {{ display: none !important; }}
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand-wrap">
      <h1 class="brand">agu</h1>
      <span class="mode-tag" id="mode-tag"></span>
    </div>
    <nav class="steps" id="step-nav" aria-label="Setup steps"></nav>
  </div>
</header>

<main class="shell">
  <section class="wizard-card" aria-live="polite">
    <div class="step-body" id="step-body"></div>
    <div class="step-footer">
      <button type="button" class="btn ghost" id="prev-btn">← Back</button>
      <div style="display:flex;gap:8px;align-items:center;">
        <button type="button" class="btn primary" id="next-btn">Continue →</button>
      </div>
    </div>
  </section>

  <aside class="preview-pane">
    <div class="preview-card">
      <div class="ereader-frame">
        <div class="ereader-screen">
          <div class="mock-cover aperture" id="mock-cover"></div>
        </div>
      </div>
      <ul class="summary-list" id="summary-list"></ul>
      <div class="status-box" id="status-box">Ready when you are.</div>
      <details class="drawer">
        <summary>Inspect raw agu.toml</summary>
        <pre id="toml-preview"></pre>
      </details>
    </div>
  </aside>
</main>

<script type="application/json" id="agu-bootstrap">{bootstrap_json}</script>
<script>
(() => {{
  const boot = JSON.parse(document.getElementById("agu-bootstrap").textContent);
  const csrf = boot.csrf;
  const schema = boot.schema;
  const state = boot.state;
  let currentStep = 0;
  let lastValidToml = "";
  let isConfigValid = false;
  let validationError = "";
  let savedResult = null;
  let validateTimer = null;
  const expandedFeeds = new Set();

  const STEPS = [
    {{ id: "rhythm", label: "Rhythm" }},
    {{ id: "interests", label: "Interests" }},
    {{ id: "local", label: "Local" }},
    {{ id: "sources", label: "Sources" }},
    {{ id: "finish", label: "Finish" }},
  ];

  const PACE_PRESETS = [
    {{ id: "brief", name: "Brief", range: "6 – 9 min", desc: "A crisp scan over coffee", min: 6, target: 8, max: 9 }},
    {{ id: "classic", name: "Classic", range: "8 – 14 min", desc: "A calm, complete morning paper", min: 8, target: 11, max: 14 }},
    {{ id: "unrushed", name: "Unrushed", range: "12 – 20 min", desc: "More depth, still strictly finite", min: 12, target: 16, max: 20 }},
  ];

  const LOCAL_MODES = [
    {{ policy: "none", appetite: 0, title: "Skip local news", desc: "Keep my edition focused on global topics and my feeds." }},
    {{ policy: "utility_only", appetite: 2, title: "Practical & civic", desc: "Transit, power, weather alerts, schools, and local events." }},
    {{ policy: "ordinary", appetite: 3, title: "Full local picture", desc: "Everyday local journalism plus practical civic updates." }},
    {{ policy: "exception_only", appetite: 1, title: "Big stories only", desc: "Stay quiet locally unless something major happens." }},
  ];

  const WORLD_LEVELS = [
    {{ v: 0, label: "Off" }},
    {{ v: 1, label: "Light" }},
    {{ v: 2, label: "Regular" }},
    {{ v: 3, label: "Core" }},
  ];

  const langLabelMap = new Map(schema.languages.map((l) => [l.code, l.label]));
  const topicLabelMap = new Map();
  for (const b of schema.broad_interests) topicLabelMap.set(b.key, b.label);
  for (const g of schema.specific_groups) {{
    for (const t of g.topics) topicLabelMap.set(t.key, t.label);
  }}

  if (!boot.exists && state.edition.timezone === "UTC") {{
    try {{
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (tz && tz.includes("/")) state.edition.timezone = tz;
    }} catch (_) {{}}
  }}

  const $ = (id) => document.getElementById(id);
  $("mode-tag").textContent = boot.fresh
    ? "Starting fresh · " + boot.target_name
    : (boot.exists ? "Editing · " + boot.target_name : "New paper · " + boot.target_name);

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
    for (const child of children) {{
      if (child === null || child === undefined || child === false) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }}
    return node;
  }}

  function prettyTopic(key) {{
    return topicLabelMap.get(key) || key.replace(/_/g, " ").replace(/\\b\\w/g, (c) => c.toUpperCase());
  }}

  function activeSourceCount() {{
    return state.feeds.filter((f) => (f.url || "").trim()).length
      + (state.providers.kagi.enabled ? 1 : 0)
      + (state.providers.research.enabled ? 1 : 0);
  }}

  function interestCount() {{
    return Object.keys(state.profile.broad_interests || {{}}).length
      + Object.keys(state.profile.specific_interests || {{}}).length;
  }}

  function stepDone(idx) {{
    if (idx === 0) return (state.edition.languages || []).length > 0 && state.edition.target_minutes > 0;
    if (idx === 1) return interestCount() > 0 || state.profile.world_news_appetite > 0;
    if (idx === 2) return state.profile.local_information.policy === "none" || Boolean((state.profile.city || "").trim() || (state.profile.country_region || "").trim() !== "World");
    if (idx === 3) return activeSourceCount() > 0;
    return Boolean(savedResult);
  }}

  function renderNav() {{
    const nav = $("step-nav");
    nav.textContent = "";
    STEPS.forEach((step, idx) => {{
      const done = stepDone(idx) && idx < currentStep;
      const cls = idx === currentStep ? "active" : (done ? "done" : "");
      const btn = el("button", {{
        type: "button",
        class: cls,
        onclick: () => {{ currentStep = idx; renderAll(); window.scrollTo({{ top: 0, behavior: "smooth" }}); }},
      }},
        el("span", {{ class: "num", text: done ? "✓" : String(idx + 1) }}),
        step.label
      );
      nav.appendChild(btn);
    }});

    $("prev-btn").style.visibility = currentStep === 0 ? "hidden" : "visible";
    const nextBtn = $("next-btn");
    if (currentStep === STEPS.length - 1) {{
      nextBtn.className = "btn primary";
      nextBtn.textContent = savedResult ? "Save again" : "Save " + boot.target_name;
      nextBtn.disabled = !isConfigValid;
    }} else {{
      nextBtn.className = "btn primary";
      nextBtn.textContent = "Continue →";
      nextBtn.disabled = false;
    }}
  }}

  function makeTopoSvg() {{
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 280 120");
    svg.setAttribute("preserveAspectRatio", "xMidYMid slice");
    svg.setAttribute("aria-hidden", "true");
    const paths = [
      ["M-10,24 C45,8 78,48 135,34 C192,20 225,-4 295,18", "0.18", "1"],
      ["M-10,46 C52,24 92,68 152,50 C205,34 235,14 295,38", "0.34", "1.4"],
      ["M-10,70 C58,48 106,92 168,70 C216,52 246,36 295,62", "0.18", "1"],
      ["M-10,96 C64,74 114,114 182,92 C230,76 254,66 295,88", "0.30", "1.3"],
      ["M140,-8 C162,18 198,28 242,10 C268,0 284,-4 295,4", "0.16", "1"],
      ["M156,128 C184,102 222,94 260,114 C276,122 288,124 296,120", "0.18", "1"],
    ];
    for (const [d, op, sw] of paths) {{
      const p = document.createElementNS(ns, "path");
      p.setAttribute("d", d);
      p.setAttribute("fill", "none");
      p.setAttribute("stroke", "#ffffff");
      p.setAttribute("stroke-opacity", op);
      p.setAttribute("stroke-width", sw);
      svg.appendChild(p);
    }}
    return svg;
  }}

  function renderPreview() {{
    const cover = $("mock-cover");
    const style = state.edition.cover_style || "aperture";
    cover.className = "mock-cover " + style;
    cover.textContent = "";
    const title = (state.edition.title || "agu").trim() || "agu";
    const todayStr = new Date().toLocaleDateString("en-GB", {{ day: "numeric", month: "long", year: "numeric" }});
    const mins = "~" + state.edition.target_minutes + " min read";

    if (style === "aperture") {{
      cover.append(
        el("div", {{ class: "mc-top" }},
          makeTopoSvg(),
          el("div", {{ class: "mc-sub", text: "Morning Edition" }}),
          el("div", {{ class: "mc-title", text: title }})
        ),
        el("div", {{ class: "mc-obi" }},
          el("span", {{ text: todayStr }}),
          el("strong", {{ text: mins }})
        )
      );
    }} else if (style === "broadsheet") {{
      cover.append(
        el("div", {{ class: "mc-title", text: title }}),
        el("div", {{ class: "mc-obi" }},
          el("span", {{ text: todayStr }}),
          el("span", {{ text: mins }})
        )
      );
    }} else {{
      cover.append(
        el("div", {{ class: "mc-title", text: title }}),
        el("div", {{ class: "mc-obi", text: todayStr + " · " + mins }})
      );
    }}

    const list = $("summary-list");
    list.textContent = "";
    const langs = (state.edition.languages || ["en"]).map((c) => langLabelMap.get(c) || c).join(", ");
    const loc = state.profile.local_information.policy === "none"
      ? "Off"
      : ([state.profile.city, state.profile.country_region].filter(Boolean).join(", ") || "On");

    const allInterests = [
      ...Object.entries(state.profile.specific_interests || {{}}),
      ...Object.entries(state.profile.broad_interests || {{}}),
    ].sort((a, b) => b[1] - a[1]);
    const topicText = allInterests.length
      ? allInterests.slice(0, 3).map(([k, w]) => (w === 3 ? "★ " : "") + prettyTopic(k)).join(", ")
        + (allInterests.length > 3 ? " +" + (allInterests.length - 3) : "")
      : "None chosen yet";

    const srcParts = [];
    const feedN = state.feeds.filter((f) => (f.url || "").trim()).length;
    if (feedN) srcParts.push(feedN + " RSS feed" + (feedN === 1 ? "" : "s"));
    if (state.providers.kagi.enabled) srcParts.push("Kagi News");
    if (state.providers.research.enabled) srcParts.push("Research APIs");
    const srcText = srcParts.length ? srcParts.join(" · ") : "None yet (Step 4)";

    const rows = [
      ["Pace", state.edition.minimum_minutes + "–" + state.edition.maximum_minutes + " min (target " + state.edition.target_minutes + ")"],
      ["Languages", langs],
      ["Topics", topicText],
      ["Local", loc],
      ["Sources", srcText],
      ["Kobo Sync", state.kobo.enabled ? "Auto-publish (keep " + state.kobo.keep_latest + ")" : "Manual EPUB"],
    ];
    for (const [k, v] of rows) {{
      list.appendChild(el("li", null, el("span", {{ class: "k", text: k }}), el("span", {{ class: "v", text: v }})));
    }}

    const box = $("status-box");
    if (savedResult) {{
      box.className = "status-box ok";
      box.textContent = "Saved to " + savedResult.path;
    }} else if (isConfigValid) {{
      box.className = "status-box ok";
      box.textContent = "Ready to save — every setting is valid.";
    }} else if (activeSourceCount() === 0 && currentStep < 3) {{
      box.className = "status-box";
      box.textContent = "Looking good — you'll pick at least one source on Step 4.";
    }} else {{
      box.className = "status-box err";
      box.textContent = validationError || "Pick at least one source on Step 4 to finish.";
    }}
  }}

  function renderStep1(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "Step 1 of 5" }}),
      el("h2", {{ class: "step-title", text: "How do you like to read in the morning?" }}),
      el("p", {{ class: "step-lead", text: "Your edition always ends cleanly inside your time window — no endless scroll, no filler." }})
    );

    const paceBlock = el("div", {{ class: "block" }},
      el("div", {{ class: "block-head" }},
        el("h3", {{ class: "block-title", text: "Reading length" }}),
        el("span", {{ class: "block-note", text: "Pick a pace" }})
      )
    );
    const grid = el("div", {{ class: "cards-3" }});
    for (const p of PACE_PRESETS) {{
      const selected = state.edition.minimum_minutes === p.min
        && state.edition.target_minutes === p.target
        && state.edition.maximum_minutes === p.max;
      grid.appendChild(el("button", {{
        type: "button",
        class: "choice-card" + (selected ? " selected" : ""),
        onclick: () => {{
          state.edition.minimum_minutes = p.min;
          state.edition.target_minutes = p.target;
          state.edition.maximum_minutes = p.max;
          renderAll();
          scheduleValidate();
        }},
      }},
        el("strong", {{ text: p.name }}),
        el("span", {{ class: "meta", text: p.range }}),
        el("span", {{ class: "desc", text: p.desc }})
      ));
    }}
    paceBlock.appendChild(grid);

    const customDet = el("details", {{ class: "subtle-details" }},
      el("summary", {{ text: "Fine-tune exact minutes & lookback window" }}),
      el("div", {{ class: "row-3", style: "margin-top:10px;" }},
        makeNum("Minimum (min)", state.edition.minimum_minutes, 1, 120, (v) => {{ state.edition.minimum_minutes = v; }}),
        makeNum("Target (min)", state.edition.target_minutes, 1, 120, (v) => {{ state.edition.target_minutes = v; }}),
        makeNum("Maximum (min)", state.edition.maximum_minutes, 1, 120, (v) => {{ state.edition.maximum_minutes = v; }})
      ),
      el("div", {{ class: "row-2", style: "margin-top:10px;" }},
        makeNum("Freshness window (hours)", state.edition.lookback_hours, 6, 720, (v) => {{ state.edition.lookback_hours = v; }}),
        makeNum("Max stories from one feed", state.edition.max_per_feed, 1, 25, (v) => {{ state.edition.max_per_feed = v; }})
      )
    );
    paceBlock.appendChild(customDet);
    root.appendChild(paceBlock);

    const langBlock = el("div", {{ class: "block" }},
      el("div", {{ class: "block-head" }},
        el("h3", {{ class: "block-title", text: "Languages you read" }}),
        el("span", {{ class: "block-note", text: "Articles stay in their original language" }})
      )
    );
    const pills = el("div", {{ class: "pills" }});
    const selectedLangs = new Set(state.edition.languages || ["en"]);
    const allCodes = [...schema.languages.map((l) => l.code)];
    for (const c of selectedLangs) {{ if (!allCodes.includes(c)) allCodes.push(c); }}
    for (const code of allCodes) {{
      const active = selectedLangs.has(code);
      pills.appendChild(el("button", {{
        type: "button",
        class: "pill" + (active ? " selected" : ""),
        onclick: () => {{
          if (active && selectedLangs.size > 1) selectedLangs.delete(code);
          else selectedLangs.add(code);
          state.edition.languages = [...selectedLangs];
          state.edition.language = state.edition.languages[0];
          renderAll();
          scheduleValidate();
        }},
      }}, langLabelMap.get(code) || code));
    }}
    langBlock.appendChild(pills);

    const langInput = el("input", {{ type: "text", placeholder: "Add another language code (e.g. sv, pl, ar, zh-Hans)" }});
    const addLang = () => {{
      const code = langInput.value.trim();
      if (!code) return;
      if (!state.edition.languages.includes(code)) state.edition.languages.push(code);
      langInput.value = "";
      renderAll();
      scheduleValidate();
    }};
    langInput.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); addLang(); }} }});
    langBlock.appendChild(el("div", {{ class: "inline-bar" }}, langInput, el("button", {{ type: "button", class: "btn sm", text: "Add", onclick: addLang }})));
    root.appendChild(langBlock);

    const metaBlock = el("div", {{ class: "block row-2" }},
      makeText("Name of your paper", state.edition.title, "agu", (v) => {{ state.edition.title = v; }}, "Shown on your cover & title page"),
      makeText("Your timezone", state.edition.timezone, "Europe/Berlin", (v) => {{ state.edition.timezone = v; }}, "Auto-detected from your browser")
    );
    root.appendChild(metaBlock);
  }}

  function renderStep2(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "Step 2 of 5" }}),
      el("h2", {{ class: "step-title", text: "What do you genuinely want to read about?" }}),
      el("p", {{ class: "step-lead", text: "Click any subject to follow it. Tap ★ Core on the things you never want to miss." }})
    );

    const broadBlock = el("div", {{ class: "block" }},
      el("div", {{ class: "block-head" }},
        el("h3", {{ class: "block-title", text: "Broad subjects" }}),
        el("span", {{ class: "block-note", text: "Tap to follow · ★ for priority" }})
      )
    );
    const broadGrid = el("div", {{ class: "topic-grid" }});
    const broadList = [...schema.broad_interests];
    const knownBroad = new Set(broadList.map((x) => x.key));
    for (const k of Object.keys(state.profile.broad_interests || {{}})) {{
      if (!knownBroad.has(k)) broadList.push({{ key: k, label: prettyTopic(k) }});
    }}
    for (const item of broadList) {{
      const w = Number(state.profile.broad_interests[item.key] || 0);
      broadGrid.appendChild(makeTopicTile(item.label, w, (nextW) => {{
        if (nextW === 0) delete state.profile.broad_interests[item.key];
        else state.profile.broad_interests[item.key] = nextW;
        renderAll();
        scheduleValidate();
      }}));
    }}
    broadBlock.appendChild(broadGrid);
    root.appendChild(broadBlock);

    const specBlock = el("div", {{ class: "block" }},
      el("div", {{ class: "block-head" }},
        el("h3", {{ class: "block-title", text: "Specific interests" }}),
        el("span", {{ class: "block-note", text: "Specific matches outrank broad topics" }})
      )
    );

    const activeSpec = Object.entries(state.profile.specific_interests || {{}});
    if (activeSpec.length) {{
      const chosenGrid = el("div", {{ class: "topic-grid", style: "margin-bottom:12px;" }});
      for (const [key, w] of activeSpec) {{
        chosenGrid.appendChild(makeTopicTile(prettyTopic(key), Number(w), (nextW) => {{
          if (nextW === 0) delete state.profile.specific_interests[key];
          else state.profile.specific_interests[key] = nextW;
          renderAll();
          scheduleValidate();
        }}));
      }}
      specBlock.appendChild(chosenGrid);
    }}

    const customInput = el("input", {{ type: "text", placeholder: "Add anything you care about (e.g. typography, urbanism, rust, gardening)" }});
    const addCustom = () => {{
      const clean = customInput.value.trim().toLowerCase().replace(/\\s+/g, "_");
      if (!clean) return;
      state.profile.specific_interests[clean] = 2;
      customInput.value = "";
      renderAll();
      scheduleValidate();
    }};
    customInput.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); addCustom(); }} }});
    specBlock.appendChild(el("div", {{ class: "inline-bar" }}, customInput, el("button", {{ type: "button", class: "btn", text: "+ Add interest", onclick: addCustom }})));

    for (const grp of schema.specific_groups) {{
      specBlock.appendChild(el("div", {{ class: "group-sub", text: grp.group }}));
      const pRow = el("div", {{ class: "pills" }});
      for (const t of grp.topics) {{
        const w = Number(state.profile.specific_interests[t.key] || 0);
        const cls = w === 3 ? "pill core" : (w > 0 ? "pill selected" : "pill");
        pRow.appendChild(el("button", {{
          type: "button",
          class: cls,
          onclick: () => {{
            if (w === 0) state.profile.specific_interests[t.key] = 2;
            else delete state.profile.specific_interests[t.key];
            renderAll();
            scheduleValidate();
          }},
        }}, (w === 3 ? "★ " : (w > 0 ? "✓ " : "+ ")) + t.label));
      }}
      specBlock.appendChild(pRow);
    }}
    root.appendChild(specBlock);

    const worldBlock = el("div", {{ class: "block" }},
      el("div", {{ class: "block-head" }},
        el("h3", {{ class: "block-title", text: "General world news" }}),
        el("span", {{ class: "block-note", text: "Major international developments" }})
      )
    );
    const wPills = el("div", {{ class: "pills" }});
    for (const opt of WORLD_LEVELS) {{
      wPills.appendChild(el("button", {{
        type: "button",
        class: "pill" + (state.profile.world_news_appetite === opt.v ? " selected" : ""),
        text: opt.label,
        onclick: () => {{ state.profile.world_news_appetite = opt.v; renderAll(); scheduleValidate(); }},
      }}));
    }}
    worldBlock.appendChild(wPills);
    root.appendChild(worldBlock);

    const exBlock = el("div", {{ class: "block" }},
      el("div", {{ class: "block-head" }},
        el("h3", {{ class: "block-title", text: "Topics to leave out" }}),
        el("span", {{ class: "block-note", text: "Filtered out before selection" }})
      )
    );
    const exSet = new Set(state.profile.exclusions || []);
    const exAll = [...new Set([...schema.exclusions, ...exSet])];
    const exPills = el("div", {{ class: "pills" }});
    for (const term of exAll) {{
      const on = exSet.has(term);
      exPills.appendChild(el("button", {{
        type: "button",
        class: "pill" + (on ? " selected" : ""),
        text: (on ? "× " : "+ ") + term,
        onclick: () => {{
          if (on) exSet.delete(term);
          else exSet.add(term);
          state.profile.exclusions = [...exSet];
          renderAll();
          scheduleValidate();
        }},
      }}));
    }}
    exBlock.appendChild(exPills);
    const exInput = el("input", {{ type: "text", placeholder: "Add another word or phrase to block" }});
    const addEx = () => {{
      const val = exInput.value.trim();
      if (!val) return;
      if (!state.profile.exclusions.includes(val)) state.profile.exclusions.push(val);
      exInput.value = "";
      renderAll();
      scheduleValidate();
    }};
    exInput.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); addEx(); }} }});
    exBlock.appendChild(el("div", {{ class: "inline-bar" }}, exInput, el("button", {{ type: "button", class: "btn sm", text: "Block", onclick: addEx }})));
    root.appendChild(exBlock);
  }}

  function renderStep3(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "Step 3 of 5" }}),
      el("h2", {{ class: "step-title", text: "Do you want local news from where you live?" }}),
      el("p", {{ class: "step-lead", text: "Completely optional. Skip it if you only want your topics and feeds." }})
    );

    const modeBlock = el("div", {{ class: "block" }});
    const grid = el("div", {{ class: "cards-2" }});
    const curPolicy = state.profile.local_information.policy || "none";
    for (const m of LOCAL_MODES) {{
      const selected = curPolicy === m.policy;
      grid.appendChild(el("button", {{
        type: "button",
        class: "choice-card" + (selected ? " selected" : ""),
        onclick: () => {{
          state.profile.local_information.policy = m.policy;
          state.profile.local_information.appetite = m.appetite;
          renderAll();
          scheduleValidate();
        }},
      }},
        el("strong", {{ text: m.title }}),
        el("span", {{ class: "desc", text: m.desc }})
      ));
    }}
    modeBlock.appendChild(grid);
    root.appendChild(modeBlock);

    if (curPolicy !== "none") {{
      root.appendChild(el("div", {{ class: "block row-2" }},
        makeText("City", state.profile.city || "", "e.g. Lisbon, Kyoto, Prishtina", (v) => {{ state.profile.city = v; }}),
        makeText("Country or region", state.profile.country_region === "World" ? "" : state.profile.country_region, "e.g. Portugal, Japan, Kosovo", (v) => {{ state.profile.country_region = v.trim() || "World"; }})
      ));

      root.appendChild(el("div", {{ class: "block" }},
        makeText("Nearby regions (optional)", (state.profile.nearby_regions || []).join(", "), "e.g. Iberia, Balkans, Kansai", (v) => {{
          state.profile.nearby_regions = v.split(",").map((s) => s.trim()).filter(Boolean);
        }}, "Comma-separated")
      ));

      const catBlock = el("div", {{ class: "block" }},
        el("div", {{ class: "block-head" }},
          el("h3", {{ class: "block-title", text: "What local news is actually useful to you?" }}),
          el("span", {{ class: "block-note", text: "Tap any that matter" }})
        )
      );
      const selectedCats = new Set(state.profile.local_information.useful_categories || []);
      const catPills = el("div", {{ class: "pills" }});
      for (const cat of schema.local_useful_categories) {{
        const on = selectedCats.has(cat.key);
        catPills.appendChild(el("button", {{
          type: "button",
          class: "pill" + (on ? " selected" : ""),
          text: (on ? "✓ " : "+ ") + cat.label,
          onclick: () => {{
            if (on) selectedCats.delete(cat.key);
            else selectedCats.add(cat.key);
            state.profile.local_information.useful_categories = [...selectedCats];
            renderAll();
            scheduleValidate();
          }},
        }}));
      }}
      catBlock.appendChild(catPills);
      root.appendChild(catBlock);
    }}
  }}

  function renderStep4(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "Step 4 of 5" }}),
      el("h2", {{ class: "step-title", text: "Where should your stories come from?" }}),
      el("p", {{ class: "step-lead", text: "Turn on any combination below. Overlapping stories are merged automatically." }})
    );

    // 1. Direct RSS / Atom feeds
    const feedPanel = el("div", {{ class: "toggle-panel" + (state.feeds.length ? " active" : "") }});
    feedPanel.append(
      el("div", {{ class: "block-head", style: "margin-bottom:6px;" }},
        el("strong", {{ text: "Direct websites & RSS feeds" }}),
        el("span", {{ class: "block-note", text: "Always fresh, original language" }})
      )
    );

    // 1-click starter feeds
    const existingUrls = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
    const starterPills = el("div", {{ class: "pills", style: "margin:10px 0 14px;" }});
    for (const sf of schema.starter_feeds) {{
      const added = existingUrls.has(sf.url.toLowerCase());
      starterPills.appendChild(el("button", {{
        type: "button",
        class: "pill" + (added ? " selected" : ""),
        title: sf.blurb,
        text: (added ? "✓ " : "+ ") + sf.name,
        onclick: () => {{
          if (added) {{
            state.feeds = state.feeds.filter((f) => (f.url || "").trim().toLowerCase() !== sf.url.toLowerCase());
          }} else {{
            const copy = Object.assign({{}}, sf);
            delete copy.blurb;
            state.feeds.push(copy);
          }}
          renderAll();
          scheduleValidate();
        }},
      }}));
    }}
    feedPanel.append(
      el("div", {{ class: "group-sub", style: "margin-top:6px;", text: "Quick-add trusted feeds" }}),
      starterPills
    );

    // Active feed list
    if (state.feeds.length) {{
      state.feeds.forEach((feed, idx) => {{
        const key = (feed.url || "") + "#" + idx;
        const isOpen = expandedFeeds.has(key);
        const item = el("div", {{ class: "feed-item" }});
        item.appendChild(el("div", {{ class: "feed-summary" }},
          el("div", {{ class: "feed-info" }},
            el("strong", {{ text: feed.name || "Untitled feed" }}),
            el("small", {{ text: (feed.section ? feed.section + " · " : "") + (feed.url || "No URL yet") }})
          ),
          el("div", {{ class: "feed-actions" }},
            el("button", {{
              type: "button",
              class: "btn sm ghost",
              text: isOpen ? "Hide" : "Options",
              onclick: () => {{
                if (isOpen) expandedFeeds.delete(key);
                else expandedFeeds.add(key);
                renderAll();
              }},
            }}),
            el("button", {{
              type: "button",
              class: "btn sm ghost",
              text: "Remove",
              onclick: () => {{
                state.feeds.splice(idx, 1);
                renderAll();
                scheduleValidate();
              }},
            }})
          )
        ));
        if (isOpen) {{
          const det = el("div", {{ class: "feed-details" }},
            el("div", {{ class: "row-2" }},
              makeText("Name", feed.name || "", "Site name", (v) => {{ feed.name = v; }}),
              makeText("Feed URL", feed.url || "", "https://example.org/rss.xml", (v) => {{ feed.url = v; }})
            ),
            el("div", {{ class: "row-3", style: "margin-top:10px;" }},
              makeText("Section", feed.section || "", "e.g. Local, Science", (v) => {{ feed.section = v; }}),
              makeText("Language", feed.language || "", "en", (v) => {{ feed.language = v; }}),
              makeNum("Priority (0–3)", feed.priority ?? 1, 0, 3, (v) => {{ feed.priority = v; }})
            ),
            makeCheck("Fetch full article page (use for teaser-only RSS feeds)", Boolean(feed.extract_linked_pages), (checked) => {{
              feed.extract_linked_pages = checked;
            }})
          );
          item.appendChild(det);
        }}
        feedPanel.appendChild(item);
      }});
    }}

    // Add custom feed bar + OPML import
    const nameIn = el("input", {{ type: "text", placeholder: "Site name (optional)" }});
    const urlIn = el("input", {{ type: "url", placeholder: "Paste any RSS or Atom feed URL (https://...)" }});
    const doAddFeed = () => {{
      const u = urlIn.value.trim();
      if (!u) return;
      state.feeds.push({{
        id: "",
        name: nameIn.value.trim() || u.replace(/^https?:\\/\\//, "").split("/")[0],
        url: u,
        language: state.edition.language || "en",
        section: "",
        topics: [],
        priority: 1,
        extract_linked_pages: false,
        trusted_image_hosts: [],
      }});
      nameIn.value = "";
      urlIn.value = "";
      renderAll();
      scheduleValidate();
    }};
    urlIn.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); doAddFeed(); }} }});

    const opmlInput = el("input", {{ type: "file", accept: ".opml,.xml,text/xml,application/xml", style: "display:none;" }});
    opmlInput.addEventListener("change", async (event) => {{
      const file = event.target.files && event.target.files[0];
      if (!file) return;
      const text = await file.text();
      event.target.value = "";
      const res = await postJson("/api/parse-opml", {{ opml: text, default_language: state.edition.language || "" }});
      if (!res.ok) {{
        validationError = "OPML import failed: " + res.error;
        renderPreview();
        return;
      }}
      const seen = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
      for (const f of res.feeds) {{
        const k = (f.url || "").trim().toLowerCase();
        if (!k || seen.has(k)) continue;
        seen.add(k);
        state.feeds.push(f);
      }}
      renderAll();
      scheduleValidate();
    }});
    const opmlBtn = el("label", {{ class: "btn sm", style: "cursor:pointer;" }}, "Import OPML file", opmlInput);

    feedPanel.append(
      el("div", {{ class: "row-2", style: "margin-top:12px;" }}, urlIn, nameIn),
      el("div", {{ style: "display:flex;gap:8px;margin-top:8px;flex-wrap:wrap;" }},
        el("button", {{ type: "button", class: "btn sm", text: "+ Add feed", onclick: doAddFeed }}),
        opmlBtn
      )
    );
    root.appendChild(feedPanel);

    // 2. Optional Kagi News
    const kagiOn = Boolean(state.providers.kagi.enabled);
    const kagiPanel = makeTogglePanel(
      "Kagi News daily briefs",
      "Optional curated multi-source summaries with key points & perspectives (noncommercial).",
      kagiOn,
      (on) => {{ state.providers.kagi.enabled = on; renderAll(); scheduleValidate(); }}
    );
    if (kagiOn) {{
      const kBody = el("div", {{ class: "toggle-body" }});
      const kSet = new Set(state.providers.kagi.categories || []);
      const kPills = el("div", {{ class: "pills" }});
      for (const c of schema.kagi_categories) {{
        const on = kSet.has(c.id);
        kPills.appendChild(el("button", {{
          type: "button",
          class: "pill" + (on ? " selected" : ""),
          text: (on ? "✓ " : "+ ") + c.label,
          onclick: () => {{
            if (on && kSet.size > 1) kSet.delete(c.id);
            else kSet.add(c.id);
            state.providers.kagi.categories = [...kSet];
            renderAll();
            scheduleValidate();
          }},
        }}));
      }}
      const extraCat = el("input", {{ type: "text", placeholder: "Add another Kagi feed (e.g. kosovo, germany, japan)" }});
      const addKCat = () => {{
        const val = extraCat.value.trim().toLowerCase();
        if (!val) return;
        if (!state.providers.kagi.categories.includes(val)) state.providers.kagi.categories.push(val);
        extraCat.value = "";
        renderAll();
        scheduleValidate();
      }};
      extraCat.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); addKCat(); }} }});
      const extras = (state.providers.kagi.categories || []).filter((c) => !schema.kagi_categories.some((x) => x.id === c));
      for (const custom of extras) {{
        kPills.appendChild(el("button", {{
          type: "button",
          class: "pill selected",
          text: "× " + custom,
          onclick: () => {{
            state.providers.kagi.categories = state.providers.kagi.categories.filter((x) => x !== custom);
            renderAll();
            scheduleValidate();
          }},
        }}));
      }}
      kBody.append(kPills, el("div", {{ class: "inline-bar" }}, extraCat, el("button", {{ type: "button", class: "btn sm", text: "Add", onclick: addKCat }})));
      kagiPanel.appendChild(kBody);
    }}
    root.appendChild(kagiPanel);

    // 3. Optional Research & Open-Source APIs
    const resOn = Boolean(state.providers.research.enabled);
    const resPanel = makeTogglePanel(
      "Research papers & open-source releases",
      "Optional academic abstracts & GitHub releases matched automatically to your interests.",
      resOn,
      (on) => {{ state.providers.research.enabled = on; renderAll(); scheduleValidate(); }}
    );
    if (resOn) {{
      const rBody = el("div", {{ class: "toggle-body" }});
      const rSet = new Set(state.providers.research.sources || []);
      const rPills = el("div", {{ class: "pills" }});
      for (const s of schema.research_sources) {{
        const on = rSet.has(s.id);
        rPills.appendChild(el("button", {{
          type: "button",
          class: "pill" + (on ? " selected" : ""),
          text: (on ? "✓ " : "+ ") + s.label,
          onclick: () => {{
            if (on && rSet.size > 1) rSet.delete(s.id);
            else rSet.add(s.id);
            state.providers.research.sources = [...rSet];
            renderAll();
            scheduleValidate();
          }},
        }}));
      }}
      rBody.append(
        rPills,
        el("div", {{ style: "max-width:220px;margin-top:12px;" }},
          makeNum("Recency window (days)", state.providers.research.window_days || 14, 1, 90, (v) => {{ state.providers.research.window_days = v; }})
        )
      );
      resPanel.appendChild(rBody);
    }}
    root.appendChild(resPanel);
  }}

  function renderStep5(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "Step 5 of 5" }}),
      el("h2", {{ class: "step-title", text: "Cover style, Kobo sync & save" }}),
      el("p", {{ class: "step-lead", text: "Pick how your morning edition looks on e-ink, then save your configuration." }})
    );

    const coverBlock = el("div", {{ class: "block" }},
      el("div", {{ class: "block-head" }},
        el("h3", {{ class: "block-title", text: "Cover design" }}),
        el("span", {{ class: "block-note", text: "Designed for crisp 300 PPI e-ink" }})
      )
    );
    const cGrid = el("div", {{ class: "cards-3" }});
    const coverDefs = [
      {{ id: "aperture", name: "Aperture", desc: "Matte black contours + crisp white band" }},
      {{ id: "broadsheet", name: "Broadsheet", desc: "Classic monochrome newspaper masthead" }},
      {{ id: "none", name: "Text only", desc: "Simple centered typography, smallest file" }},
    ];
    for (const c of coverDefs) {{
      const selected = (state.edition.cover_style || "aperture") === c.id;
      const thumb = el("div", {{ class: "cover-thumb " + (c.id === "none" ? "minimal" : c.id) }});
      if (c.id === "aperture") {{
        thumb.append(
          el("div", {{ class: "top" }}, makeTopoSvg(), el("span", {{ text: state.edition.title || "agu" }})),
          el("div", {{ class: "obi" }}, el("span", {{ text: "Morning" }}), el("strong", {{ text: state.edition.target_minutes + "m" }}))
        );
      }} else if (c.id === "broadsheet") {{
        thumb.append(
          el("div", {{ class: "mast", text: state.edition.title || "agu" }}),
          el("div", {{ class: "lines" }}, el("span"), el("span"), el("span"))
        );
      }} else {{
        thumb.append(
          el("div", {{ class: "mast", text: state.edition.title || "agu" }}),
          el("div", {{ class: "date", text: "Morning Edition" }})
        );
      }}
      cGrid.appendChild(el("button", {{
        type: "button",
        class: "choice-card" + (selected ? " selected" : ""),
        onclick: () => {{ state.edition.cover_style = c.id; renderAll(); scheduleValidate(); }},
      }}, thumb, el("strong", {{ text: c.name }}), el("span", {{ class: "desc", text: c.desc }})));
    }}
    coverBlock.append(
      cGrid,
      el("div", {{ style: "margin-top:10px;" }},
        makeCheck("Embed selected article photos", Boolean(state.edition.fetch_images), (v) => {{ state.edition.fetch_images = v; }}),
        makeCheck("Convert photos to e-ink grayscale", Boolean(state.edition.grayscale_images), (v) => {{ state.edition.grayscale_images = v; }})
      )
    );
    root.appendChild(coverBlock);

    const koboOn = Boolean(state.kobo.enabled);
    const koboPanel = makeTogglePanel(
      "Auto-publish to wireless Kobo Sync",
      "Automatically deliver each built edition to your Kobo shelf and rotate old unpinned issues.",
      koboOn,
      (on) => {{ state.kobo.enabled = on; renderAll(); scheduleValidate(); }}
    );
    if (koboOn) {{
      koboPanel.appendChild(el("div", {{ class: "toggle-body row-2" }},
        makeText("Kobo store folder", state.kobo.state_dir || "var/kobo", "var/kobo", (v) => {{ state.kobo.state_dir = v; }}),
        makeNum("Keep latest unpinned issues", state.kobo.keep_latest || 14, 1, 365, (v) => {{ state.kobo.keep_latest = v; }}, "Saved collections are never pruned")
      ));
    }}
    root.appendChild(koboPanel);

    const actionRow = el("div", {{ style: "display:flex;flex-wrap:wrap;gap:10px;margin-top:18px;" }},
      el("button", {{
        type: "button",
        class: "btn primary",
        text: "Save to " + boot.target_name,
        disabled: !isConfigValid,
        onclick: doSave,
      }}),
      el("button", {{
        type: "button",
        class: "btn",
        text: "Download .toml copy",
        disabled: !lastValidToml,
        onclick: () => {{
          if (!lastValidToml) return;
          const blob = new Blob([lastValidToml], {{ type: "application/toml;charset=utf-8" }});
          const a = document.createElement("a");
          a.href = URL.createObjectURL(blob);
          a.download = boot.target_name || "agu.toml";
          a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        }},
      }}),
      el("button", {{
        type: "button",
        class: "btn ghost",
        text: "Stop setup server",
        onclick: async () => {{
          await postJson("/api/shutdown", {{}});
          $("status-box").className = "status-box ok";
          $("status-box").textContent = "Local setup server stopped. You can close this tab.";
        }},
      }})
    );
    root.appendChild(actionRow);

    if (savedResult) {{
      const card = el("div", {{ class: "saved-card" }},
        el("strong", {{ text: "Saved! Your configuration is ready." }}),
        el("div", {{ style: "margin-top:4px;font-size:0.82rem;", text: savedResult.path + (savedResult.backup ? " (previous copy backed up)" : "") }})
      );
      for (const cmd of [
        "agu doctor --config " + savedResult.path,
        "agu build --config " + savedResult.path,
      ]) {{
        const copyBtn = el("button", {{
          type: "button",
          class: "btn sm",
          text: "Copy",
          onclick: async () => {{
            try {{
              await navigator.clipboard.writeText(cmd);
              copyBtn.textContent = "Copied";
              setTimeout(() => {{ copyBtn.textContent = "Copy"; }}, 1400);
            }} catch (_) {{}}
          }},
        }});
        card.appendChild(el("div", {{ class: "cmd-row" }}, el("code", {{ text: cmd }}), copyBtn));
      }}
      root.appendChild(card);
    }}
  }}

  function makeTopicTile(label, weight, onChange) {{
    const cls = weight === 3 ? "topic-tile core" : (weight > 0 ? "topic-tile on" : "topic-tile");
    return el("div", {{ class: cls }},
      el("button", {{
        type: "button",
        class: "topic-main",
        onclick: () => onChange(weight > 0 ? 0 : 2),
      }},
        el("span", {{ class: "topic-dot", text: weight === 3 ? "★" : (weight > 0 ? "✓" : "") }}),
        label
      ),
      el("button", {{
        type: "button",
        class: "star-btn" + (weight === 3 ? " starred" : ""),
        text: weight === 3 ? "★ Core" : "☆ Core",
        title: "Prioritize this topic at the top of your edition",
        onclick: () => onChange(weight === 3 ? 2 : 3),
      }})
    );
  }}

  function makeTogglePanel(title, desc, checked, onChange) {{
    const panel = el("div", {{ class: "toggle-panel" + (checked ? " active" : "") }});
    const inp = el("input", {{ type: "checkbox", checked }});
    inp.addEventListener("change", () => onChange(inp.checked));
    panel.appendChild(el("label", {{ class: "toggle-row" }},
      el("div", null, el("strong", {{ text: title }}), el("span", {{ text: desc }})),
      el("span", {{ class: "switch" }}, inp, el("span", {{ class: "track" }}))
    ));
    return panel;
  }}

  function makeText(label, value, placeholder, onChange, hint) {{
    const inp = el("input", {{ type: "text", value: value || "", placeholder: placeholder || "" }});
    inp.addEventListener("input", () => {{ onChange(inp.value); renderPreview(); scheduleValidate(); }});
    return el("label", {{ class: "field" }}, label, hint ? el("span", {{ class: "sub", text: hint }}) : null, inp);
  }}

  function makeNum(label, value, min, max, onChange, hint) {{
    const inp = el("input", {{ type: "number", value: String(value), min: String(min), max: String(max) }});
    inp.addEventListener("input", () => {{ onChange(Number(inp.value)); renderPreview(); scheduleValidate(); }});
    return el("label", {{ class: "field" }}, label, hint ? el("span", {{ class: "sub", text: hint }}) : null, inp);
  }}

  function makeCheck(label, checked, onChange) {{
    const inp = el("input", {{ type: "checkbox", checked }});
    inp.addEventListener("change", () => {{ onChange(inp.checked); renderPreview(); scheduleValidate(); }});
    return el("label", {{ class: "check-line" }}, inp, label);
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
    validateTimer = setTimeout(runValidate, 160);
  }}

  async function runValidate() {{
    const res = await postJson("/api/validate", state);
    if (res.ok) {{
      isConfigValid = true;
      validationError = "";
      lastValidToml = res.toml;
      $("toml-preview").textContent = res.toml;
    }} else {{
      isConfigValid = false;
      validationError = res.error || "Check your settings.";
      if (res.toml) $("toml-preview").textContent = res.toml;
    }}
    renderNav();
    renderPreview();
  }}

  async function doSave() {{
    const res = await postJson("/api/save", state);
    if (!res.ok) {{
      isConfigValid = false;
      validationError = res.error || "Save failed.";
      renderPreview();
      return;
    }}
    savedResult = res;
    isConfigValid = true;
    lastValidToml = res.toml;
    $("toml-preview").textContent = res.toml;
    renderAll();
  }}

  function renderStep() {{
    const body = $("step-body");
    body.textContent = "";
    if (currentStep === 0) renderStep1(body);
    else if (currentStep === 1) renderStep2(body);
    else if (currentStep === 2) renderStep3(body);
    else if (currentStep === 3) renderStep4(body);
    else renderStep5(body);
  }}

  function renderAll() {{
    renderStep();
    renderNav();
    renderPreview();
  }}

  $("prev-btn").addEventListener("click", () => {{
    if (currentStep > 0) {{ currentStep--; renderAll(); window.scrollTo({{ top: 0, behavior: "smooth" }}); }}
  }});
  $("next-btn").addEventListener("click", () => {{
    if (currentStep < STEPS.length - 1) {{
      currentStep++;
      renderAll();
      window.scrollTo({{ top: 0, behavior: "smooth" }});
    }} else {{
      doSave();
    }}
  }});

  renderAll();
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
    """Launch the localhost Setup Studio, open browser, and serve until stopped."""
    server, url, _ = make_setup_server(config_path, host=host, port=port, fresh=fresh)
    mode = "fresh from-zero mode" if fresh else "setup mode"
    print(f"agu setup studio ({mode}) listening at {url} (loopback only; Ctrl-C or Stop setup server to exit)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
