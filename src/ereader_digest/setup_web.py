"""Local-only web studio (`agu setup` / `agu init --web`) for creating and editing agu.toml.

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
    ("biomedical", "Health & Biomedical"),
    ("philosophy", "Philosophy"),
    ("psychology", "Psychology"),
    ("design", "Design"),
    ("architecture", "Architecture"),
)

SPECIFIC_INTEREST_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Software & Computing", (
        "open_source", "software_projects", "artificial_intelligence",
        "computer_architecture", "semiconductors", "risc_v", "fpga", "interfaces",
    )),
    ("Robotics & Engineering", (
        "robotics", "biorobotics", "mechatronics", "actuators",
        "control_systems", "biomechanics", "prosthetics", "haptics",
    )),
    ("Science & Mind", (
        "unusual_science", "neuroscience", "bioinformatics",
        "cognitive_science", "pedagogy", "engineering_education",
    )),
    ("Craft & Culture", (
        "craftsmanship", "physical_computing", "technical_art",
        "religious_philosophy", "mindfulness",
    )),
)

LOCAL_POLICIES: tuple[tuple[str, str], ...] = (
    ("ordinary", "Ordinary — civic, cultural, and practical local reporting"),
    ("utility_only", "Utility only — public services, transit, education, events"),
    ("exception_only", "Exceptions only — only major local developments"),
    ("none", "Off — no local news section"),
)

LOCAL_USEFUL_CATEGORIES: tuple[str, ...] = tuple(_LOCAL_USEFUL_CATEGORY_TERMS.keys())
RESEARCH_SOURCES: tuple[str, ...] = ("arxiv", "openalex", "github", "pubmed", "eric", "plos")
KAGI_CATEGORIES: tuple[str, ...] = ("world", "tech", "science", "business", "ai", "linux")
COVER_STYLE_CHOICES: tuple[tuple[str, str], ...] = (
    ("aperture", "Aperture — dark topographic field + white Swiss obi"),
    ("broadsheet", "Broadsheet — classic serif masthead"),
    ("none", "None — text-only title page"),
)


def default_form_state() -> dict[str, Any]:
    """Return a clean, region-neutral starter configuration state."""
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
            "broad_interests": {
                "science": 2,
                "technology": 2,
                "culture_arts": 1,
            },
            "specific_interests": {
                "open_source": 2,
            },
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
                "sources": ["arxiv", "openalex", "github", "pubmed", "eric", "plos"],
                "window_days": 14,
            },
        },
        "kobo": {
            "enabled": False,
            "state_dir": "var/kobo",
            "keep_latest": 14,
        },
        "feeds": [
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
            },
        ],
    }


def load_form_state(config_path: Path | None) -> tuple[dict[str, Any], bool]:
    """Hydrate form state from an existing agu.toml if present, else neutral defaults."""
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
            raise ValueError(f"invalid BCP-47 language tag: {raw_tag!r}")
        if tag not in languages:
            languages.append(tag)
    primary_raw = str(ed.get("language") or languages[0]).strip()
    primary_lang = normalize_language_tag(primary_raw)
    if primary_lang is None:
        raise ValueError(f"invalid primary language tag: {primary_raw!r}")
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
        raise ValueError(f"unknown local_information.policy: {local_policy!r}")
    if local_appetite == 0 and local_policy != "none":
        local_policy = "none"
    local_categories = _clean_str_list(local_raw.get("useful_categories"))

    kagi_raw = prov.get("kagi") if isinstance(prov.get("kagi"), dict) else {}
    kagi_enabled = bool(kagi_raw.get("enabled", False))
    kagi_categories = _clean_str_list(kagi_raw.get("categories")) or ["world", "tech", "science"]
    kagi_lang = normalize_language_tag(str(kagi_raw.get("language") or primary_lang)) or primary_lang

    res_raw = prov.get("research") if isinstance(prov.get("research"), dict) else {}
    res_enabled = bool(res_raw.get("enabled", False))
    res_sources = [src for src in _clean_str_list(res_raw.get("sources")) if src in RESEARCH_SOURCES]
    if not res_sources:
        res_sources = list(RESEARCH_SOURCES)
    res_window = _clean_int(res_raw.get("window_days"), "research.window_days", 14, minimum=1, maximum=90)

    kobo_enabled = bool(kobo.get("enabled", False))
    kobo_state_dir = str(kobo.get("state_dir") or "var/kobo").strip()
    kobo_keep_latest = _clean_int(kobo.get("keep_latest"), "kobo.keep_latest", 14, minimum=1, maximum=365)

    lines: list[str] = [
        "# agu configuration — generated by agu setup.",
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
            raise ValueError(f"feed {feed_id!r} has invalid language tag: {raw_lang!r}")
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
        "broad_interests": [{"key": key, "label": label} for key, label in BROAD_INTERESTS],
        "specific_groups": [
            {"group": group, "topics": list(topics)}
            for group, topics in SPECIFIC_INTEREST_GROUPS
        ],
        "local_policies": [{"value": val, "label": label} for val, label in LOCAL_POLICIES],
        "local_useful_categories": list(LOCAL_USEFUL_CATEGORIES),
        "research_sources": list(RESEARCH_SOURCES),
        "kagi_categories": list(KAGI_CATEGORIES),
        "cover_styles": [{"value": val, "label": label} for val, label in COVER_STYLE_CHOICES],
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
<title>agu — Reader Profile &amp; Setup</title>
<style>
:root {{
  --bg: #fafaf8;
  --surface: #ffffff;
  --ink: #111111;
  --muted: #595954;
  --line: #d6d6d0;
  --line-strong: #111111;
  --ok-bg: #eef5ef;
  --ok-ink: #154d26;
  --err-bg: #faeeee;
  --err-ink: #7d1919;
  --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  line-height: 1.45;
}}
header {{
  border-bottom: 1.5px solid var(--ink);
  background: var(--surface);
  padding: 18px 24px;
}}
.header-inner {{
  max-width: 1220px;
  margin: 0 auto;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px;
}}
.brand {{
  font-family: Georgia, "Times New Roman", serif;
  font-size: 1.7rem;
  letter-spacing: -0.02em;
  margin: 0;
}}
.brand span {{
  font-family: system-ui, sans-serif;
  font-size: 0.85rem;
  color: var(--muted);
  font-weight: 400;
  margin-left: 10px;
}}
.target-pill {{
  font-family: var(--mono);
  font-size: 0.8rem;
  color: var(--muted);
  background: var(--bg);
  border: 1px solid var(--line);
  padding: 4px 10px;
}}
main {{
  max-width: 1220px;
  margin: 0 auto;
  padding: 24px;
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(320px, 0.85fr);
  gap: 24px;
  align-items: start;
}}
@media (max-width: 920px) {{
  main {{ grid-template-columns: 1fr; padding: 16px; }}
}}
section.card {{
  background: var(--surface);
  border: 1px solid var(--line);
  padding: 20px;
  margin-bottom: 18px;
}}
section.card h2 {{
  font-family: Georgia, "Times New Roman", serif;
  font-size: 1.15rem;
  font-weight: 600;
  margin: 0 0 4px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--line);
}}
.hint {{
  font-size: 0.85rem;
  color: var(--muted);
  margin: 6px 0 14px;
}}
.grid-2 {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}}
.grid-3 {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}}
@media (max-width: 600px) {{
  .grid-2, .grid-3 {{ grid-template-columns: 1fr; }}
}}
label.field {{
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 0.82rem;
  font-weight: 600;
}}
label.field small {{
  font-weight: 400;
  color: var(--muted);
}}
input[type="text"], input[type="number"], input[type="url"], select, textarea {{
  font: inherit;
  font-size: 0.9rem;
  font-weight: 400;
  padding: 7px 9px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  width: 100%;
}}
input:focus, select:focus, textarea:focus {{
  outline: 2px solid var(--ink);
  outline-offset: -1px;
}}
label.check {{
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 0.88rem;
  cursor: pointer;
  margin-right: 14px;
  margin-top: 6px;
}}
.weight-row {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px solid #ecece7;
}}
.weight-row:last-child {{ border-bottom: none; }}
.weight-name {{ font-size: 0.9rem; }}
.weight-name code {{
  font-family: var(--mono);
  font-size: 0.76rem;
  color: var(--muted);
  margin-left: 6px;
}}
.seg {{
  display: inline-flex;
  border: 1px solid var(--line-strong);
}}
.seg button {{
  border: none;
  border-right: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  padding: 4px 9px;
  font-size: 0.78rem;
  cursor: pointer;
}}
.seg button:last-child {{ border-right: none; }}
.seg button.active {{
  background: var(--ink);
  color: var(--surface);
  font-weight: 600;
}}
.chip-list {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 8px 0 12px;
}}
.chip {{
  border: 1px solid var(--line);
  background: var(--bg);
  color: var(--ink);
  padding: 4px 9px;
  font-size: 0.78rem;
  cursor: pointer;
}}
.chip.selected {{
  background: var(--ink);
  color: var(--surface);
  border-color: var(--ink);
}}
.inline-add {{
  display: flex;
  gap: 8px;
  margin-top: 10px;
}}
.inline-add input {{ flex: 1; }}
button.btn {{
  border: 1px solid var(--line-strong);
  background: var(--surface);
  color: var(--ink);
  padding: 7px 13px;
  font-size: 0.86rem;
  cursor: pointer;
  white-space: nowrap;
}}
button.btn.primary {{
  background: var(--ink);
  color: var(--surface);
  font-weight: 600;
}}
button.btn.subtle {{
  border-color: var(--line);
  color: var(--muted);
}}
button.btn:disabled {{ opacity: 0.5; cursor: not-allowed; }}
.feed-card {{
  border: 1px solid var(--line);
  padding: 12px;
  margin-bottom: 10px;
  background: var(--bg);
}}
.feed-head {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 0.82rem;
  color: var(--muted);
}}
.sticky-pane {{
  position: sticky;
  top: 18px;
}}
.status-bar {{
  padding: 9px 12px;
  font-size: 0.85rem;
  margin-bottom: 12px;
  border: 1px solid var(--line);
  background: var(--bg);
}}
.status-bar.ok {{ background: var(--ok-bg); color: var(--ok-ink); border-color: #9ec4a8; }}
.status-bar.err {{ background: var(--err-bg); color: var(--err-ink); border-color: #d6a1a1; }}
.actions-bar {{
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}}
pre.toml-preview {{
  margin: 0;
  padding: 12px;
  background: #141413;
  color: #f3f3ee;
  font-family: var(--mono);
  font-size: 0.76rem;
  line-height: 1.45;
  overflow: auto;
  max-height: 60vh;
  white-space: pre;
}}
.next-steps {{
  margin-top: 12px;
  padding: 12px;
  border: 1px solid var(--ink);
  background: var(--surface);
  font-size: 0.84rem;
}}
.next-steps code {{
  display: block;
  font-family: var(--mono);
  background: var(--bg);
  border: 1px solid var(--line);
  padding: 5px 8px;
  margin-top: 6px;
  font-size: 0.78rem;
  overflow-x: auto;
}}
.group-label {{
  font-size: 0.75rem;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
  margin: 10px 0 4px;
}}
.sub-box {{
  border-top: 1px solid var(--line);
  margin-top: 14px;
  padding-top: 12px;
}}
</style>
</head>
<body>
<header>
  <div class="header-inner">
    <h1 class="brand">agu <span>Local Reader Profile &amp; Setup</span></h1>
    <div class="target-pill" id="target-path"></div>
  </div>
</header>
<main>
  <div id="editor-col">
    <section class="card">
      <h2>1. Edition &amp; Reading Rhythm</h2>
      <p class="hint">Bound your morning paper to a calm, finite reading window. No filler is ever added to hit the limit.</p>
      <div class="grid-2">
        <label class="field">Edition title
          <input type="text" id="ed-title" placeholder="agu"/>
        </label>
        <label class="field">Timezone <small>(IANA, e.g. Europe/Berlin)</small>
          <input type="text" id="ed-timezone" placeholder="UTC"/>
        </label>
        <label class="field">Primary language <small>(BCP-47, e.g. en, sq, ja)</small>
          <input type="text" id="ed-language" placeholder="en"/>
        </label>
        <label class="field">Languages you read <small>(comma-separated)</small>
          <input type="text" id="ed-languages" placeholder="en, sq"/>
        </label>
      </div>
      <div class="grid-3" style="margin-top:12px;">
        <label class="field">Minimum minutes
          <input type="number" id="ed-min" min="1" max="120"/>
        </label>
        <label class="field">Target minutes
          <input type="number" id="ed-target" min="1" max="120"/>
        </label>
        <label class="field">Maximum minutes
          <input type="number" id="ed-max" min="1" max="120"/>
        </label>
      </div>
      <div class="grid-3" style="margin-top:12px;">
        <label class="field">Lookback hours
          <input type="number" id="ed-lookback" min="1" max="720"/>
        </label>
        <label class="field">Cover style
          <select id="ed-cover"></select>
        </label>
        <label class="field">Max stories / feed
          <input type="number" id="ed-max-feed" min="1" max="25"/>
        </label>
      </div>
      <div style="margin-top:8px;">
        <label class="check"><input type="checkbox" id="ed-images"/> Embed selected article images</label>
        <label class="check"><input type="checkbox" id="ed-grayscale"/> Convert article images to e-ink grayscale</label>
      </div>
    </section>

    <section class="card">
      <h2>2. Location &amp; Local News</h2>
      <p class="hint">Optional. Leave local appetite at Off if you only want global topics and your own RSS feeds.</p>
      <div class="grid-2">
        <label class="field">City <small>(optional)</small>
          <input type="text" id="prof-city" placeholder="e.g. Lisbon, Kyoto, Prishtina"/>
        </label>
        <label class="field">Country or region
          <input type="text" id="prof-country" placeholder="World"/>
        </label>
      </div>
      <div class="grid-2" style="margin-top:12px;">
        <label class="field">Nearby regions <small>(comma-separated, optional)</small>
          <input type="text" id="prof-nearby" placeholder="e.g. Iberia, Europe"/>
        </label>
        <label class="field">Local information policy
          <select id="local-policy"></select>
        </label>
      </div>
      <div style="margin-top:12px;">
        <div class="weight-row">
          <div class="weight-name">Local news appetite</div>
          <div class="seg" id="local-appetite-seg"></div>
        </div>
        <div class="weight-row">
          <div class="weight-name">World news appetite</div>
          <div class="seg" id="world-appetite-seg"></div>
        </div>
      </div>
      <div class="sub-box">
        <div class="group-label">Useful local categories</div>
        <div class="chip-list" id="local-cat-chips"></div>
      </div>
    </section>

    <section class="card">
      <h2>3. Interests &amp; Exclusions</h2>
      <p class="hint">Weights run from 0 (off) to 3 (core). Specific interests outrank broad mentions.</p>
      <div class="group-label">Broad domains</div>
      <div id="broad-list"></div>

      <div class="sub-box">
        <div class="group-label">Specific interests</div>
        <div id="specific-list"></div>
        <div class="inline-add">
          <input type="text" id="custom-specific-input" placeholder="Add any custom topic (e.g. typography, urbanism, rust)"/>
          <button type="button" class="btn" id="add-specific-btn">Add topic</button>
        </div>
        <div id="specific-suggestions"></div>
      </div>

      <div class="sub-box">
        <label class="field">Exclusions <small>(comma-separated words or phrases you never want)</small>
          <input type="text" id="prof-exclusions" placeholder="e.g. celebrity gossip, betting, clickbait"/>
        </label>
      </div>
    </section>

    <section class="card">
      <h2>4. Sources &amp; Direct Feeds</h2>
      <p class="hint">Direct RSS/Atom feeds stay fresh right up to build time in their original language. Import an OPML file or add feeds directly.</p>
      <div class="actions-bar">
        <button type="button" class="btn" id="add-feed-btn">+ Add RSS/Atom feed</button>
        <label class="btn" style="display:inline-flex;align-items:center;gap:6px;">
          Import OPML file
          <input type="file" id="opml-file" accept=".opml,.xml,text/xml,application/xml" style="display:none;"/>
        </label>
      </div>
      <div id="feeds-list"></div>

      <div class="sub-box">
        <label class="check"><input type="checkbox" id="kagi-enabled"/> <strong>Enable optional Kagi News batches</strong></label>
        <div class="grid-2" id="kagi-opts" style="margin-top:8px;">
          <label class="field">Kagi categories <small>(comma-separated)</small>
            <input type="text" id="kagi-cats" placeholder="world, tech, science"/>
          </label>
          <label class="field">Kagi language
            <input type="text" id="kagi-lang" placeholder="en"/>
          </label>
        </div>
        <div class="chip-list" id="kagi-chips"></div>
      </div>

      <div class="sub-box">
        <label class="check"><input type="checkbox" id="research-enabled"/> <strong>Enable optional Research &amp; Open-Source APIs</strong></label>
        <div class="chip-list" id="research-chips"></div>
        <div style="max-width:220px;margin-top:6px;">
          <label class="field">Research window (days)
            <input type="number" id="research-window" min="1" max="90"/>
          </label>
        </div>
      </div>
    </section>

    <section class="card">
      <h2>5. Wireless Kobo Sync (Optional)</h2>
      <p class="hint">Auto-publish each built edition into a local <code>agu kobo</code> store with rolling shelf pruning (saved editions are never pruned).</p>
      <label class="check"><input type="checkbox" id="kobo-enabled"/> Auto-publish builds to local Kobo sync store</label>
      <div class="grid-2" id="kobo-opts" style="margin-top:10px;">
        <label class="field">Kobo store directory
          <input type="text" id="kobo-dir" placeholder="var/kobo"/>
        </label>
        <label class="field">Keep latest unpinned issues
          <input type="number" id="kobo-keep" min="1" max="365"/>
        </label>
      </div>
    </section>
  </div>

  <aside class="sticky-pane">
    <section class="card" style="margin-bottom:0;">
      <h2>Live agu.toml</h2>
      <div class="status-bar" id="status-bar">Checking configuration...</div>
      <div class="actions-bar">
        <button type="button" class="btn primary" id="save-btn">Save agu.toml</button>
        <button type="button" class="btn" id="download-btn">Download .toml</button>
        <button type="button" class="btn subtle" id="stop-btn">Stop server</button>
      </div>
      <pre class="toml-preview" id="toml-preview"></pre>
      <div class="next-steps" id="next-steps" style="display:none;"></div>
    </section>
  </aside>
</main>
<script type="application/json" id="agu-bootstrap">{bootstrap_json}</script>
<script>
(() => {{
  const boot = JSON.parse(document.getElementById("agu-bootstrap").textContent);
  const csrf = boot.csrf;
  const schema = boot.schema;
  const state = boot.state;
  let lastValidToml = "";
  let validateTimer = null;

  // Auto-detect local IANA timezone only when initializing a brand-new config at default UTC.
  if (!boot.exists && state.edition.timezone === "UTC") {{
    try {{
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (tz && tz.includes("/")) state.edition.timezone = tz;
    }} catch (_) {{}}
  }}

  const $ = (id) => document.getElementById(id);
  const targetBadge = $("target-path");
  targetBadge.textContent = (boot.exists ? "Editing: " : "New config: ") + boot.target_path;

  function splitCsv(text) {{
    return text.split(",").map((s) => s.trim()).filter(Boolean);
  }}

  function setStatus(kind, msg) {{
    const bar = $("status-bar");
    bar.className = "status-bar" + (kind ? " " + kind : "");
    bar.textContent = msg;
  }}

  function buildSegmented(container, currentValue, onChange, labels) {{
    container.textContent = "";
    const textLabels = labels || ["0", "1", "2", "3"];
    for (let v = 0; v <= 3; v++) {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = textLabels[v];
      if (currentValue === v) btn.className = "active";
      btn.addEventListener("click", () => {{
        onChange(v);
        buildSegmented(container, v, onChange, textLabels);
        scheduleValidate();
      }});
      container.appendChild(btn);
    }}
  }}

  function populateSelect(selectEl, options, current) {{
    selectEl.textContent = "";
    for (const opt of options) {{
      const el = document.createElement("option");
      el.value = opt.value;
      el.textContent = opt.label;
      if (opt.value === current) el.selected = true;
      selectEl.appendChild(el);
    }}
  }}

  function renderBroad() {{
    const host = $("broad-list");
    host.textContent = "";
    const known = new Map(schema.broad_interests.map((x) => [x.key, x.label]));
    const keys = [...known.keys()];
    for (const extra of Object.keys(state.profile.broad_interests || {{}})) {{
      if (!known.has(extra)) keys.push(extra);
    }}
    for (const key of keys) {{
      const row = document.createElement("div");
      row.className = "weight-row";
      const left = document.createElement("div");
      left.className = "weight-name";
      left.textContent = known.get(key) || key;
      const code = document.createElement("code");
      code.textContent = key;
      left.appendChild(code);
      const seg = document.createElement("div");
      seg.className = "seg";
      const val = Number(state.profile.broad_interests[key] || 0);
      buildSegmented(seg, val, (next) => {{
        if (next === 0) delete state.profile.broad_interests[key];
        else state.profile.broad_interests[key] = next;
      }});
      row.append(left, seg);
      host.appendChild(row);
    }}
  }}

  function renderSpecific() {{
    const host = $("specific-list");
    host.textContent = "";
    const entries = Object.entries(state.profile.specific_interests || {{}});
    if (!entries.length) {{
      const empty = document.createElement("p");
      empty.className = "hint";
      empty.textContent = "No specific interests yet — click a suggestion below or add your own.";
      host.appendChild(empty);
    }}
    for (const [key, weight] of entries) {{
      const row = document.createElement("div");
      row.className = "weight-row";
      const left = document.createElement("div");
      left.className = "weight-name";
      left.textContent = key.replace(/_/g, " ");
      const code = document.createElement("code");
      code.textContent = key;
      left.appendChild(code);
      const seg = document.createElement("div");
      seg.className = "seg";
      buildSegmented(seg, Number(weight || 0), (next) => {{
        if (next === 0) {{
          delete state.profile.specific_interests[key];
          renderSpecific();
          renderSpecificSuggestions();
        }} else {{
          state.profile.specific_interests[key] = next;
        }}
      }});
      row.append(left, seg);
      host.appendChild(row);
    }}
  }}

  function renderSpecificSuggestions() {{
    const host = $("specific-suggestions");
    host.textContent = "";
    for (const grp of schema.specific_groups) {{
      const lbl = document.createElement("div");
      lbl.className = "group-label";
      lbl.textContent = grp.group;
      host.appendChild(lbl);
      const list = document.createElement("div");
      list.className = "chip-list";
      for (const topic of grp.topics) {{
        const btn = document.createElement("button");
        btn.type = "button";
        const active = Object.prototype.hasOwnProperty.call(state.profile.specific_interests, topic);
        btn.className = "chip" + (active ? " selected" : "");
        btn.textContent = topic.replace(/_/g, " ");
        btn.addEventListener("click", () => {{
          if (active) delete state.profile.specific_interests[topic];
          else state.profile.specific_interests[topic] = 2;
          renderSpecific();
          renderSpecificSuggestions();
          scheduleValidate();
        }});
        list.appendChild(btn);
      }}
      host.appendChild(list);
    }}
  }}

  function renderLocalCategories() {{
    const host = $("local-cat-chips");
    host.textContent = "";
    const selected = new Set(state.profile.local_information.useful_categories || []);
    for (const cat of schema.local_useful_categories) {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (selected.has(cat) ? " selected" : "");
      btn.textContent = cat.replace(/_/g, " ");
      btn.addEventListener("click", () => {{
        if (selected.has(cat)) selected.delete(cat);
        else selected.add(cat);
        state.profile.local_information.useful_categories = [...selected];
        renderLocalCategories();
        scheduleValidate();
      }});
      host.appendChild(btn);
    }}
  }}

  function renderKagiChips() {{
    const host = $("kagi-chips");
    host.textContent = "";
    const current = new Set(state.providers.kagi.categories || []);
    for (const cat of schema.kagi_categories) {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (current.has(cat) ? " selected" : "");
      btn.textContent = cat;
      btn.addEventListener("click", () => {{
        if (current.has(cat)) current.delete(cat);
        else current.add(cat);
        state.providers.kagi.categories = [...current];
        $("kagi-cats").value = state.providers.kagi.categories.join(", ");
        renderKagiChips();
        scheduleValidate();
      }});
      host.appendChild(btn);
    }}
  }}

  function renderResearchChips() {{
    const host = $("research-chips");
    host.textContent = "";
    const current = new Set(state.providers.research.sources || []);
    for (const src of schema.research_sources) {{
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (current.has(src) ? " selected" : "");
      btn.textContent = src;
      btn.addEventListener("click", () => {{
        if (current.has(src)) current.delete(src);
        else current.add(src);
        state.providers.research.sources = [...current];
        renderResearchChips();
        scheduleValidate();
      }});
      host.appendChild(btn);
    }}
  }}

  function renderFeeds() {{
    const host = $("feeds-list");
    host.textContent = "";
    if (!state.feeds.length) {{
      const p = document.createElement("p");
      p.className = "hint";
      p.textContent = "No direct feeds configured yet. Add one above, import OPML, or enable Kagi/Research below.";
      host.appendChild(p);
      return;
    }}
    state.feeds.forEach((feed, idx) => {{
      const card = document.createElement("div");
      card.className = "feed-card";

      const head = document.createElement("div");
      head.className = "feed-head";
      const label = document.createElement("span");
      label.textContent = "Feed #" + (idx + 1);
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "btn subtle";
      rm.textContent = "Remove";
      rm.addEventListener("click", () => {{
        state.feeds.splice(idx, 1);
        renderFeeds();
        scheduleValidate();
      }});
      head.append(label, rm);

      const row1 = document.createElement("div");
      row1.className = "grid-2";
      const nameWrap = makeInputField("Name", feed.name || "", "e.g. LWN.net", (v) => {{ feed.name = v; }});
      const urlWrap = makeInputField("RSS/Atom URL", feed.url || "", "https://example.org/feed.xml", (v) => {{ feed.url = v; }}, "url");
      row1.append(nameWrap, urlWrap);

      const row2 = document.createElement("div");
      row2.className = "grid-3";
      row2.style.marginTop = "8px";
      const secWrap = makeInputField("Section", feed.section || "", "e.g. Local, Science", (v) => {{ feed.section = v; }});
      const langWrap = makeInputField("Language", feed.language || "", "e.g. en, sq, ja", (v) => {{ feed.language = v; }});
      const priWrap = makeNumberField("Priority (0-3)", feed.priority ?? 1, 0, 3, (v) => {{ feed.priority = v; }});
      row2.append(secWrap, langWrap, priWrap);

      const extLabel = document.createElement("label");
      extLabel.className = "check";
      const extBox = document.createElement("input");
      extBox.type = "checkbox";
      extBox.checked = Boolean(feed.extract_linked_pages);
      extBox.addEventListener("change", () => {{
        feed.extract_linked_pages = extBox.checked;
        scheduleValidate();
      }});
      extLabel.append(extBox, document.createTextNode(" Extract full linked page (for teaser-only RSS feeds)"));

      card.append(head, row1, row2, extLabel);
      host.appendChild(card);
    }});
  }}

  function makeInputField(labelText, value, placeholder, onChange, type = "text") {{
    const lbl = document.createElement("label");
    lbl.className = "field";
    lbl.textContent = labelText;
    const inp = document.createElement("input");
    inp.type = type;
    inp.value = value;
    inp.placeholder = placeholder;
    inp.addEventListener("input", () => {{
      onChange(inp.value);
      scheduleValidate();
    }});
    lbl.appendChild(inp);
    return lbl;
  }}

  function makeNumberField(labelText, value, min, max, onChange) {{
    const lbl = document.createElement("label");
    lbl.className = "field";
    lbl.textContent = labelText;
    const inp = document.createElement("input");
    inp.type = "number";
    inp.min = String(min);
    inp.max = String(max);
    inp.value = String(value);
    inp.addEventListener("input", () => {{
      onChange(Number(inp.value));
      scheduleValidate();
    }});
    lbl.appendChild(inp);
    return lbl;
  }}

  function hydrateFields() {{
    $("ed-title").value = state.edition.title;
    $("ed-timezone").value = state.edition.timezone;
    $("ed-language").value = state.edition.language;
    $("ed-languages").value = (state.edition.languages || []).join(", ");
    $("ed-min").value = state.edition.minimum_minutes;
    $("ed-target").value = state.edition.target_minutes;
    $("ed-max").value = state.edition.maximum_minutes;
    $("ed-lookback").value = state.edition.lookback_hours;
    $("ed-max-feed").value = state.edition.max_per_feed;
    $("ed-images").checked = Boolean(state.edition.fetch_images);
    $("ed-grayscale").checked = Boolean(state.edition.grayscale_images);
    populateSelect($("ed-cover"), schema.cover_styles, state.edition.cover_style || "aperture");

    $("prof-city").value = state.profile.city || "";
    $("prof-country").value = state.profile.country_region || "World";
    $("prof-nearby").value = (state.profile.nearby_regions || []).join(", ");
    $("prof-exclusions").value = (state.profile.exclusions || []).join(", ");
    populateSelect($("local-policy"), schema.local_policies, state.profile.local_information.policy || "none");

    buildSegmented($("local-appetite-seg"), Number(state.profile.local_information.appetite || 0), (v) => {{
      state.profile.local_information.appetite = v;
      if (v > 0 && state.profile.local_information.policy === "none") {{
        state.profile.local_information.policy = "ordinary";
        $("local-policy").value = "ordinary";
      }} else if (v === 0) {{
        state.profile.local_information.policy = "none";
        $("local-policy").value = "none";
      }}
    }}, ["Off", "1", "2", "3"]);

    buildSegmented($("world-appetite-seg"), Number(state.profile.world_news_appetite || 0), (v) => {{
      state.profile.world_news_appetite = v;
    }}, ["Off", "1", "2", "3"]);

    $("kagi-enabled").checked = Boolean(state.providers.kagi.enabled);
    $("kagi-cats").value = (state.providers.kagi.categories || []).join(", ");
    $("kagi-lang").value = state.providers.kagi.language || "en";
    $("research-enabled").checked = Boolean(state.providers.research.enabled);
    $("research-window").value = state.providers.research.window_days || 14;
    $("kobo-enabled").checked = Boolean(state.kobo.enabled);
    $("kobo-dir").value = state.kobo.state_dir || "var/kobo";
    $("kobo-keep").value = state.kobo.keep_latest || 14;

    renderBroad();
    renderSpecific();
    renderSpecificSuggestions();
    renderLocalCategories();
    renderKagiChips();
    renderResearchChips();
    renderFeeds();
  }}

  function bindStaticListeners() {{
    const bind = (id, fn, ev = "input") => $(id).addEventListener(ev, () => {{ fn(); scheduleValidate(); }});
    bind("ed-title", () => {{ state.edition.title = $("ed-title").value; }});
    bind("ed-timezone", () => {{ state.edition.timezone = $("ed-timezone").value; }});
    bind("ed-language", () => {{ state.edition.language = $("ed-language").value; }});
    bind("ed-languages", () => {{ state.edition.languages = splitCsv($("ed-languages").value); }});
    bind("ed-min", () => {{ state.edition.minimum_minutes = Number($("ed-min").value); }});
    bind("ed-target", () => {{ state.edition.target_minutes = Number($("ed-target").value); }});
    bind("ed-max", () => {{ state.edition.maximum_minutes = Number($("ed-max").value); }});
    bind("ed-lookback", () => {{ state.edition.lookback_hours = Number($("ed-lookback").value); }});
    bind("ed-max-feed", () => {{ state.edition.max_per_feed = Number($("ed-max-feed").value); }});
    bind("ed-cover", () => {{ state.edition.cover_style = $("ed-cover").value; }}, "change");
    bind("ed-images", () => {{ state.edition.fetch_images = $("ed-images").checked; }}, "change");
    bind("ed-grayscale", () => {{ state.edition.grayscale_images = $("ed-grayscale").checked; }}, "change");

    bind("prof-city", () => {{ state.profile.city = $("prof-city").value; }});
    bind("prof-country", () => {{ state.profile.country_region = $("prof-country").value; }});
    bind("prof-nearby", () => {{ state.profile.nearby_regions = splitCsv($("prof-nearby").value); }});
    bind("prof-exclusions", () => {{ state.profile.exclusions = splitCsv($("prof-exclusions").value); }});
    bind("local-policy", () => {{ state.profile.local_information.policy = $("local-policy").value; }}, "change");

    bind("kagi-enabled", () => {{ state.providers.kagi.enabled = $("kagi-enabled").checked; }}, "change");
    bind("kagi-cats", () => {{ state.providers.kagi.categories = splitCsv($("kagi-cats").value); renderKagiChips(); }});
    bind("kagi-lang", () => {{ state.providers.kagi.language = $("kagi-lang").value; }});
    bind("research-enabled", () => {{ state.providers.research.enabled = $("research-enabled").checked; }}, "change");
    bind("research-window", () => {{ state.providers.research.window_days = Number($("research-window").value); }});
    bind("kobo-enabled", () => {{ state.kobo.enabled = $("kobo-enabled").checked; }}, "change");
    bind("kobo-dir", () => {{ state.kobo.state_dir = $("kobo-dir").value; }});
    bind("kobo-keep", () => {{ state.kobo.keep_latest = Number($("kobo-keep").value); }});

    $("add-specific-btn").addEventListener("click", () => {{
      const raw = $("custom-specific-input").value.trim().toLowerCase().replace(/\\s+/g, "_");
      if (!raw) return;
      state.profile.specific_interests[raw] = 2;
      $("custom-specific-input").value = "";
      renderSpecific();
      renderSpecificSuggestions();
      scheduleValidate();
    }});
    $("custom-specific-input").addEventListener("keydown", (event) => {{
      if (event.key === "Enter") {{
        event.preventDefault();
        $("add-specific-btn").click();
      }}
    }});

    $("add-feed-btn").addEventListener("click", () => {{
      state.feeds.push({{
        id: "",
        name: "",
        url: "",
        language: state.edition.language || "en",
        section: "",
        topics: [],
        priority: 1,
        extract_linked_pages: false,
        trusted_image_hosts: [],
      }});
      renderFeeds();
    }});

    $("opml-file").addEventListener("change", async (event) => {{
      const file = event.target.files && event.target.files[0];
      if (!file) return;
      const text = await file.text();
      event.target.value = "";
      const res = await postJson("/api/parse-opml", {{ opml: text, default_language: state.edition.language || "" }});
      if (!res.ok) {{
        setStatus("err", "OPML error: " + res.error);
        return;
      }}
      const existingUrls = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
      let added = 0;
      for (const feed of res.feeds) {{
        const key = (feed.url || "").trim().toLowerCase();
        if (!key || existingUrls.has(key)) continue;
        existingUrls.add(key);
        state.feeds.push(feed);
        added++;
      }}
      renderFeeds();
      setStatus("ok", "Imported " + added + " new feed(s) from OPML.");
      scheduleValidate();
    }});

    $("save-btn").addEventListener("click", async () => {{
      $("save-btn").disabled = true;
      try {{
        const res = await postJson("/api/save", state);
        if (!res.ok) {{
          setStatus("err", res.error || "Save failed");
          return;
        }}
        lastValidToml = res.toml;
        $("toml-preview").textContent = res.toml;
        setStatus("ok", "Saved to " + res.path + (res.backup ? " (backup: " + res.backup + ")" : ""));
        const box = $("next-steps");
        box.style.display = "block";
        box.textContent = "";
        const heading = document.createElement("strong");
        heading.textContent = "Saved! Run these next:";
        box.appendChild(heading);
        for (const cmd of [
          "agu doctor --config " + res.path,
          "agu build --config " + res.path,
        ]) {{
          const code = document.createElement("code");
          code.textContent = cmd;
          box.appendChild(code);
        }}
      }} finally {{
        $("save-btn").disabled = false;
      }}
    }});

    $("download-btn").addEventListener("click", () => {{
      if (!lastValidToml) return;
      const blob = new Blob([lastValidToml], {{ type: "application/toml;charset=utf-8" }});
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "agu.toml";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    }});

    $("stop-btn").addEventListener("click", async () => {{
      await postJson("/api/shutdown", {{}});
      setStatus("ok", "Local setup server stopped. You can close this tab.");
      $("save-btn").disabled = true;
      $("stop-btn").disabled = true;
    }});
  }}

  async function postJson(path, payload) {{
    try {{
      const response = await fetch(path, {{
        method: "POST",
        headers: {{
          "Content-Type": "application/json",
          "X-Agu-Csrf": csrf,
        }},
        body: JSON.stringify(payload),
      }});
      return await response.json();
    }} catch (err) {{
      return {{ ok: false, error: String(err) }};
    }}
  }}

  function scheduleValidate() {{
    clearTimeout(validateTimer);
    validateTimer = setTimeout(runValidate, 180);
  }}

  async function runValidate() {{
    const res = await postJson("/api/validate", state);
    if (res.ok) {{
      lastValidToml = res.toml;
      $("toml-preview").textContent = res.toml;
      $("save-btn").disabled = false;
      $("download-btn").disabled = false;
      const s = res.summary;
      setStatus(
        "ok",
        "Valid config · " + s.feed_count + " feed(s) · languages: " + s.languages.join(", ")
      );
    }} else {{
      $("save-btn").disabled = true;
      setStatus("err", res.error || "Invalid configuration");
    }}
  }}

  hydrateFields();
  bindStaticListeners();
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
                state, exists = load_form_state(target)
                bootstrap = {
                    "csrf": csrf_token,
                    "target_path": str(target),
                    "exists": exists,
                    "state": state,
                    "schema": _schema_payload(),
                }
                self._send(200, _render_setup_html(bootstrap), "text/html; charset=utf-8")
                return
            if path == "/api/state":
                state, exists = load_form_state(target)
                self._send_json(200, {
                    "ok": True,
                    "target_path": str(target),
                    "exists": exists,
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
                try:
                    toml_text, cfg = validate_form_state(payload, base_dir=target.parent)
                except ValueError as error:
                    self._send_json(200, {"ok": False, "error": str(error)})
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
) -> int:
    """Launch the localhost Setup Studio, open browser, and serve until stopped."""
    server, url, _ = make_setup_server(config_path, host=host, port=port)
    print(f"agu setup studio listening at {url} (loopback only; Ctrl-C or click Stop server to exit)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
