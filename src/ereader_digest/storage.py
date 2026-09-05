from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

from .feeds import FeedResult, SourceState
from .models import Item

_SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    etag TEXT,
    last_modified TEXT,
    feed_body BLOB,
    last_fetched_at TEXT NOT NULL,
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS items (
    item_key TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_item_id TEXT,
    canonical_url TEXT,
    title TEXT NOT NULL,
    author TEXT,
    published_at TEXT,
    first_seen_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    FOREIGN KEY(source_id) REFERENCES sources(id)
);
CREATE INDEX IF NOT EXISTS items_source_id ON items(source_id);
"""


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(_SCHEMA)
        if "feed_body" not in {
            row["name"] for row in self.connection.execute("PRAGMA table_info(sources)")
        }:
            self.connection.execute("ALTER TABLE sources ADD COLUMN feed_body BLOB")

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if exc is None:
            self.connection.commit()
        else:
            self.connection.rollback()
        self.close()

    def source_states(self) -> dict[str, SourceState]:
        return {
            row["id"]: SourceState(
                row["url"], row["etag"], row["last_modified"], row["feed_body"]
            )
            for row in self.connection.execute(
                "SELECT id, url, etag, last_modified, feed_body FROM sources"
            )
        }

    def save_feed_result(self, result: FeedResult, now: datetime) -> None:
        self.connection.execute(
            """
            INSERT INTO sources(
                id, url, etag, last_modified, feed_body, last_fetched_at, last_error
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                url=excluded.url,
                etag=COALESCE(excluded.etag, sources.etag),
                last_modified=COALESCE(excluded.last_modified, sources.last_modified),
                feed_body=COALESCE(excluded.feed_body, sources.feed_body),
                last_fetched_at=excluded.last_fetched_at,
                last_error=excluded.last_error
            """,
            (
                result.feed.id,
                result.feed.url,
                result.etag,
                result.last_modified,
                result.body,
                now.isoformat(),
                result.error,
            ),
        )

    def apply_first_seen(self, items: tuple[Item, ...]) -> tuple[Item, ...]:
        from dataclasses import replace

        if not items:
            return items
        placeholders = ",".join("?" for _ in items)
        rows = self.connection.execute(
            f"SELECT item_key, first_seen_at FROM items WHERE item_key IN ({placeholders})",
            [item.key for item in items],
        )
        existing = {
            row["item_key"]: datetime.fromisoformat(row["first_seen_at"]) for row in rows
        }
        return tuple(
            replace(item, first_seen_at=existing.get(item.key, item.first_seen_at))
            for item in items
        )

    def save_items(self, items: tuple[Item, ...]) -> None:
        self.connection.executemany(
            """
            INSERT INTO items(
                item_key, source_id, source_item_id, canonical_url, title, author,
                published_at, first_seen_at, content_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_key) DO UPDATE SET
                source_item_id=excluded.source_item_id,
                canonical_url=excluded.canonical_url,
                title=excluded.title,
                author=excluded.author,
                published_at=excluded.published_at,
                content_hash=excluded.content_hash
            """,
            (
                (
                    item.key,
                    item.source_id,
                    item.source_item_id,
                    item.canonical_url,
                    item.title,
                    item.author,
                    item.published_at.isoformat() if item.published_at else None,
                    item.first_seen_at.isoformat(),
                    hashlib.sha256(item.body_xhtml.encode()).hexdigest(),
                )
                for item in items
            ),
        )
