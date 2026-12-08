"""Local-only Swiss-functionalist setup studio (`agu setup` / `agu init --web`) for agu.toml.

Binds strictly to loopback (127.0.0.1 / localhost), requires a per-session CSRF token
and same-origin header on every POST, validates every rendered configuration through
``load_agu_config`` before saving, and performs atomic file replacement with backup.
Zero cloud services, zero external assets, zero hardcoded personal profiles.
"""
from __future__ import annotations

import base64
from datetime import date
from functools import lru_cache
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
from urllib.parse import parse_qs, urlsplit
import webbrowser

from .cover import CoverInfo, render_cover_png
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
    ("world_affairs", "World Affairs"),
    ("science", "Science"),
    ("culture_arts", "Culture & Arts"),
    ("business_economy", "Economics & Business"),
    ("health_medicine", "Health & Medicine"),
    ("environment_climate", "Climate & Environment"),
    ("education", "Education"),
    ("philosophy", "Philosophy"),
    ("technology", "Technology"),
    ("architecture", "Architecture & Design"),
)

SPECIFIC_INTEREST_GROUPS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    ("Culture, Design & Ideas", (
        ("architecture", "Architecture"),
        ("design", "Industrial Design"),
        ("craftsmanship", "Craftsmanship"),
        ("philosophy", "Philosophy"),
        ("psychology", "Psychology"),
        ("cognitive_science", "Cognitive Science"),
        ("religious_philosophy", "Philosophy of Religion"),
        ("mindfulness", "Contemplative Practice"),
    )),
    ("Science, Health & Learning", (
        ("unusual_science", "Unusual Science"),
        ("neuroscience", "Neuroscience"),
        ("biomedical", "Medicine & Biology"),
        ("bioinformatics", "Bioinformatics"),
        ("biomechanics", "Biomechanics"),
        ("pedagogy", "Teaching & Pedagogy"),
    )),
    ("Technology & Computing", (
        ("artificial_intelligence", "AI & Models"),
        ("open_source", "Open Source"),
        ("software_projects", "Software Craft"),
        ("interfaces", "Human Interfaces"),
        ("semiconductors", "Semiconductors"),
    )),
    ("Engineering & Making", (
        ("robotics", "Robotics"),
        ("biorobotics", "Biorobotics"),
        ("mechatronics", "Mechatronics"),
        ("prosthetics", "Prosthetics"),
        ("physical_computing", "Physical Computing"),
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
        "id": "bbc-world",
        "name": "BBC World",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "language": "en",
        "section": "World",
        "topics": ["world_affairs"],
        "priority": 2,
        "extract_linked_pages": False,
        "trusted_image_hosts": [],
        "blurb": "International reporting",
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
        "blurb": "Mathematics, physics, and biology",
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
        "blurb": "Books, film, music, and exhibitions",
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
        "blurb": "Long-form philosophy, history, and society",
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
        "blurb": "Free software and Linux journalism",
    },
)

LOCAL_USEFUL_CATEGORIES: tuple[str, ...] = tuple(_LOCAL_USEFUL_CATEGORY_TERMS.keys())
RESEARCH_SOURCES: tuple[tuple[str, str], ...] = (
    ("openalex", "OpenAlex (all fields)"),
    ("pubmed", "PubMed (medicine)"),
    ("eric", "ERIC (education)"),
    ("plos", "PLOS (science)"),
    ("arxiv", "arXiv (physics & CS)"),
    ("github", "GitHub (software releases)"),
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


@lru_cache(maxsize=24)
def _cached_preview_cover_png(
    style: str,
    title: str,
    reading_minutes: int,
    langs_key: str,
    issue_date: str,
) -> bytes:
    """Render an authentic 3:4 portrait PNG cover directly via cover.py."""
    clean_style = "broadsheet" if style == "broadsheet" else "aperture"
    clean_title = (title or "agu").strip()[:40] or "agu"
    langs = tuple(code for code in langs_key.split(",") if code) or ("en",)
    info = CoverInfo(
        issue_date=issue_date,
        title=clean_title,
        reading_minutes=max(1, min(120, reading_minutes)),
        story_count=max(4, min(14, round(reading_minutes * 0.8))),
        languages=langs,
        lead_headline="Morning Edition",
        sections=(("World", 4), ("Science", 4), ("Culture", 3)),
    )
    return render_cover_png(info, 440, 594, style=clean_style)


def _initial_cover_data_uris(title: str, reading_minutes: int, languages: list[str]) -> dict[str, str]:
    today = date.today().isoformat()
    langs_key = ",".join(languages[:3]) if languages else "en"
    out: dict[str, str] = {}
    for style in ("aperture", "broadsheet"):
        raw = _cached_preview_cover_png(style, title, reading_minutes, langs_key, today)
        out[style] = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    return out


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
<title>agu — Setup</title>
<style>
:root {{
  --bg: #ffffff;
  --surface: #f7f7f7;
  --surface-hover: #efefef;
  --ink: #0a0a0a;
  --ink-2: #525252;
  --muted: #8a8a8a;
  --rule: #e5e5e5;
  --rule-strong: #c4c4c4;
  --ok-ink: #166534;
  --ok-bg: #f0fdf4;
  --ok-rule: #bbf7d0;
  --err-ink: #b91c1c;
  --err-bg: #fef2f2;
  --err-rule: #fecaca;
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
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
  font-feature-settings: "cv02", "cv03", "cv04", "cv11";
}}
header.topbar {{
  background: var(--bg);
  border-bottom: 1px solid var(--ink);
  position: sticky;
  top: 0;
  z-index: 20;
}}
.topbar-inner {{
  max-width: 1120px;
  margin: 0 auto;
  padding: 0 24px;
  min-height: 56px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}}
.brand-wrap {{
  display: flex;
  align-items: baseline;
  gap: 12px;
  padding: 12px 0;
}}
.brand {{
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.04em;
  margin: 0;
  line-height: 1;
}}
.mode-tag {{
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}}
nav.steps {{
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  align-self: stretch;
}}
nav.steps button {{
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--muted);
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  padding: 16px 14px 14px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: color 0.12s, border-color 0.12s;
}}
nav.steps button:hover {{ color: var(--ink); }}
nav.steps button.active {{
  color: var(--ink);
  font-weight: 600;
  border-bottom-color: var(--ink);
}}
nav.steps button .num {{
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  opacity: 0.7;
}}
nav.steps button.done:not(.active) {{ color: var(--ink-2); }}

main.shell {{
  max-width: 1120px;
  margin: 0 auto;
  padding: 36px 24px 64px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 292px;
  gap: 56px;
  align-items: start;
}}
@media (max-width: 880px) {{
  main.shell {{ grid-template-columns: 1fr; gap: 36px; padding: 24px 16px 48px; }}
}}

.wizard-col {{ min-width: 0; }}
.step-kicker {{
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  margin: 0 0 8px;
}}
.step-title {{
  font-size: 28px;
  font-weight: 600;
  letter-spacing: -0.03em;
  line-height: 1.15;
  margin: 0 0 28px;
}}
.block {{
  padding-top: 22px;
  margin-top: 22px;
  border-top: 1px solid var(--rule);
}}
.block.first {{
  padding-top: 0;
  margin-top: 0;
  border-top: none;
}}
.block-title {{
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--ink-2);
  margin: 0 0 12px;
}}

/* Structural grids */
.grid-3 {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}}
.grid-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}}
.row-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  align-items: end;
}}
.row-3 {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  align-items: end;
}}
@media (max-width: 600px) {{
  .grid-3, .grid-2, .row-2, .row-3 {{ grid-template-columns: 1fr; }}
}}

/* Choice cards — sharp Swiss blocks */
.choice-card {{
  border: 1px solid var(--rule-strong);
  border-radius: 2px;
  background: var(--bg);
  padding: 14px;
  text-align: left;
  cursor: pointer;
  font: inherit;
  color: var(--ink);
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: background 0.1s, border-color 0.1s;
}}
.choice-card:hover {{
  background: var(--surface);
  border-color: var(--ink);
}}
.choice-card.selected {{
  background: var(--ink);
  border-color: var(--ink);
  color: var(--bg);
}}
.choice-card strong {{
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
}}
.choice-card .meta {{
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  opacity: 0.85;
}}
.choice-card .desc {{
  font-size: 12px;
  color: var(--ink-2);
  line-height: 1.4;
}}
.choice-card.selected .desc {{ color: #d4d4d4; }}

/* Compact square chips */
.chips {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}}
.chip {{
  border: 1px solid var(--rule-strong);
  border-radius: 2px;
  background: var(--bg);
  color: var(--ink);
  padding: 6px 11px;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: background 0.1s, border-color 0.1s;
}}
.chip:hover {{ border-color: var(--ink); background: var(--surface); }}
.chip.selected {{
  background: var(--ink);
  border-color: var(--ink);
  color: var(--bg);
}}
.chip.core {{
  background: var(--ink);
  border-color: var(--ink);
  color: var(--bg);
  font-weight: 600;
}}

/* Topic tiles — monochrome functionalist */
.topic-grid {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}}
@media (max-width: 600px) {{
  .topic-grid {{ grid-template-columns: 1fr; }}
}}
.topic-tile {{
  border: 1px solid var(--rule);
  border-radius: 2px;
  display: flex;
  align-items: stretch;
  background: var(--bg);
  transition: border-color 0.1s, background 0.1s;
}}
.topic-tile:hover {{ border-color: var(--rule-strong); }}
.topic-tile.on {{
  border-color: var(--ink);
  background: var(--surface);
}}
.topic-tile.core {{
  border-color: var(--ink);
  background: var(--ink);
  color: var(--bg);
}}
.topic-main {{
  border: none;
  background: transparent;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  color: inherit;
  text-align: left;
  cursor: pointer;
  flex: 1;
  padding: 9px 11px;
  display: flex;
  align-items: center;
  gap: 8px;
}}
.topic-mark {{
  width: 14px;
  height: 14px;
  border: 1px solid var(--rule-strong);
  border-radius: 1px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  flex-shrink: 0;
}}
.topic-tile.on .topic-mark {{
  background: var(--ink);
  border-color: var(--ink);
  color: var(--bg);
}}
.topic-tile.core .topic-mark {{
  background: var(--bg);
  border-color: var(--bg);
  color: var(--ink);
}}
.core-btn {{
  border: none;
  border-left: 1px solid var(--rule);
  background: transparent;
  color: var(--muted);
  padding: 0 10px;
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  cursor: pointer;
}}
.core-btn:hover {{ color: var(--ink); background: var(--surface-hover); }}
.topic-tile.on .core-btn {{ border-left-color: var(--rule-strong); color: var(--ink-2); }}
.topic-tile.core .core-btn {{
  border-left-color: #333333;
  color: var(--bg);
  background: transparent;
}}
.topic-tile.core .core-btn:hover {{ background: #222222; }}

/* Inputs */
label.field {{
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink);
}}
label.field span.sub {{
  font-weight: 400;
  color: var(--muted);
  font-size: 11px;
  margin-top: -4px;
}}
input[type="text"], input[type="number"], input[type="url"], select {{
  font: inherit;
  font-size: 13px;
  font-weight: 400;
  padding: 9px 10px;
  border: 1px solid var(--rule-strong);
  border-radius: 2px;
  background: var(--bg);
  color: var(--ink);
  width: 100%;
}}
input:focus, select:focus {{
  outline: 1.5px solid var(--ink);
  outline-offset: -1px;
  border-color: var(--ink);
}}
.inline-bar {{
  display: flex;
  gap: 8px;
  margin-top: 10px;
}}
.inline-bar input {{ flex: 1; }}

/* Switches & source panels */
.panel {{
  border: 1px solid var(--rule);
  border-radius: 2px;
  padding: 16px;
  margin-bottom: 12px;
  background: var(--bg);
}}
.panel.active {{
  border-color: var(--ink);
}}
.toggle-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  cursor: pointer;
}}
.toggle-row strong {{ display: block; font-size: 14px; font-weight: 600; }}
.toggle-row span {{ display: block; font-size: 12px; color: var(--ink-2); margin-top: 2px; }}
.switch {{
  position: relative;
  width: 38px;
  height: 20px;
  flex-shrink: 0;
}}
.switch input {{ opacity: 0; width: 0; height: 0; position: absolute; }}
.switch .track {{
  position: absolute;
  inset: 0;
  border-radius: 2px;
  background: #d4d4d4;
  transition: background 0.12s;
}}
.switch .track::after {{
  content: "";
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 1px;
  background: #fff;
  transition: transform 0.12s;
}}
.switch input:checked + .track {{ background: var(--ink); }}
.switch input:checked + .track::after {{ transform: translateX(18px); }}
.panel-body {{
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--rule);
}}

/* Feed rows */
.feed-item {{
  border-top: 1px solid var(--rule);
  padding: 10px 0;
}}
.feed-item:last-of-type {{ border-bottom: 1px solid var(--rule); }}
.feed-summary {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}}
.feed-info strong {{ font-size: 13px; display: block; font-weight: 600; }}
.feed-info small {{ color: var(--muted); font-size: 12px; word-break: break-all; }}
.feed-actions {{ display: flex; gap: 6px; flex-shrink: 0; }}
.feed-details {{ margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--rule); }}

/* Cover selection cards (true 3:4 portrait thumbnails!) */
.cover-card {{
  border: 1px solid var(--rule-strong);
  border-radius: 2px;
  background: var(--bg);
  padding: 10px;
  text-align: left;
  cursor: pointer;
  font: inherit;
  color: var(--ink);
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.cover-card:hover {{ border-color: var(--ink); background: var(--surface); }}
.cover-card.selected {{
  border-color: var(--ink);
  box-shadow: inset 0 0 0 1px var(--ink);
  background: var(--surface);
}}
.cover-box {{
  width: 100%;
  aspect-ratio: 3 / 4;
  border: 1px solid var(--rule);
  background: #ffffff;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}}
.cover-box img {{
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}}
.cover-box.text-only {{
  padding: 16px 12px;
  text-align: center;
  justify-content: space-between;
}}
.cover-box.text-only .t-top {{
  width: 100%;
  border-top: 1px solid var(--ink);
  padding-top: 8px;
  font-size: 9px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}}
.cover-box.text-only .t-name {{
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.03em;
}}
.cover-box.text-only .t-bot {{
  width: 100%;
  border-top: 1px solid var(--rule);
  padding-top: 8px;
  font-size: 10px;
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
}}
.cover-card strong {{ font-size: 13px; font-weight: 600; }}
.cover-card span.desc {{ font-size: 12px; color: var(--ink-2); }}

/* Buttons & Footer */
.btn {{
  border: 1px solid var(--ink);
  border-radius: 2px;
  background: var(--bg);
  color: var(--ink);
  padding: 8px 14px;
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  white-space: nowrap;
  transition: background 0.1s, color 0.1s;
}}
.btn:hover:not(:disabled) {{ background: var(--surface-hover); }}
.btn.primary {{
  background: var(--ink);
  color: var(--bg);
  font-weight: 600;
}}
.btn.primary:hover:not(:disabled) {{ background: #262626; }}
.btn.ghost {{
  border-color: var(--rule-strong);
  color: var(--ink-2);
}}
.btn.ghost:hover:not(:disabled) {{ border-color: var(--ink); color: var(--ink); }}
.btn.sm {{ padding: 5px 10px; font-size: 12px; }}
.btn:disabled {{ opacity: 0.35; cursor: not-allowed; }}

.step-footer {{
  margin-top: 32px;
  padding-top: 18px;
  border-top: 1px solid var(--ink);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}}

/* Right-hand Swiss Edition Specification + Real Cover */
.preview-pane {{
  position: sticky;
  top: 80px;
}}
.cover-stage {{
  width: 100%;
  aspect-ratio: 440 / 594;
  border: 1px solid var(--ink);
  background: #ffffff;
  overflow: hidden;
  margin-bottom: 18px;
  display: flex;
  flex-direction: column;
}}
.cover-stage img {{
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}}
.cover-stage.text-only {{
  padding: 24px 20px;
  justify-content: space-between;
  text-align: center;
}}
.cover-stage.text-only .t-top {{
  border-top: 1px solid var(--ink);
  padding-top: 10px;
  font-size: 10px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
}}
.cover-stage.text-only .t-name {{
  font-size: 34px;
  font-weight: 700;
  letter-spacing: -0.04em;
}}
.cover-stage.text-only .t-bot {{
  border-top: 1px solid var(--rule);
  padding-top: 10px;
  font-size: 12px;
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
}}

.spec-list {{
  margin: 0;
  padding: 0;
  list-style: none;
  border-top: 1px solid var(--ink);
  font-size: 12px;
}}
.spec-list li {{
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px solid var(--rule);
}}
.spec-list .k {{
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
  font-size: 11px;
  flex-shrink: 0;
}}
.spec-list .v {{
  color: var(--ink);
  font-weight: 500;
  text-align: right;
  font-variant-numeric: tabular-nums;
}}

.status-box {{
  margin-top: 14px;
  padding: 9px 11px;
  border-radius: 2px;
  font-size: 12px;
  border: 1px solid var(--rule);
  background: var(--surface);
  color: var(--ink-2);
}}
.status-box.ok {{ background: var(--ok-bg); border-color: var(--ok-rule); color: var(--ok-ink); }}
.status-box.err {{ background: var(--err-bg); border-color: var(--err-rule); color: var(--err-ink); }}

details.drawer {{
  margin-top: 14px;
  border-top: 1px solid var(--rule);
  padding-top: 10px;
}}
details.drawer summary, details.subtle-details summary {{
  cursor: pointer;
  font-size: 12px;
  color: var(--muted);
  user-select: none;
}}
details.subtle-details {{ margin-top: 12px; }}
details.drawer pre {{
  margin: 10px 0 0;
  padding: 10px;
  background: #0a0a0a;
  color: #f5f5f5;
  font-family: var(--mono);
  font-size: 11px;
  line-height: 1.45;
  max-height: 260px;
  overflow: auto;
  white-space: pre;
}}
.saved-card {{
  margin-top: 18px;
  padding: 16px;
  border: 1px solid var(--ok-rule);
  background: var(--ok-bg);
  color: var(--ok-ink);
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
  background: #ffffff;
  color: var(--ink);
  border: 1px solid var(--ok-rule);
  padding: 6px 8px;
  overflow-x: auto;
}}
.group-sub {{
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
  margin: 16px 0 8px;
}}
.check-line {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  cursor: pointer;
  margin-right: 18px;
  margin-top: 10px;
}}
input[type="checkbox"] {{
  accent-color: var(--ink);
}}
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
  <section class="wizard-col" aria-live="polite">
    <div id="step-body"></div>
    <div class="step-footer">
      <button type="button" class="btn ghost" id="prev-btn">← Back</button>
      <button type="button" class="btn primary" id="next-btn">Continue →</button>
    </div>
  </section>

  <aside class="preview-pane">
    <div class="cover-stage" id="cover-stage"></div>
    <ul class="spec-list" id="summary-list"></ul>
    <div class="status-box" id="status-box">Ready.</div>
    <details class="drawer">
      <summary>Inspect agu.toml</summary>
      <pre id="toml-preview"></pre>
    </details>
  </aside>
</main>

<script type="application/json" id="agu-bootstrap">{bootstrap_json}</script>
<script>
(() => {{
  const boot = JSON.parse(document.getElementById("agu-bootstrap").textContent);
  const csrf = boot.csrf;
  const schema = boot.schema;
  const state = boot.state;
  const initialCovers = boot.covers || {{}};
  let currentStep = Number(boot.initial_step || 0);
  let lastValidToml = "";
  let isConfigValid = false;
  let validationError = "";
  let savedResult = null;
  let validateTimer = null;
  let coverTimer = null;
  let liveCoverKey = "";
  const expandedFeeds = new Set();

  const STEPS = [
    {{ id: "rhythm", label: "Rhythm" }},
    {{ id: "interests", label: "Interests" }},
    {{ id: "local", label: "Local" }},
    {{ id: "sources", label: "Sources" }},
    {{ id: "finish", label: "Finish" }},
  ];

  const PACE_PRESETS = [
    {{ name: "Brief", range: "6–9 min", desc: "Quick scan", min: 6, target: 8, max: 9 }},
    {{ name: "Classic", range: "8–14 min", desc: "Balanced morning paper", min: 8, target: 11, max: 14 }},
    {{ name: "Unrushed", range: "12–20 min", desc: "Deeper read", min: 12, target: 16, max: 20 }},
  ];

  const LOCAL_MODES = [
    {{ policy: "none", appetite: 0, title: "Off", desc: "Topics & feeds only" }},
    {{ policy: "utility_only", appetite: 2, title: "Practical & civic", desc: "Transit, power, schools, public events" }},
    {{ policy: "ordinary", appetite: 3, title: "Full local", desc: "Everyday local journalism + civic info" }},
    {{ policy: "exception_only", appetite: 1, title: "Major only", desc: "Quiet unless something major happens" }},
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
    ? "Fresh · " + boot.target_name
    : (boot.exists ? "Editing · " + boot.target_name : boot.target_name);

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

  function coverUrl(style) {{
    const t = encodeURIComponent((state.edition.title || "agu").trim() || "agu");
    const m = encodeURIComponent(String(state.edition.target_minutes || 11));
    const l = encodeURIComponent((state.edition.languages || ["en"]).slice(0, 3).join(","));
    return "/api/cover-preview.png?style=" + encodeURIComponent(style) + "&title=" + t + "&mins=" + m + "&langs=" + l;
  }}

  function coverSrcFor(style) {{
    const isInitial = ((state.edition.title || "agu").trim() === (boot.initial_title || "agu"))
      && Number(state.edition.target_minutes) === Number(boot.initial_minutes || 11)
      && (state.edition.languages || ["en"]).slice(0, 3).join(",") === (boot.initial_langs || "en");
    if (isInitial && initialCovers[style]) return initialCovers[style];
    return coverUrl(style);
  }}

  function renderNav() {{
    const nav = $("step-nav");
    nav.textContent = "";
    STEPS.forEach((step, idx) => {{
      const cls = idx === currentStep ? "active" : (idx < currentStep ? "done" : "");
      nav.appendChild(el("button", {{
        type: "button",
        class: cls,
        onclick: () => {{ currentStep = idx; renderAll(); window.scrollTo({{ top: 0, behavior: "smooth" }}); }},
      }},
        el("span", {{ class: "num", text: "0" + (idx + 1) }}),
        step.label
      ));
    }});

    $("prev-btn").style.visibility = currentStep === 0 ? "hidden" : "visible";
    const nextBtn = $("next-btn");
    if (currentStep === STEPS.length - 1) {{
      nextBtn.textContent = savedResult ? "Save again" : "Save " + boot.target_name;
      nextBtn.disabled = !isConfigValid;
    }} else {{
      nextBtn.textContent = "Continue →";
      nextBtn.disabled = false;
    }}
  }}

  function renderCoverStage() {{
    const stage = $("cover-stage");
    const style = state.edition.cover_style || "aperture";
    const title = (state.edition.title || "agu").trim() || "agu";
    const mins = "~" + state.edition.target_minutes + " min";
    const key = style + "|" + title + "|" + state.edition.target_minutes + "|" + (state.edition.languages || []).join(",");
    if (key === liveCoverKey && stage.childNodes.length) return;
    liveCoverKey = key;

    stage.textContent = "";
    if (style === "none") {{
      stage.className = "cover-stage text-only";
      const todayStr = new Date().toLocaleDateString("en-GB", {{ day: "numeric", month: "long", year: "numeric" }});
      stage.append(
        el("div", {{ class: "t-top", text: "Morning Edition" }}),
        el("div", {{ class: "t-name", text: title }}),
        el("div", {{ class: "t-bot", text: todayStr + " · " + mins }})
      );
      return;
    }}
    stage.className = "cover-stage";
    const img = el("img", {{ alt: style + " cover preview" }});
    img.src = coverSrcFor(style);
    img.onerror = () => {{ if (initialCovers[style]) img.src = initialCovers[style]; }};
    stage.appendChild(img);
  }}

  function renderPreview() {{
    clearTimeout(coverTimer);
    coverTimer = setTimeout(renderCoverStage, 120);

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
      ? allInterests.slice(0, 3).map(([k]) => prettyTopic(k)).join(", ")
        + (allInterests.length > 3 ? " +" + (allInterests.length - 3) : "")
      : "None yet";

    const srcParts = [];
    const feedN = state.feeds.filter((f) => (f.url || "").trim()).length;
    if (feedN) srcParts.push(feedN + " feed" + (feedN === 1 ? "" : "s"));
    if (state.providers.kagi.enabled) srcParts.push("Kagi");
    if (state.providers.research.enabled) srcParts.push("Research");
    const srcText = srcParts.length ? srcParts.join(" · ") : "None yet";

    const rows = [
      ["Pace", state.edition.minimum_minutes + "–" + state.edition.maximum_minutes + " min"],
      ["Languages", langs],
      ["Topics", topicText],
      ["Local", loc],
      ["Sources", srcText],
      ["Kobo", state.kobo.enabled ? "Auto · keep " + state.kobo.keep_latest : "Manual"],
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
      box.textContent = "Valid configuration — ready to save.";
    }} else if (activeSourceCount() === 0 && currentStep < 3) {{
      box.className = "status-box";
      box.textContent = "Add at least one source on Step 04 to finish.";
    }} else {{
      box.className = "status-box err";
      box.textContent = validationError || "Add at least one source on Step 04.";
    }}
  }}

  function renderStep1(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "01 / 05" }}),
      el("h2", {{ class: "step-title", text: "Reading rhythm" }})
    );

    const paceBlock = el("div", {{ class: "block first" }}, el("h3", {{ class: "block-title", text: "Length" }}));
    const grid = el("div", {{ class: "grid-3" }});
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
    paceBlock.appendChild(el("details", {{ class: "subtle-details" }},
      el("summary", {{ text: "Custom minutes & lookback" }}),
      el("div", {{ class: "row-3", style: "margin-top:12px;" }},
        makeNum("Minimum (min)", state.edition.minimum_minutes, 1, 120, (v) => {{ state.edition.minimum_minutes = v; }}),
        makeNum("Target (min)", state.edition.target_minutes, 1, 120, (v) => {{ state.edition.target_minutes = v; }}),
        makeNum("Maximum (min)", state.edition.maximum_minutes, 1, 120, (v) => {{ state.edition.maximum_minutes = v; }})
      ),
      el("div", {{ class: "row-2", style: "margin-top:12px;" }},
        makeNum("Lookback window (hours)", state.edition.lookback_hours, 6, 720, (v) => {{ state.edition.lookback_hours = v; }}),
        makeNum("Max stories per feed", state.edition.max_per_feed, 1, 25, (v) => {{ state.edition.max_per_feed = v; }})
      )
    ));
    root.appendChild(paceBlock);

    const langBlock = el("div", {{ class: "block" }}, el("h3", {{ class: "block-title", text: "Languages" }}));
    const chips = el("div", {{ class: "chips" }});
    const selectedLangs = new Set(state.edition.languages || ["en"]);
    const allCodes = [...schema.languages.map((l) => l.code)];
    for (const c of selectedLangs) {{ if (!allCodes.includes(c)) allCodes.push(c); }}
    for (const code of allCodes) {{
      const active = selectedLangs.has(code);
      chips.appendChild(el("button", {{
        type: "button",
        class: "chip" + (active ? " selected" : ""),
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
    langBlock.appendChild(chips);
    const langInput = el("input", {{ type: "text", placeholder: "Other language code (e.g. sv, pl, ar, zh-Hans)" }});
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

    root.appendChild(el("div", {{ class: "block row-2" }},
      makeText("Edition title", state.edition.title, "agu", (v) => {{ state.edition.title = v; }}, "Printed on cover & title page"),
      makeText("Timezone", state.edition.timezone, "Europe/Berlin", (v) => {{ state.edition.timezone = v; }}, "Auto-detected from browser")
    ));
  }}

  function renderStep2(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "02 / 05" }}),
      el("h2", {{ class: "step-title", text: "Interests" }})
    );

    const broadBlock = el("div", {{ class: "block first" }}, el("h3", {{ class: "block-title", text: "Broad subjects" }}));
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

    const specBlock = el("div", {{ class: "block" }}, el("h3", {{ class: "block-title", text: "Specific topics" }}));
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

    const customInput = el("input", {{ type: "text", placeholder: "Add any topic (e.g. cinema, jazz, urban transit, astronomy, cooking)" }});
    const addCustom = () => {{
      const clean = customInput.value.trim().toLowerCase().replace(/\\s+/g, "_");
      if (!clean) return;
      state.profile.specific_interests[clean] = 2;
      customInput.value = "";
      renderAll();
      scheduleValidate();
    }};
    customInput.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); addCustom(); }} }});
    specBlock.appendChild(el("div", {{ class: "inline-bar" }}, customInput, el("button", {{ type: "button", class: "btn sm", text: "Add", onclick: addCustom }})));

    for (const grp of schema.specific_groups) {{
      specBlock.appendChild(el("div", {{ class: "group-sub", text: grp.group }}));
      const pRow = el("div", {{ class: "chips" }});
      for (const t of grp.topics) {{
        const w = Number(state.profile.specific_interests[t.key] || 0);
        const cls = w > 0 ? "chip selected" : "chip";
        pRow.appendChild(el("button", {{
          type: "button",
          class: cls,
          onclick: () => {{
            if (w === 0) state.profile.specific_interests[t.key] = 2;
            else delete state.profile.specific_interests[t.key];
            renderAll();
            scheduleValidate();
          }},
        }}, (w === 3 ? "● " : (w > 0 ? "✓ " : "+ ")) + t.label));
      }}
      specBlock.appendChild(pRow);
    }}
    root.appendChild(specBlock);

    const worldBlock = el("div", {{ class: "block" }}, el("h3", {{ class: "block-title", text: "World news" }}));
    const wRow = el("div", {{ class: "chips" }});
    for (const opt of WORLD_LEVELS) {{
      wRow.appendChild(el("button", {{
        type: "button",
        class: "chip" + (state.profile.world_news_appetite === opt.v ? " selected" : ""),
        text: opt.label,
        onclick: () => {{ state.profile.world_news_appetite = opt.v; renderAll(); scheduleValidate(); }},
      }}));
    }}
    worldBlock.appendChild(wRow);
    root.appendChild(worldBlock);

    const exBlock = el("div", {{ class: "block" }}, el("h3", {{ class: "block-title", text: "Exclusions" }}));
    const exSet = new Set(state.profile.exclusions || []);
    const exAll = [...new Set([...schema.exclusions, ...exSet])];
    const exRow = el("div", {{ class: "chips" }});
    for (const term of exAll) {{
      const on = exSet.has(term);
      exRow.appendChild(el("button", {{
        type: "button",
        class: "chip" + (on ? " selected" : ""),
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
    exBlock.appendChild(exRow);
    const exInput = el("input", {{ type: "text", placeholder: "Block another word or phrase" }});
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
      el("p", {{ class: "step-kicker", text: "03 / 05" }}),
      el("h2", {{ class: "step-title", text: "Local news" }})
    );

    const modeBlock = el("div", {{ class: "block first" }});
    const grid = el("div", {{ class: "grid-2" }});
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
        makeText("Nearby regions", (state.profile.nearby_regions || []).join(", "), "e.g. Iberia, Balkans, Kansai", (v) => {{
          state.profile.nearby_regions = v.split(",").map((s) => s.trim()).filter(Boolean);
        }}, "Optional, comma-separated")
      ));

      const catBlock = el("div", {{ class: "block" }}, el("h3", {{ class: "block-title", text: "Local categories" }}));
      const selectedCats = new Set(state.profile.local_information.useful_categories || []);
      const catRow = el("div", {{ class: "chips" }});
      for (const cat of schema.local_useful_categories) {{
        const on = selectedCats.has(cat.key);
        catRow.appendChild(el("button", {{
          type: "button",
          class: "chip" + (on ? " selected" : ""),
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
      catBlock.appendChild(catRow);
      root.appendChild(catBlock);
    }}
  }}

  function renderStep4(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "04 / 05" }}),
      el("h2", {{ class: "step-title", text: "Sources" }})
    );

    const feedPanel = el("div", {{ class: "panel" + (state.feeds.length ? " active" : "") }});
    feedPanel.appendChild(el("h3", {{ class: "block-title", style: "margin-bottom:10px;", text: "Direct websites & RSS feeds" }}));

    const existingUrls = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
    const starterRow = el("div", {{ class: "chips", style: "margin-bottom:14px;" }});
    for (const sf of schema.starter_feeds) {{
      const added = existingUrls.has(sf.url.toLowerCase());
      starterRow.appendChild(el("button", {{
        type: "button",
        class: "chip" + (added ? " selected" : ""),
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
    feedPanel.appendChild(starterRow);

    if (state.feeds.length) {{
      state.feeds.forEach((feed, idx) => {{
        const key = (feed.url || "") + "#" + idx;
        const isOpen = expandedFeeds.has(key);
        const item = el("div", {{ class: "feed-item" }});
        item.appendChild(el("div", {{ class: "feed-summary" }},
          el("div", {{ class: "feed-info" }},
            el("strong", {{ text: feed.name || "Untitled feed" }}),
            el("small", {{ text: (feed.section ? feed.section + " · " : "") + (feed.url || "No URL") }})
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
          item.appendChild(el("div", {{ class: "feed-details" }},
            el("div", {{ class: "row-2" }},
              makeText("Name", feed.name || "", "Publication", (v) => {{ feed.name = v; }}),
              makeText("Feed URL", feed.url || "", "https://example.org/rss.xml", (v) => {{ feed.url = v; }})
            ),
            el("div", {{ class: "row-3", style: "margin-top:10px;" }},
              makeText("Section", feed.section || "", "World, Culture, Local", (v) => {{ feed.section = v; }}),
              makeText("Language", feed.language || "", "en", (v) => {{ feed.language = v; }}),
              makeNum("Priority (0–3)", feed.priority ?? 1, 0, 3, (v) => {{ feed.priority = v; }})
            ),
            makeCheck("Fetch full article page (for teaser-only feeds)", Boolean(feed.extract_linked_pages), (checked) => {{
              feed.extract_linked_pages = checked;
            }})
          ));
        }}
        feedPanel.appendChild(item);
      }});
    }}

    const urlIn = el("input", {{ type: "url", placeholder: "Paste any RSS or Atom URL (https://...)" }});
    const nameIn = el("input", {{ type: "text", placeholder: "Publication name (optional)" }});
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

    feedPanel.append(
      el("div", {{ class: "row-2", style: "margin-top:14px;" }}, urlIn, nameIn),
      el("div", {{ style: "display:flex;gap:8px;margin-top:8px;flex-wrap:wrap;" }},
        el("button", {{ type: "button", class: "btn sm", text: "+ Add feed", onclick: doAddFeed }}),
        el("label", {{ class: "btn sm ghost", style: "cursor:pointer;" }}, "Import OPML", opmlInput)
      )
    );
    root.appendChild(feedPanel);

    const kagiOn = Boolean(state.providers.kagi.enabled);
    const kagiPanel = makeTogglePanel(
      "Kagi News briefs",
      "Curated multi-source daily summaries (optional, noncommercial).",
      kagiOn,
      (on) => {{ state.providers.kagi.enabled = on; renderAll(); scheduleValidate(); }}
    );
    if (kagiOn) {{
      const kBody = el("div", {{ class: "panel-body" }});
      const kSet = new Set(state.providers.kagi.categories || []);
      const kRow = el("div", {{ class: "chips" }});
      for (const c of schema.kagi_categories) {{
        const on = kSet.has(c.id);
        kRow.appendChild(el("button", {{
          type: "button",
          class: "chip" + (on ? " selected" : ""),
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
      const extras = (state.providers.kagi.categories || []).filter((c) => !schema.kagi_categories.some((x) => x.id === c));
      for (const custom of extras) {{
        kRow.appendChild(el("button", {{
          type: "button",
          class: "chip selected",
          text: "× " + custom,
          onclick: () => {{
            state.providers.kagi.categories = state.providers.kagi.categories.filter((x) => x !== custom);
            renderAll();
            scheduleValidate();
          }},
        }}));
      }}
      const extraCat = el("input", {{ type: "text", placeholder: "Other Kagi feed (e.g. kosovo, japan, sports, art)" }});
      const addKCat = () => {{
        const val = extraCat.value.trim().toLowerCase();
        if (!val) return;
        if (!state.providers.kagi.categories.includes(val)) state.providers.kagi.categories.push(val);
        extraCat.value = "";
        renderAll();
        scheduleValidate();
      }};
      extraCat.addEventListener("keydown", (e) => {{ if (e.key === "Enter") {{ e.preventDefault(); addKCat(); }} }});
      kBody.append(kRow, el("div", {{ class: "inline-bar" }}, extraCat, el("button", {{ type: "button", class: "btn sm", text: "Add", onclick: addKCat }})));
      kagiPanel.appendChild(kBody);
    }}
    root.appendChild(kagiPanel);

    const resOn = Boolean(state.providers.research.enabled);
    const resPanel = makeTogglePanel(
      "Research & publications",
      "Academic abstracts and releases matched to your interests.",
      resOn,
      (on) => {{ state.providers.research.enabled = on; renderAll(); scheduleValidate(); }}
    );
    if (resOn) {{
      const rBody = el("div", {{ class: "panel-body" }});
      const rSet = new Set(state.providers.research.sources || []);
      const rRow = el("div", {{ class: "chips" }});
      for (const s of schema.research_sources) {{
        const on = rSet.has(s.id);
        rRow.appendChild(el("button", {{
          type: "button",
          class: "chip" + (on ? " selected" : ""),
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
        rRow,
        el("div", {{ style: "max-width:200px;margin-top:12px;" }},
          makeNum("Recency window (days)", state.providers.research.window_days || 14, 1, 90, (v) => {{ state.providers.research.window_days = v; }})
        )
      );
      resPanel.appendChild(rBody);
    }}
    root.appendChild(resPanel);
  }}

  function renderStep5(root) {{
    root.append(
      el("p", {{ class: "step-kicker", text: "05 / 05" }}),
      el("h2", {{ class: "step-title", text: "Cover & delivery" }})
    );

    const coverBlock = el("div", {{ class: "block first" }}, el("h3", {{ class: "block-title", text: "Cover style" }}));
    const cGrid = el("div", {{ class: "grid-3" }});
    const coverDefs = [
      {{ id: "aperture", name: "Aperture", desc: "Topographic field + white obi" }},
      {{ id: "broadsheet", name: "Broadsheet", desc: "Monochrome masthead" }},
      {{ id: "none", name: "Text only", desc: "Minimal title page" }},
    ];
    for (const c of coverDefs) {{
      const selected = (state.edition.cover_style || "aperture") === c.id;
      let box;
      if (c.id === "none") {{
        box = el("div", {{ class: "cover-box text-only" }},
          el("div", {{ class: "t-top", text: "Morning Edition" }}),
          el("div", {{ class: "t-name", text: state.edition.title || "agu" }}),
          el("div", {{ class: "t-bot", text: "~" + state.edition.target_minutes + " min" }})
        );
      }} else {{
        const img = el("img", {{ alt: c.name + " cover" }});
        img.src = coverSrcFor(c.id);
        img.onerror = () => {{ if (initialCovers[c.id]) img.src = initialCovers[c.id]; }};
        box = el("div", {{ class: "cover-box" }}, img);
      }}
      cGrid.appendChild(el("button", {{
        type: "button",
        class: "cover-card" + (selected ? " selected" : ""),
        onclick: () => {{ state.edition.cover_style = c.id; liveCoverKey = ""; renderAll(); scheduleValidate(); }},
      }}, box, el("strong", {{ text: c.name }}), el("span", {{ class: "desc", text: c.desc }})));
    }}
    coverBlock.append(
      cGrid,
      el("div", {{ style: "margin-top:8px;" }},
        makeCheck("Embed article photos", Boolean(state.edition.fetch_images), (v) => {{ state.edition.fetch_images = v; }}),
        makeCheck("Convert photos to grayscale", Boolean(state.edition.grayscale_images), (v) => {{ state.edition.grayscale_images = v; }})
      )
    );
    root.appendChild(coverBlock);

    const koboBlock = el("div", {{ class: "block" }});
    const koboOn = Boolean(state.kobo.enabled);
    const koboPanel = makeTogglePanel(
      "Auto-publish to Kobo Sync",
      "Deliver each build to your Kobo shelf and rotate old unpinned issues.",
      koboOn,
      (on) => {{ state.kobo.enabled = on; renderAll(); scheduleValidate(); }}
    );
    if (koboOn) {{
      koboPanel.appendChild(el("div", {{ class: "panel-body row-2" }},
        makeText("Kobo store folder", state.kobo.state_dir || "var/kobo", "var/kobo", (v) => {{ state.kobo.state_dir = v; }}),
        makeNum("Keep latest unpinned issues", state.kobo.keep_latest || 14, 1, 365, (v) => {{ state.kobo.keep_latest = v; }}, "Saved collections stay forever")
      ));
    }}
    koboBlock.appendChild(koboPanel);
    root.appendChild(koboBlock);

    root.appendChild(el("div", {{ style: "display:flex;flex-wrap:wrap;gap:8px;margin-top:16px;" }},
      el("button", {{
        type: "button",
        class: "btn sm ghost",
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
        class: "btn sm ghost",
        text: "Stop server",
        onclick: async () => {{
          await postJson("/api/shutdown", {{}});
          $("status-box").className = "status-box ok";
          $("status-box").textContent = "Server stopped. You can close this tab.";
        }},
      }})
    ));

    if (savedResult) {{
      const card = el("div", {{ class: "saved-card" }},
        el("strong", {{ text: "Saved to " + savedResult.path }})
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
        el("span", {{ class: "topic-mark", text: weight > 0 ? "✓" : "" }}),
        label
      ),
      el("button", {{
        type: "button",
        class: "core-btn",
        text: weight === 3 ? "Core" : "Top",
        title: "Pin as top priority",
        onclick: () => onChange(weight === 3 ? 2 : 3),
      }})
    );
  }}

  function makeTogglePanel(title, desc, checked, onChange) {{
    const panel = el("div", {{ class: "panel" + (checked ? " active" : "") }});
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
  renderCoverStage();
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
                "default-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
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
            parsed = urlsplit(self.path)
            path = parsed.path
            if path in {"/", "/index.html"}:
                state, exists = load_form_state(target, fresh=fresh)
                ed = state["edition"]
                covers = _initial_cover_data_uris(ed["title"], int(ed["target_minutes"]), list(ed["languages"]))
                bootstrap = {
                    "csrf": csrf_token,
                    "target_path": str(target),
                    "target_name": target.name,
                    "exists": exists,
                    "fresh": fresh,
                    "state": state,
                    "schema": _schema_payload(),
                    "covers": covers,
                    "initial_title": ed["title"],
                    "initial_minutes": int(ed["target_minutes"]),
                    "initial_langs": ",".join(list(ed["languages"])[:3]),
                }
                self._send(200, _render_setup_html(bootstrap), "text/html; charset=utf-8")
                return
            if path == "/api/cover-preview.png":
                qs = parse_qs(parsed.query)
                style = (qs.get("style", ["aperture"])[0] or "aperture").strip().lower()
                title = (qs.get("title", ["agu"])[0] or "agu").strip()[:40]
                try:
                    mins = max(1, min(120, int(qs.get("mins", ["11"])[0])))
                except ValueError:
                    mins = 11
                langs_key = (qs.get("langs", ["en"])[0] or "en").strip()[:24]
                png = _cached_preview_cover_png(style, title, mins, langs_key, date.today().isoformat())
                self._send(200, png, "image/png")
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
    print(f"agu setup studio ({mode}) listening at {url} (loopback only; Ctrl-C or Stop server to exit)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
