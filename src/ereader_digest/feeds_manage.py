"""Offline OPML feed import and safe TOML feed management for agu."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib.parse import urlsplit

from lxml import etree

from .http_client import validate_public_url
from .models import FeedConfig
from .reading_time import normalize_language_tag
from .state import dedupe_url_key
from .unified import load_agu_config

_NON_SLUG = re.compile(r"[^a-z0-9]+")


def slugify_feed_id(name: str, url: str) -> str:
    """Create a deterministic config-safe feed ID from feed title or host."""
    base = _NON_SLUG.sub("-", name.casefold()).strip("-")
    if not base or not base[0].isalnum():
        host = (urlsplit(url).hostname or "feed").casefold().removeprefix("www.")
        base = _NON_SLUG.sub("-", host).strip("-") or "feed"
    return base[:48].rstrip("-") or "feed"


def _unique_id(candidate: str, used: set[str]) -> str:
    if candidate not in used:
        used.add(candidate)
        return candidate
    suffix = 2
    while f"{candidate}-{suffix}" in used:
        suffix += 1
    chosen = f"{candidate}-{suffix}"
    used.add(chosen)
    return chosen


def parse_opml(
    path: str | Path,
    *,
    default_language: str | None = None,
    default_section: str | None = None,
    extract_linked_pages: bool = False,
) -> list[FeedConfig]:
    """Parse an OPML 1.0/2.0 subscription file into validated FeedConfig records."""
    return parse_opml_bytes(
        Path(path).read_bytes(),
        default_language=default_language,
        default_section=default_section,
        extract_linked_pages=extract_linked_pages,
    )


def parse_opml_bytes(
    raw: bytes,
    *,
    default_language: str | None = None,
    default_section: str | None = None,
    extract_linked_pages: bool = False,
) -> list[FeedConfig]:
    """Parse raw OPML 1.0/2.0 bytes into SSRF-validated FeedConfig records."""
    lang = normalize_language_tag(default_language) if default_language else None
    if default_language and lang is None:
        raise ValueError(f"invalid language tag: {default_language!r}")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=False)
    try:
        root = etree.fromstring(raw, parser=parser)
    except etree.XMLSyntaxError as error:
        raise ValueError(f"invalid OPML XML: {error}") from error
    if root.tag.casefold() != "opml":
        raise ValueError("expected <opml> root element")
    body = root.find("body")
    if body is None:
        raise ValueError("OPML file is missing <body>")

    feeds: list[FeedConfig] = []
    seen_urls: set[str] = set()
    used_ids: set[str] = set()

    def _walk(node: etree._Element, folder: str | None) -> None:
        for child in node:
            if not isinstance(child.tag, str) or child.tag.casefold() != "outline":
                continue
            xml_url = (child.get("xmlUrl") or child.get("xmlurl") or "").strip()
            label = (child.get("title") or child.get("text") or "").strip()
            if xml_url:
                try:
                    validated = validate_public_url(xml_url)
                except ValueError:
                    continue
                url_key = dedupe_url_key(validated)
                if not url_key or url_key in seen_urls:
                    continue
                seen_urls.add(url_key)
                name = label or (urlsplit(validated).hostname or validated)
                feed_id = _unique_id(slugify_feed_id(name, validated), used_ids)
                section = default_section or folder or None
                feeds.append(
                    FeedConfig(
                        id=feed_id,
                        name=name,
                        url=validated,
                        priority=1,
                        extract_linked_pages=extract_linked_pages,
                        language=lang,
                        section=section,
                    )
                )
            else:
                next_folder = label or folder
                _walk(child, next_folder)

    _walk(body, None)
    return feeds


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def format_feed_toml(feed: FeedConfig) -> str:
    lines = [
        "[[feeds]]",
        f"id = {_toml_str(feed.id)}",
        f"name = {_toml_str(feed.name)}",
        f"url = {_toml_str(feed.url)}",
    ]
    if feed.language:
        lines.append(f"language = {_toml_str(feed.language)}")
    if feed.section:
        lines.append(f"section = {_toml_str(feed.section)}")
    if feed.topics:
        items = ", ".join(_toml_str(topic) for topic in feed.topics)
        lines.append(f"topics = [{items}]")
    lines.append(f"priority = {feed.priority}")
    lines.append(f"extract_linked_pages = {'true' if feed.extract_linked_pages else 'false'}")
    if feed.trusted_image_hosts:
        hosts = ", ".join(_toml_str(host) for host in feed.trusted_image_hosts)
        lines.append(f"trusted_image_hosts = [{hosts}]")
    return "\n".join(lines) + "\n"


def append_feeds_to_config(
    config_path: str | Path,
    incoming: list[FeedConfig],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Safely append non-duplicate [[feeds]] entries to agu.toml with full validation."""
    target = Path(config_path).resolve()
    existing_cfg = load_agu_config(target)
    used_ids = {feed.id for feed in existing_cfg.feeds}
    seen_urls = {
        key
        for feed in existing_cfg.feeds
        if (key := dedupe_url_key(feed.url))
    }

    added: list[FeedConfig] = []
    skipped: list[dict[str, str]] = []
    for feed in incoming:
        validated = validate_public_url(feed.url)
        url_key = dedupe_url_key(validated)
        if url_key and url_key in seen_urls:
            skipped.append({"name": feed.name, "url": validated, "reason": "duplicate_url"})
            continue
        if url_key:
            seen_urls.add(url_key)
        feed_id = _unique_id(feed.id or slugify_feed_id(feed.name, validated), used_ids)
        added.append(
            FeedConfig(
                id=feed_id,
                name=feed.name.strip() or feed_id,
                url=validated,
                priority=feed.priority,
                extract_linked_pages=feed.extract_linked_pages,
                trusted_image_hosts=feed.trusted_image_hosts,
                language=feed.language,
                section=feed.section,
                topics=feed.topics,
            )
        )

    if added and not dry_run:
        original = target.read_text(encoding="utf-8")
        prefix = original if (not original or original.endswith("\n")) else original + "\n"
        blocks = "\n".join(format_feed_toml(feed) for feed in added)
        updated = prefix + ("\n" if prefix.strip() else "") + blocks
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(updated)
                handle.flush()
                os.fsync(handle.fileno())
            # Validate the candidate TOML before atomically replacing the user's file.
            load_agu_config(temporary)
            temporary.replace(target)
            temporary = None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    return {
        "config_path": str(target),
        "added_count": len(added),
        "skipped_count": len(skipped),
        "dry_run": dry_run,
        "added": [
            {
                "id": feed.id,
                "name": feed.name,
                "url": feed.url,
                "language": feed.language,
                "section": feed.section,
            }
            for feed in added
        ],
        "skipped": skipped,
    }
