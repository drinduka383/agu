"""Unified atomic SQLite state store for feed cache, continuity, and edition ledger."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .continuity import merge_update_claims, title_tokens, token_jaccard, update_fingerprint
from .feeds import FeedResult, SourceState

STATE_SNAPSHOT_SCHEMA = 2
_TRACKING_PARAMS = frozenset({
    "fbclid", "gclid", "yclid", "mc_cid", "mc_eid", "igshid", "si", "ref", "ref_src",
})


@lru_cache(maxsize=4096)
def dedupe_url_key(url: str | None) -> str | None:
    """Normalize a URL for cross-provider dedupe by stripping tracking query params and www."""
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        return None
    host = parts.hostname.lower().rstrip(".").removeprefix("www.")
    path = (parts.path or "/").rstrip("/") or "/"
    kept = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.casefold().startswith("utm_") and k.casefold() not in _TRACKING_PARAMS
    ]
    kept.sort()
    return urlunsplit(("https", host, path, urlencode(kept), ""))

_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS feed_cache (
    feed_id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    etag TEXT,
    last_modified TEXT,
    feed_body BLOB,
    last_fetched_at TEXT NOT NULL,
    last_error TEXT,
    item_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS published_stories (
    story_key TEXT PRIMARY KEY,
    canonical_url TEXT,
    doi TEXT,
    title TEXT NOT NULL,
    language TEXT,
    provider TEXT NOT NULL,
    published_at TEXT,
    first_published_in TEXT NOT NULL,
    last_published_in TEXT NOT NULL,
    update_fingerprint TEXT NOT NULL,
    update_claims_json TEXT NOT NULL,
    source_urls_json TEXT NOT NULL,
    title_tokens_json TEXT NOT NULL,
    content_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_published_canonical_url ON published_stories(canonical_url);
CREATE INDEX IF NOT EXISTS idx_published_doi ON published_stories(doi);
CREATE INDEX IF NOT EXISTS idx_published_last_in ON published_stories(last_published_in);

CREATE TABLE IF NOT EXISTS editions (
    edition_id TEXT PRIMARY KEY,
    issue_date TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    title TEXT NOT NULL,
    epub_path TEXT NOT NULL,
    epub_sha256 TEXT NOT NULL,
    snapshot_dir TEXT NOT NULL,
    reading_seconds INTEGER NOT NULL,
    story_count INTEGER NOT NULL,
    kagi_batch_id TEXT,
    kagi_batch_created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_editions_generated ON editions(generated_at);

CREATE TABLE IF NOT EXISTS edition_stories (
    edition_id TEXT NOT NULL REFERENCES editions(edition_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    story_key TEXT NOT NULL,
    section TEXT NOT NULL,
    title TEXT NOT NULL,
    provider TEXT NOT NULL,
    language TEXT,
    reading_seconds INTEGER NOT NULL,
    PRIMARY KEY (edition_id, position)
);
"""


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def match_prior_story(
    prior_snapshot: dict[str, Any],
    *,
    story_key: str,
    canonical_url: str | None,
    doi: str | None,
    source_urls: tuple[str, ...],
    title: str,
    now: datetime,
    title_window_days: int = 7,
) -> tuple[str, dict[str, Any], str] | None:
    """Return (prior_story_key, prior_record, match_reason) if previously published."""
    stories = prior_snapshot.get("stories")
    if not isinstance(stories, dict) or not stories:
        return None
    if story_key in stories:
        return story_key, stories[story_key], "story_key"

    norm_doi = doi.casefold() if doi else None
    url_set = {norm for url in (canonical_url, *source_urls) if (norm := dedupe_url_key(url))}
    candidate_tokens = title_tokens(title)
    cutoff = now.astimezone(UTC) - timedelta(days=title_window_days)

    if norm_doi:
        for prior_key, record in stories.items():
            if isinstance(record, dict) and str(record.get("doi") or "").casefold() == norm_doi:
                return prior_key, record, "doi"

    if url_set:
        for prior_key, record in stories.items():
            if not isinstance(record, dict):
                continue
            prior_urls = {
                norm
                for raw in (record.get("canonical_url"), *record.get("source_urls", ()))
                if (norm := dedupe_url_key(raw))
            }
            if url_set & prior_urls:
                return prior_key, record, "url"

    if len(candidate_tokens) >= 3:
        best: tuple[float, str, dict[str, Any]] | None = None
        for prior_key, record in stories.items():
            if not isinstance(record, dict):
                continue
            last_in = _parse_dt(record.get("last_published_in"))
            if last_in is not None and last_in < cutoff:
                continue
            prior_tokens = frozenset(record.get("title_tokens", ()))
            if not prior_tokens:
                prior_tokens = title_tokens(str(record.get("title") or ""))
            shared = len(candidate_tokens & prior_tokens)
            if shared < 3:
                continue
            score = token_jaccard(candidate_tokens, prior_tokens)
            if score >= 0.65 and (best is None or score > best[0]):
                best = (score, prior_key, record)
        if best is not None:
            return best[1], best[2], "title_similarity"
    return None


class AguState:
    """SQLite WAL state store for feed conditional-GET cache, continuity, and editions."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, timeout=15.0)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA busy_timeout = 5000")
        self.connection.executescript(_SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> AguState:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if exc is None:
            self.connection.commit()
        else:
            self.connection.rollback()
        self.close()

    def source_states(self) -> dict[str, SourceState]:
        rows = self.connection.execute(
            "SELECT feed_id, url, etag, last_modified, feed_body FROM feed_cache"
        )
        return {
            row["feed_id"]: SourceState(
                url=row["url"],
                etag=row["etag"],
                last_modified=row["last_modified"],
                body=row["feed_body"],
            )
            for row in rows
        }

    def save_feed_results(self, results: tuple[FeedResult, ...], now: datetime) -> None:
        timestamp = now.astimezone(UTC).isoformat()
        with self.connection:
            for result in results:
                self.connection.execute(
                    """
                    INSERT INTO feed_cache(
                        feed_id, url, etag, last_modified, feed_body,
                        last_fetched_at, last_error, item_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(feed_id) DO UPDATE SET
                        url=excluded.url,
                        etag=COALESCE(excluded.etag, feed_cache.etag),
                        last_modified=COALESCE(excluded.last_modified, feed_cache.last_modified),
                        feed_body=COALESCE(excluded.feed_body, feed_cache.feed_body),
                        last_fetched_at=excluded.last_fetched_at,
                        last_error=excluded.last_error,
                        item_count=excluded.item_count
                    """,
                    (
                        result.feed.id,
                        result.feed.url,
                        result.etag,
                        result.last_modified,
                        result.body,
                        timestamp,
                        result.error,
                        len(result.items),
                    ),
                )

    def continuity_snapshot(self) -> dict[str, Any]:
        stories: dict[str, dict[str, Any]] = {}
        rows = self.connection.execute(
            """
            SELECT story_key, canonical_url, doi, title, language, provider,
                   published_at, first_published_in, last_published_in,
                   update_fingerprint, update_claims_json, source_urls_json,
                   title_tokens_json, content_hash
            FROM published_stories
            ORDER BY story_key
            """
        )
        for row in rows:
            stories[row["story_key"]] = {
                "story_key": row["story_key"],
                "canonical_url": row["canonical_url"],
                "doi": row["doi"],
                "title": row["title"],
                "language": row["language"],
                "provider": row["provider"],
                "published_at": row["published_at"],
                "first_published_in": row["first_published_in"],
                "last_published_in": row["last_published_in"],
                "update_fingerprint": row["update_fingerprint"],
                "update_claims": json.loads(row["update_claims_json"]),
                "source_urls": json.loads(row["source_urls_json"]),
                "title_tokens": json.loads(row["title_tokens_json"]),
                "content_hash": row["content_hash"],
            }
        return {"schema": STATE_SNAPSHOT_SCHEMA, "stories": stories}

    def record_edition(
        self,
        *,
        edition_id: str,
        issue_date: str,
        generated_at: datetime,
        title: str,
        epub_path: Path,
        epub_sha256: str,
        snapshot_dir: Path,
        reading_seconds: int,
        stories: list[dict[str, Any]],
        kagi_batch_id: str | None = None,
        kagi_batch_created_at: str | None = None,
    ) -> None:
        timestamp = generated_at.astimezone(UTC).isoformat()
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO editions(
                    edition_id, issue_date, generated_at, title, epub_path,
                    epub_sha256, snapshot_dir, reading_seconds, story_count,
                    kagi_batch_id, kagi_batch_created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(edition_id) DO UPDATE SET
                    epub_path=excluded.epub_path,
                    epub_sha256=excluded.epub_sha256,
                    snapshot_dir=excluded.snapshot_dir,
                    reading_seconds=excluded.reading_seconds,
                    story_count=excluded.story_count
                """,
                (
                    edition_id,
                    issue_date,
                    timestamp,
                    title,
                    str(epub_path.resolve()),
                    epub_sha256,
                    str(snapshot_dir.resolve()),
                    reading_seconds,
                    len(stories),
                    kagi_batch_id,
                    kagi_batch_created_at,
                ),
            )
            self.connection.execute("DELETE FROM edition_stories WHERE edition_id = ?", (edition_id,))
            for position, story in enumerate(stories, start=1):
                key = str(story["story_key"])
                self.connection.execute(
                    """
                    INSERT INTO edition_stories(
                        edition_id, position, story_key, section, title,
                        provider, language, reading_seconds
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        edition_id,
                        position,
                        key,
                        str(story["section"]),
                        str(story["title"]),
                        str(story["provider"]),
                        story.get("language"),
                        int(story["reading_seconds"]),
                    ),
                )
                existing = self.connection.execute(
                    """
                    SELECT first_published_in, update_claims_json, source_urls_json
                    FROM published_stories WHERE story_key = ?
                    """,
                    (key,),
                ).fetchone()
                prior_claims = json.loads(existing["update_claims_json"]) if existing else []
                merged_claims = merge_update_claims(prior_claims, list(story.get("update_claims", ())))
                prior_urls = json.loads(existing["source_urls_json"]) if existing else []
                merged_urls = sorted({
                    *(str(u) for u in prior_urls if u),
                    *(str(u) for u in story.get("source_urls", ()) if u),
                    *([str(story["canonical_url"])] if story.get("canonical_url") else []),
                })
                first_in = existing["first_published_in"] if existing else timestamp
                tokens = sorted(title_tokens(str(story["title"])))
                fingerprint = update_fingerprint(merged_claims)
                content_hash = str(
                    story.get("content_hash")
                    or hashlib.sha256(str(story["title"]).encode("utf-8")).hexdigest()
                )
                self.connection.execute(
                    """
                    INSERT INTO published_stories(
                        story_key, canonical_url, doi, title, language, provider,
                        published_at, first_published_in, last_published_in,
                        update_fingerprint, update_claims_json, source_urls_json,
                        title_tokens_json, content_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(story_key) DO UPDATE SET
                        canonical_url=COALESCE(excluded.canonical_url, published_stories.canonical_url),
                        doi=COALESCE(excluded.doi, published_stories.doi),
                        title=excluded.title,
                        language=COALESCE(excluded.language, published_stories.language),
                        provider=excluded.provider,
                        published_at=COALESCE(excluded.published_at, published_stories.published_at),
                        last_published_in=excluded.last_published_in,
                        update_fingerprint=excluded.update_fingerprint,
                        update_claims_json=excluded.update_claims_json,
                        source_urls_json=excluded.source_urls_json,
                        title_tokens_json=excluded.title_tokens_json,
                        content_hash=excluded.content_hash
                    """,
                    (
                        key,
                        story.get("canonical_url"),
                        story.get("doi"),
                        str(story["title"]),
                        story.get("language"),
                        str(story["provider"]),
                        story.get("published_at"),
                        first_in,
                        timestamp,
                        fingerprint,
                        json.dumps(merged_claims, ensure_ascii=False, sort_keys=True),
                        json.dumps(merged_urls, ensure_ascii=False),
                        json.dumps(tokens, ensure_ascii=False),
                        content_hash,
                    ),
                )

    def import_legacy_history(self, history_json_path: Path) -> int:
        """Import schema-1 history.json records into SQLite idempotently."""
        data = json.loads(Path(history_json_path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("stories"), dict):
            raise ValueError(f"unsupported legacy history format: {history_json_path}")
        imported = 0
        with self.connection:
            for story_key, row in data["stories"].items():
                if not isinstance(row, dict) or not row.get("title"):
                    continue
                exists = self.connection.execute(
                    "SELECT 1 FROM published_stories WHERE story_key = ?", (story_key,)
                ).fetchone()
                if exists:
                    continue
                urls = [str(u) for u in row.get("source_urls", ()) if isinstance(u, str) and u]
                claims = [c for c in row.get("update_claims", ()) if isinstance(c, dict)]
                published_in = str(row.get("published_in") or datetime.now(UTC).isoformat())
                tokens = sorted(title_tokens(str(row["title"])))
                fingerprint = str(row.get("update_fingerprint") or update_fingerprint(claims))
                self.connection.execute(
                    """
                    INSERT INTO published_stories(
                        story_key, canonical_url, doi, title, language, provider,
                        published_at, first_published_in, last_published_in,
                        update_fingerprint, update_claims_json, source_urls_json,
                        title_tokens_json, content_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        story_key,
                        urls[0] if urls else None,
                        None,
                        str(row["title"]),
                        None,
                        "legacy",
                        None,
                        published_in,
                        published_in,
                        fingerprint,
                        json.dumps(claims, ensure_ascii=False, sort_keys=True),
                        json.dumps(sorted(set(urls)), ensure_ascii=False),
                        json.dumps(tokens, ensure_ascii=False),
                        hashlib.sha256(str(row["title"]).encode("utf-8")).hexdigest(),
                    ),
                )
                imported += 1
        return imported

    def status_summary(self, *, limit: int = 10) -> dict[str, Any]:
        story_count = int(self.connection.execute("SELECT COUNT(*) FROM published_stories").fetchone()[0])
        edition_count = int(self.connection.execute("SELECT COUNT(*) FROM editions").fetchone()[0])
        editions = [
            dict(row)
            for row in self.connection.execute(
                """
                SELECT edition_id, issue_date, generated_at, title, epub_path,
                       reading_seconds, story_count, kagi_batch_id, kagi_batch_created_at
                FROM editions
                ORDER BY generated_at DESC
                LIMIT ?
                """,
                (limit,),
            )
        ]
        feeds = [
            dict(row)
            for row in self.connection.execute(
                """
                SELECT feed_id, url, last_fetched_at, last_error, item_count
                FROM feed_cache
                ORDER BY feed_id
                """
            )
        ]
        return {
            "database": str(self.path.resolve()),
            "edition_count": edition_count,
            "published_story_count": story_count,
            "recent_editions": editions,
            "feeds": feeds,
        }
