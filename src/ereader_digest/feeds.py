from __future__ import annotations

import asyncio
import calendar
import hashlib
import html
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit, urlunsplit

import feedparser
import httpx

from .extract import clean_to_xhtml, estimate_reading_minutes
from .images import select_feed_image, select_image
from .http_client import fetch_bytes, safe_error
from .models import FeedConfig, Item, PublicationConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SourceState:
    url: str
    etag: str | None = None
    last_modified: str | None = None
    body: bytes | None = None


@dataclass(frozen=True, slots=True)
class FeedResult:
    feed: FeedConfig
    items: tuple[Item, ...]
    etag: str | None = None
    last_modified: str | None = None
    body: bytes | None = None
    not_modified: bool = False
    error: str | None = None


async def fetch_feeds(
    feeds: tuple[FeedConfig, ...],
    states: dict[str, SourceState],
    publication: PublicationConfig,
    now: datetime,
) -> tuple[FeedResult, ...]:
    timeout = httpx.Timeout(
        connect=publication.connect_timeout_seconds,
        read=publication.read_timeout_seconds,
        write=publication.read_timeout_seconds,
        pool=publication.connect_timeout_seconds,
    )
    limits = httpx.Limits(
        max_connections=publication.concurrency,
        max_keepalive_connections=publication.concurrency,
    )
    semaphore = asyncio.Semaphore(publication.concurrency)
    async with httpx.AsyncClient(
        timeout=timeout,
        limits=limits,
        follow_redirects=True,
        headers={"User-Agent": "agu/0.1 (+local personal reader)"},
    ) as client:
        return tuple(
            await asyncio.gather(
                *(
                    _fetch_feed(client, semaphore, feed, states.get(feed.id), publication, now)
                    for feed in feeds
                )
            )
        )


async def _fetch_feed(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    feed: FeedConfig,
    state: SourceState | None,
    publication: PublicationConfig,
    now: datetime,
) -> FeedResult:
    headers: dict[str, str] = {}
    if state and state.url != feed.url:
        state = None
    if state and state.etag:
        headers["If-None-Match"] = state.etag
    if state and state.last_modified:
        headers["If-Modified-Since"] = state.last_modified
    try:
        body, response_headers, status = await fetch_bytes(
            client, semaphore, feed.url, publication.max_response_bytes, headers
        )
        if status == 304:
            if state and state.body:
                body = state.body
                logger.info("feed_not_modified", extra={"source_id": feed.id})
            else:
                body, response_headers, status = await fetch_bytes(
                    client, semaphore, feed.url, publication.max_response_bytes
                )
                logger.info("feed_refetched", extra={"source_id": feed.id})
        parsed = feedparser.parse(body)
        if parsed.bozo and not parsed.entries:
            raise ValueError(f"feed parse failed: {parsed.bozo_exception}")
        if parsed.bozo:
            logger.warning(
                "feed_parse_warning",
                extra={"source_id": feed.id, "error": str(parsed.bozo_exception)},
            )
        items: list[Item] = []
        for entry in parsed.entries:
            try:
                items.append(_entry_to_item(feed, entry, now))
            except (TypeError, ValueError) as error:
                logger.warning(
                    "feed_entry_skipped",
                    extra={"source_id": feed.id, "error": safe_error(error)},
                )
        logger.info(
            "feed_fetched",
            extra={"source_id": feed.id, "entry_count": len(items), "status": status},
        )
        return FeedResult(
            feed=feed,
            items=tuple(items),
            etag=response_headers.get("etag") or (state.etag if state else None),
            last_modified=response_headers.get("last-modified")
            or (state.last_modified if state else None),
            body=body,
            not_modified=status == 304,
        )
    except (httpx.HTTPError, ValueError, OSError) as error:
        error_text = safe_error(error)
        logger.error("feed_failed", extra={"source_id": feed.id, "error": error_text})
        return FeedResult(feed=feed, items=(), error=error_text)


def _entry_to_item(feed: FeedConfig, entry: feedparser.FeedParserDict, now: datetime) -> Item:
    raw_url = _optional_text(entry.get("link"))
    url = normalize_url(raw_url) if raw_url else None
    source_item_id = _optional_text(entry.get("id") or entry.get("guid"))
    published = _entry_datetime(entry)
    title = _plain_text(_optional_text(entry.get("title")) or "Untitled")
    author = _plain_text(_optional_text(entry.get("author")) or "") or None
    raw_content = _full_content(entry)
    summary = _optional_text(entry.get("summary") or entry.get("description")) or ""
    body_xhtml = clean_to_xhtml(raw_content or summary, url)
    return Item(
        key=item_key(feed.id, source_item_id, url, title, published),
        source_id=feed.id,
        source_name=feed.name,
        source_priority=feed.priority,
        source_item_id=source_item_id,
        canonical_url=url,
        title=title,
        author=author,
        published_at=published,
        first_seen_at=now,
        body_xhtml=body_xhtml,
        has_full_feed_content=bool(raw_content),
        estimated_reading_minutes=estimate_reading_minutes(body_xhtml),
        image=(
            select_feed_image(entry, url, feed.url, feed.trusted_image_hosts)
            or select_image(raw_content or summary, url, feed.url, feed.trusted_image_hosts)
        ),
        section=feed.section,
        language=feed.language,
    )


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("article URL must use http or https and include a host")
    hostname = (parts.hostname or "").lower()
    port = parts.port
    if ":" in hostname:
        hostname = f"[{hostname}]"
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        hostname = f"{hostname}:{port}"
    path = quote(parts.path or "/", safe="/:@!$&'()*+,;=-._~%")
    return urlunsplit((scheme, hostname, path, parts.query, ""))


def item_key(
    source_id: str,
    source_item_id: str | None,
    canonical_url: str | None,
    title: str,
    published_at: datetime | None,
) -> str:
    if source_item_id:
        identity = f"guid\0{source_id}\0{source_item_id.strip()}"
    elif canonical_url:
        identity = f"url\0{canonical_url}"
    else:
        day = published_at.date().isoformat() if published_at else "undated"
        normalized_title = " ".join(title.casefold().split())
        identity = f"fallback\0{source_id}\0{day}\0{normalized_title}"
    return hashlib.sha256(identity.encode()).hexdigest()


def _entry_datetime(entry: feedparser.FeedParserDict) -> datetime | None:
    value = entry.get("published_parsed") or entry.get("updated_parsed")
    if not value:
        return None
    try:
        return datetime.fromtimestamp(calendar.timegm(value), UTC)
    except (OverflowError, TypeError, ValueError):
        return None


def _full_content(entry: feedparser.FeedParserDict) -> str:
    content = entry.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and _optional_text(part.get("value")):
                return str(part["value"])
    return ""


def _optional_text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _plain_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()
