"""Self-hosted native Kobo Sync server for agu (zero Calibre dependency).

Implements Kobo Nickel's sync wire protocol directly on top of a small SQLite
store of validated agu EPUBs, with optional pass-through proxying to
``storeapi.kobo.com`` so normal Kobo account and purchased-book sync keep
working. Designed to run locally on a Raspberry Pi, laptop, or VPS behind
trusted HTTPS (e.g. Tailscale Funnel or Caddy) with no device certificate
modifications.
"""
from __future__ import annotations

import argparse
import base64
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, date, datetime
import hashlib
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit
import uuid
from xml.etree import ElementTree as ET
import zipfile

import httpx

from .cover import (
    COVER_STYLES,
    extract_cover_info,
    format_description,
    format_display_date,
    render_cover_jpeg as _render_editorial_cover_jpeg,
)
from .epub import _validate_epub
from .kepub import epub_to_kepub_bytes

MAX_BYTES = 25 * 1024 * 1024
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")

_AGU_UUID_NAMESPACE = uuid.UUID("6f7a9c18-5f8d-4f63-9f25-3c1a6e82b4d1")
_TOKEN_RE = re.compile(r"^[a-f0-9]{32,64}\Z")
_REDACT_TOKEN_RE = re.compile(r"(?i)/kobo/[a-f0-9]{16,128}")
_SYNC_PREFIX = "AGU."
_SYNC_PAGE_LIMIT = 50
_MAX_BODY_BYTES = 2_000_000
_DUMMY_CATEGORY_ID = "00000000-0000-0000-0000-000000000001"
_KOBO_STORE_ORIGIN = "https://storeapi.kobo.com"
_KOBO_CDN_ORIGIN = "https://cdn.kobo.com"

_FORWARD_REQUEST_HEADERS = frozenset({"authorization", "user-agent", "accept", "accept-language", "content-type"})
_HOP_BY_HOP_HEADERS = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-encoding", "content-length",
})

_FALLBACK_RESOURCES: dict[str, object] = {
    "account_page": "https://www.kobo.com/account/settings",
    "add_device": f"{_KOBO_STORE_ORIGIN}/v1/user/add-device",
    "add_entitlement": f"{_KOBO_STORE_ORIGIN}/v1/library/{{RevisionIds}}",
    "affiliaterequest": f"{_KOBO_STORE_ORIGIN}/v1/affiliate",
    "assets": f"{_KOBO_STORE_ORIGIN}/v1/assets",
    "delete_entitlement": f"{_KOBO_STORE_ORIGIN}/v1/library/{{Ids}}",
    "delete_tag": f"{_KOBO_STORE_ORIGIN}/v1/library/tags/{{TagId}}",
    "delete_tag_items": f"{_KOBO_STORE_ORIGIN}/v1/library/tags/{{TagId}}/items/delete",
    "device_auth": f"{_KOBO_STORE_ORIGIN}/v1/auth/device",
    "device_refresh": f"{_KOBO_STORE_ORIGIN}/v1/auth/refresh",
    "dictionary_host": "https://ereaderfiles.kobo.com",
    "discovery_host": "https://discovery.kobobooks.com",
    "eula_page": "https://www.kobo.com/termsofuse?style=onestore",
    "exchange_auth": f"{_KOBO_STORE_ORIGIN}/v1/auth/exchange",
    "get_download_keys": f"{_KOBO_STORE_ORIGIN}/v1/library/downloadkeys",
    "get_download_link": f"{_KOBO_STORE_ORIGIN}/v1/library/downloadlink",
    "get_tests_request": f"{_KOBO_STORE_ORIGIN}/v1/analytics/gettests",
    "help_page": "https://www.kobo.com/help",
    "image_host": "//cdn.kobo.com/book-images/",
    "image_url_quality_template": "https://cdn.kobo.com/book-images/{ImageId}/{Width}/{Height}/{Quality}/{IsGreyscale}/image.jpg",
    "image_url_template": "https://cdn.kobo.com/book-images/{ImageId}/{Width}/{Height}/false/image.jpg",
    "library_book": f"{_KOBO_STORE_ORIGIN}/v1/user/library/books/{{LibraryItemId}}",
    "library_items": f"{_KOBO_STORE_ORIGIN}/v1/user/library",
    "library_metadata": f"{_KOBO_STORE_ORIGIN}/v1/library/{{Ids}}/metadata",
    "library_search": f"{_KOBO_STORE_ORIGIN}/v1/library/search",
    "library_sync": f"{_KOBO_STORE_ORIGIN}/v1/library/sync",
    "oauth_host": "https://oauth.kobo.com",
    "post_analytics_event": f"{_KOBO_STORE_ORIGIN}/v1/analytics/event",
    "privacy_page": "https://www.kobo.com/privacypolicy?style=onestore",
    "reading_services_host": "https://readingservices.kobo.com",
    "reading_state": f"{_KOBO_STORE_ORIGIN}/v1/library/{{Ids}}/state",
    "sign_in_page": "https://auth.kobobooks.com/ActivateOnWeb",
    "store_home": "www.kobo.com/{region}/{language}",
    "store_host": "www.kobo.com",
    "tag_items": f"{_KOBO_STORE_ORIGIN}/v1/library/tags/{{TagId}}/Items",
    "tags": f"{_KOBO_STORE_ORIGIN}/v1/library/tags",
    "use_one_store": "True",
    "user_profile": f"{_KOBO_STORE_ORIGIN}/v1/user/profile",
    "user_wishlist": f"{_KOBO_STORE_ORIGIN}/v1/user/wishlist",
    "userguide_host": "https://ereaderfiles.kobo.com",
}

_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS editions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL UNIQUE,
    profile TEXT NOT NULL,
    issue_date TEXT NOT NULL,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    language TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    filename TEXT NOT NULL,
    published_at TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    removed INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS editions_identity ON editions(profile, issue_date, sha256);
CREATE TABLE IF NOT EXISTS reading_states (
    book_id TEXT PRIMARY KEY,
    state_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(book_id) REFERENCES editions(book_id)
);
CREATE TABLE IF NOT EXISTS kobo_tags (
    tag_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS kobo_tag_items (
    tag_id TEXT NOT NULL,
    book_id TEXT NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (tag_id, book_id)
);
"""

_INSERT_EDITION_SQL = """
INSERT INTO editions(
    book_id, profile, issue_date, title, author, language,
    sha256, size_bytes, filename, published_at, modified_at, removed, pinned
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


@dataclass(frozen=True, slots=True)
class SyncToken:
    seq: int = 0
    kobo: str = ""

    def encode(self) -> str:
        raw = json.dumps({"seq": self.seq, "kobo": self.kobo}, separators=(",", ":")).encode("utf-8")
        return _SYNC_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii")

    @classmethod
    def decode(cls, header: str | None) -> SyncToken:
        if not header or not header.strip():
            return cls()
        value = header.strip()
        if value.startswith(_SYNC_PREFIX):
            try:
                payload = value[len(_SYNC_PREFIX):]
                data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode("utf-8"))
                return cls(seq=max(0, int(data.get("seq", 0))), kobo=str(data.get("kobo", "") or ""))
            except (ValueError, TypeError, KeyError, UnicodeError):
                return cls()
        if "." in value:
            return cls(seq=0, kobo=value)
        try:
            decoded = json.loads(base64.b64decode(value + "=" * (-len(value) % 4)).decode("utf-8"))
            if raw_kobo := str(decoded.get("data", {}).get("raw_kobo_store_token", "") or ""):
                return cls(seq=0, kobo=raw_kobo)
        except (ValueError, TypeError, AttributeError, UnicodeError):
            pass
        return cls()


@dataclass(frozen=True, slots=True)
class PublishedEdition:
    seq: int
    book_id: str
    profile: str
    issue_date: str
    title: str
    author: str
    language: str
    sha256: str
    size_bytes: int
    filename: str
    published_at: str
    modified_at: str
    removed: bool
    pinned: bool = False


class _LRUCache:
    def __init__(self, maxsize: int) -> None:
        self._maxsize = maxsize
        self._data: OrderedDict[Any, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get_or_compute(self, key: Any, compute: Callable[[], bytes]) -> bytes:
        with self._lock:
            if (cached := self._data.get(key)) is not None:
                self._data.move_to_end(key)
                return cached
        value = compute()
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)
        return value


def redact_secrets(text: str) -> str:
    return _REDACT_TOKEN_RE.sub("/kobo/[redacted]", text)


def _iso_utc(dt: datetime | None = None) -> str:
    return (dt or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dedupe_shelf_title(title: str, author: str, issue_date: str) -> str:
    """Avoid repeating the publication author in the Kobo shelf title."""
    clean, author_clean = (title or "").strip(), (author or "").strip()
    if not clean:
        return format_display_date(issue_date)
    if author_clean:
        low_title, low_author = clean.casefold(), author_clean.casefold()
        if low_title == low_author:
            return format_display_date(issue_date)
        for sep in (" — ", " – ", " - ", ": "):
            prefix = low_author + sep
            if low_title.startswith(prefix) and (remainder := clean[len(prefix):].strip()):
                return remainder
    return clean


def _extract_epub_metadata(path: Path, fallback_title: str) -> tuple[str, str]:
    ns = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
    with zipfile.ZipFile(path) as archive:
        package = ET.fromstring(archive.read("EPUB/package.opf"))
    title = (package.findtext("opf:metadata/dc:title", namespaces=ns) or "").strip() or fallback_title
    raw_lang = (package.findtext("opf:metadata/dc:language", namespaces=ns) or "en").strip()
    language = raw_lang.split("-", 1)[0].lower() if raw_lang else "en"
    return title, (language if re.fullmatch(r"[a-z]{2,3}", language) else "en")


def _private_write_new(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())


def _parse_json_obj(body: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(body.decode("utf-8")) if body else {}
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, UnicodeError):
        return {}


class KoboSyncStore:
    """Thread-safe SQLite-backed store of immutable agu EPUBs and reading states."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.books_dir = self.root / "books"
        self.db_path = self.root / "kobo-sync.sqlite3"
        self.token_path = self.root / "token"
        self._lock = threading.Lock()
        self.books_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(editions)")}
            if "pinned" not in cols:
                conn.execute("ALTER TABLE editions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        return conn

    def ensure_token(self) -> str:
        """Return the store's bearer token, creating a new 128-bit hex token once."""
        if self.token_path.is_file():
            return self.read_token()
        token = secrets.token_hex(16)
        _private_write_new(self.token_path, token + "\n")
        return token

    def read_token(self) -> str:
        token = self.token_path.read_text(encoding="utf-8").strip()
        if not _TOKEN_RE.fullmatch(token):
            raise ValueError("invalid Kobo sync token file (expected 32-64 lowercase hex characters)")
        return token

    def publish(
        self,
        epub_path: Path,
        *,
        profile: str = "default",
        day: str | None = None,
        title: str | None = None,
        author: str = "agu",
    ) -> PublishedEdition:
        """Validate, immutably copy, and idempotently register an EPUB for Kobo Sync."""
        if not SLUG.fullmatch(profile):
            raise ValueError("profile must be a lowercase slug (letters, digits, hyphens)")
        issue_date = day or datetime.now(UTC).date().isoformat()
        if date.fromisoformat(issue_date).isoformat() != issue_date:
            raise ValueError("date must be YYYY-MM-DD")

        source = Path(epub_path)
        if not source.is_file():
            raise FileNotFoundError(f"EPUB not found: {source}")
        size = source.stat().st_size
        if size <= 0 or size > MAX_BYTES:
            raise ValueError(f"EPUB size must be between 1 and {MAX_BYTES} bytes")

        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.books_dir, prefix=".publish-", suffix=".tmp", delete=False) as out:
                temporary = Path(out.name)
                hasher, total = hashlib.sha256(), 0
                with source.open("rb") as incoming:
                    while chunk := incoming.read(65536):
                        total += len(chunk)
                        if total > MAX_BYTES:
                            raise ValueError(f"EPUB exceeds {MAX_BYTES} bytes")
                        out.write(chunk)
                        hasher.update(chunk)
                out.flush()
                os.fsync(out.fileno())
            _validate_epub(temporary)
            digest = hasher.hexdigest()
            extracted_title, language = _extract_epub_metadata(temporary, format_display_date(issue_date))
            final_title = (title or "").strip() or _dedupe_shelf_title(extracted_title, author, issue_date)
            filename = f"{issue_date}-{digest}.epub"
            target = self.books_dir / filename
            if target.exists():
                if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                    raise ValueError("existing stored EPUB copy has mismatched checksum")
            else:
                temporary.replace(target)
                temporary = None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

        book_id = str(uuid.uuid5(_AGU_UUID_NAMESPACE, f"{profile}:{issue_date}:{digest}"))
        now_iso = _iso_utc()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM editions WHERE profile = ? AND issue_date = ? AND sha256 = ?",
                (profile, issue_date, digest),
            ).fetchone()
            if existing is not None:
                if not existing["removed"]:
                    return self._row_to_edition(existing)
                old_id = str(existing["book_id"])
                conn.execute("DELETE FROM reading_states WHERE book_id = ?", (old_id,))
                conn.execute("DELETE FROM editions WHERE book_id = ?", (old_id,))
                book_id = str(uuid.uuid5(_AGU_UUID_NAMESPACE, f"{profile}:{issue_date}:{digest}:republish:{secrets.token_hex(8)}"))
            conn.execute(
                _INSERT_EDITION_SQL,
                (book_id, profile, issue_date, final_title, author, language, digest, total, filename, now_iso, now_iso, 0, 0),
            )
            return self._row_to_edition(conn.execute("SELECT * FROM editions WHERE book_id = ?", (book_id,)).fetchone())

    def mark_removed(self, book_id: str) -> bool:
        now_iso = _iso_utc()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT * FROM editions WHERE book_id = ?", (book_id,)).fetchone()
            if existing is None:
                return False
            # Re-insert at a new seq so incremental sync delivers IsRemoved=True.
            for tbl in ("reading_states", "kobo_tag_items", "editions"):
                conn.execute(f"DELETE FROM {tbl} WHERE book_id = ?", (book_id,))
            conn.execute(
                _INSERT_EDITION_SQL,
                (
                    existing["book_id"], existing["profile"], existing["issue_date"],
                    existing["title"], existing["author"], existing["language"],
                    existing["sha256"], existing["size_bytes"], existing["filename"],
                    existing["published_at"], now_iso, 1, 0,
                ),
            )
            return True

    def resolve_edition(self, identifier: str, *, include_removed: bool = False) -> PublishedEdition | None:
        """Resolve an edition by exact book_id, unique book_id prefix, or YYYY-MM-DD issue_date."""
        key = (identifier or "").strip()
        if not key:
            return None
        clause = "" if include_removed else "AND removed = 0"
        with self._connect() as conn:
            if row := conn.execute(f"SELECT * FROM editions WHERE book_id = ? {clause}", (key,)).fetchone():
                return self._row_to_edition(row)
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", key):
                if row := conn.execute(f"SELECT * FROM editions WHERE issue_date = ? {clause} ORDER BY seq DESC LIMIT 1", (key,)).fetchone():
                    return self._row_to_edition(row)
            rows = conn.execute(f"SELECT * FROM editions WHERE book_id LIKE ? {clause} ORDER BY seq DESC LIMIT 2", (key + "%",)).fetchall()
            return self._row_to_edition(rows[0]) if len(rows) == 1 else None

    def set_pinned(self, identifier: str, pinned: bool) -> PublishedEdition | None:
        """Pin (save) or unpin an active edition so auto-pruning never removes saved issues."""
        edition = self.resolve_edition(identifier, include_removed=False)
        if edition is None:
            return None
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE editions SET pinned = ?, modified_at = ? WHERE book_id = ? AND removed = 0",
                (int(pinned), _iso_utc(), edition.book_id),
            )
            row = conn.execute("SELECT * FROM editions WHERE book_id = ?", (edition.book_id,)).fetchone()
        return self._row_to_edition(row) if row else None

    def restore(self, identifier: str, *, pin: bool = True) -> PublishedEdition | None:
        """Restore a removed edition whose EPUB copy still exists on disk and re-deliver it to Kobo."""
        edition = self.resolve_edition(identifier, include_removed=True)
        if edition is None:
            return None
        if not edition.removed:
            return self.set_pinned(edition.book_id, True) if pin else edition
        path = (self.books_dir / edition.filename).resolve()
        if path.parent != self.books_dir or not path.is_file():
            return None
        restored = self.publish(path, profile=edition.profile, day=edition.issue_date, title=edition.title, author=edition.author)
        return (self.set_pinned(restored.book_id, True) or restored) if pin else restored

    @staticmethod
    def _pin_tag_books(conn: sqlite3.Connection, tag_id: str, book_ids: list[str] | tuple[str, ...], now_iso: str) -> list[str]:
        matched: list[str] = []
        for bid in book_ids:
            if conn.execute("SELECT 1 FROM editions WHERE book_id = ? AND removed = 0", (bid,)).fetchone():
                conn.execute("INSERT OR IGNORE INTO kobo_tag_items(tag_id, book_id, added_at) VALUES (?, ?, ?)", (tag_id, bid, now_iso))
                conn.execute("UPDATE editions SET pinned = 1, modified_at = ? WHERE book_id = ?", (now_iso, bid))
                matched.append(bid)
        return matched

    @staticmethod
    def _unpin_if_untagged(conn: sqlite3.Connection, book_id: str, now_iso: str) -> None:
        if conn.execute("SELECT 1 FROM kobo_tag_items WHERE book_id = ? LIMIT 1", (book_id,)).fetchone() is None:
            conn.execute("UPDATE editions SET pinned = 0, modified_at = ? WHERE book_id = ?", (now_iso, book_id))

    def create_tag(self, name: str, book_ids: list[str] | tuple[str, ...] = ()) -> tuple[str, list[str]]:
        """Create a local Kobo collection/tag and pin any matching local agu editions."""
        tag_id, now_iso = str(uuid.uuid4()), _iso_utc()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO kobo_tags(tag_id, name, created_at, modified_at, deleted) VALUES (?, ?, ?, ?, 0)",
                (tag_id, (name or "Saved").strip() or "Saved", now_iso, now_iso),
            )
            pinned_ids = self._pin_tag_books(conn, tag_id, book_ids, now_iso)
        return tag_id, pinned_ids

    def add_tag_items(self, tag_id: str, book_ids: list[str] | tuple[str, ...]) -> list[str]:
        """Record local agu editions added to a Kobo collection and pin them from auto-pruning."""
        now_iso = _iso_utc()
        with self._lock, self._connect() as conn:
            matched = self._pin_tag_books(conn, tag_id, book_ids, now_iso)
            if matched:
                conn.execute("UPDATE kobo_tags SET modified_at = ?, deleted = 0 WHERE tag_id = ?", (now_iso, tag_id))
        return matched

    def remove_tag_items(self, tag_id: str, book_ids: list[str] | tuple[str, ...]) -> list[str]:
        """Remove local agu editions from a Kobo collection; unpin when no collections remain."""
        now_iso, matched = _iso_utc(), []
        with self._lock, self._connect() as conn:
            for bid in book_ids:
                if conn.execute("SELECT 1 FROM editions WHERE book_id = ? AND removed = 0", (bid,)).fetchone() is None:
                    continue
                matched.append(bid)
                conn.execute("DELETE FROM kobo_tag_items WHERE tag_id = ? AND book_id = ?", (tag_id, bid))
                self._unpin_if_untagged(conn, bid, now_iso)
        return matched

    def delete_tag(self, tag_id: str) -> tuple[bool, int]:
        """Delete a Kobo collection locally and unpin books belonging to no remaining collection."""
        now_iso = _iso_utc()
        with self._lock, self._connect() as conn:
            had_local = conn.execute("SELECT 1 FROM kobo_tags WHERE tag_id = ?", (tag_id,)).fetchone() is not None
            item_rows = conn.execute("SELECT book_id FROM kobo_tag_items WHERE tag_id = ?", (tag_id,)).fetchall()
            if not had_local and not item_rows:
                return False, 0
            if had_local:
                conn.execute("UPDATE kobo_tags SET deleted = 1, modified_at = ? WHERE tag_id = ?", (now_iso, tag_id))
            conn.execute("DELETE FROM kobo_tag_items WHERE tag_id = ?", (tag_id,))
            for row in item_rows:
                self._unpin_if_untagged(conn, str(row["book_id"]), now_iso)
            return had_local, len(item_rows)

    def prune(self, keep_latest: int = 14, *, profile: str | None = None, delete_files: bool = False) -> list[PublishedEdition]:
        """Keep the newest N unpinned active editions (plus all pinned/saved editions)."""
        if type(keep_latest) is not int or keep_latest < 1:
            raise ValueError("keep_latest must be a positive integer")
        if profile is not None and not SLUG.fullmatch(profile):
            raise ValueError("profile must be a lowercase slug (letters, digits, hyphens)")
        with self._connect() as conn:
            sql = "SELECT * FROM editions WHERE removed = 0 AND pinned = 0"
            params: tuple[object, ...] = ()
            if profile is not None:
                sql += " AND profile = ?"
                params = (profile,)
            rows = conn.execute(sql + " ORDER BY issue_date DESC, seq DESC", params).fetchall()
        pruned = [ed for ed in (self._row_to_edition(r) for r in rows[keep_latest:]) if self.mark_removed(ed.book_id)]
        if delete_files and pruned:
            with self._connect() as conn:
                still_used = {r["filename"] for r in conn.execute("SELECT DISTINCT filename FROM editions WHERE removed = 0")}
            for ed in pruned:
                if ed.filename not in still_used:
                    candidate = (self.books_dir / ed.filename).resolve()
                    if candidate.parent == self.books_dir:
                        candidate.unlink(missing_ok=True)
        return pruned

    def list_editions(self, *, include_removed: bool = False) -> list[PublishedEdition]:
        sql = "SELECT * FROM editions" + ("" if include_removed else " WHERE removed = 0") + " ORDER BY seq DESC"
        with self._connect() as conn:
            return [self._row_to_edition(r) for r in conn.execute(sql).fetchall()]

    def get_edition(self, book_id: str) -> PublishedEdition | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM editions WHERE book_id = ? AND removed = 0", (book_id,)).fetchone()
        return self._row_to_edition(row) if row else None

    def changes_since(self, seq: int, *, limit: int = _SYNC_PAGE_LIMIT) -> tuple[list[PublishedEdition], bool]:
        with self._connect() as conn:
            if seq == 0:
                rows = conn.execute("SELECT * FROM editions WHERE removed = 0 ORDER BY seq ASC LIMIT ?", (limit + 1,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM editions WHERE seq > ? ORDER BY seq ASC LIMIT ?", (seq, limit + 1)).fetchall()
        return [self._row_to_edition(r) for r in rows[:limit]], len(rows) > limit

    def latest_seq(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COALESCE(MAX(seq), 0) AS max_seq FROM editions").fetchone()["max_seq"])

    def epub_file(self, edition: PublishedEdition) -> Path:
        path = (self.books_dir / edition.filename).resolve()
        if path.parent != self.books_dir or not path.is_file():
            raise FileNotFoundError(f"stored EPUB missing for {edition.book_id}")
        return path

    def get_reading_state(self, edition: PublishedEdition) -> dict[str, object]:
        with self._connect() as conn:
            row = conn.execute("SELECT state_json FROM reading_states WHERE book_id = ?", (edition.book_id,)).fetchone()
        return json.loads(row["state_json"]) if row is not None else _default_reading_state(edition)

    def save_reading_state(self, book_id: str, state: dict[str, object]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reading_states(book_id, state_json, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(book_id) DO UPDATE SET state_json = excluded.state_json, updated_at = excluded.updated_at
                """,
                (book_id, json.dumps(state, ensure_ascii=False), _iso_utc()),
            )

    @staticmethod
    def _row_to_edition(row: sqlite3.Row) -> PublishedEdition:
        return PublishedEdition(
            seq=int(row["seq"]), book_id=str(row["book_id"]), profile=str(row["profile"]),
            issue_date=str(row["issue_date"]), title=str(row["title"]), author=str(row["author"]),
            language=str(row["language"]), sha256=str(row["sha256"]), size_bytes=int(row["size_bytes"]),
            filename=str(row["filename"]), published_at=str(row["published_at"]),
            modified_at=str(row["modified_at"]), removed=bool(row["removed"]),
            pinned=bool(row["pinned"]) if "pinned" in row.keys() else False,
        )


def _default_reading_state(edition: PublishedEdition) -> dict[str, object]:
    return {
        "EntitlementId": edition.book_id, "Created": edition.published_at,
        "LastModified": edition.modified_at, "PriorityTimestamp": edition.modified_at,
        "CurrentBookmark": {"LastModified": edition.modified_at},
        "Statistics": {"LastModified": edition.modified_at},
        "StatusInfo": {"LastModified": edition.modified_at, "Status": "ReadyToRead", "TimesStartedReading": 0},
    }


def _book_entitlement(edition: PublishedEdition) -> dict[str, object]:
    return {
        "Accessibility": "Full", "ActivePeriod": {"From": edition.published_at},
        "Created": edition.published_at, "CrossRevisionId": edition.book_id, "Id": edition.book_id,
        "IsHiddenFromArchive": False, "IsLocked": False, "IsRemoved": edition.removed,
        "LastModified": edition.modified_at, "OriginCategory": "Imported",
        "RevisionId": edition.book_id, "Status": "Active",
    }


def _removed_metadata(edition: PublishedEdition) -> dict[str, object]:
    return {
        "CoverImageId": edition.book_id, "CrossRevisionId": edition.book_id,
        "EntitlementId": edition.book_id, "RevisionId": edition.book_id,
        "Title": edition.title, "WorkId": edition.book_id,
    }


def _book_metadata(
    edition: PublishedEdition,
    kobo_base: str,
    *,
    epub_path: Path | None = None,
    kepub_size: int | None = None,
) -> dict[str, object]:
    shelf_title = _dedupe_shelf_title(edition.title, edition.author, edition.issue_date)
    info = extract_cover_info(epub_path, issue_date=edition.issue_date, title=shelf_title, language=edition.language)
    # Kobo Nickel requires "KEPUB" or "EPUB3" (plain "EPUB" is silently ignored over Wi-Fi Sync).
    download_entry = (
        {"DrmType": "None", "Format": "KEPUB", "Platform": "Generic", "Size": kepub_size,
         "Url": f"{kobo_base}/v1/download/{edition.book_id}.kepub.epub"}
        if kepub_size is not None else
        {"DrmType": "None", "Format": "EPUB3", "Platform": "Generic", "Size": edition.size_bytes,
         "Url": f"{kobo_base}/v1/download/{edition.book_id}.epub"}
    )
    return {
        "Categories": [_DUMMY_CATEGORY_ID], "ContributorRoles": [{"Name": edition.author}],
        "Contributors": [edition.author], "CoverImageId": edition.book_id, "CrossRevisionId": edition.book_id,
        "CurrentDisplayPrice": {"CurrencyCode": "USD", "TotalAmount": 0},
        "CurrentLoveDisplayPrice": {"TotalAmount": 0}, "Description": format_description(info),
        "DownloadUrls": [download_entry], "EntitlementId": edition.book_id, "ExternalIds": [],
        "Genre": _DUMMY_CATEGORY_ID, "IsEligibleForKoboLove": False, "IsInternetArchive": False,
        "IsPreOrder": False, "IsSocialEnabled": False, "Language": edition.language,
        "PhoneticPronunciations": {}, "PublicationDate": f"{edition.issue_date}T00:00:00Z",
        "Publisher": {"Imprint": "", "Name": "agu"}, "RevisionId": edition.book_id,
        "Title": shelf_title, "WorkId": edition.book_id,
    }


def render_cover_jpeg(
    edition: PublishedEdition,
    width: int,
    height: int,
    *,
    epub_path: Path | None = None,
    style: str = "aperture",
) -> bytes:
    """Render a crisp 300 PPI e-ink editorial cover JPEG for Kobo My Books & sleep screen."""
    shelf_title = _dedupe_shelf_title(edition.title, edition.author, edition.issue_date)
    info = extract_cover_info(epub_path, issue_date=edition.issue_date, title=shelf_title, language=edition.language)
    return _render_editorial_cover_jpeg(info, width, height, style=style)


def _normalize_public_url(url: str) -> str:
    clean = url.strip().rstrip("/")
    parts = urlsplit(clean)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("public URL must be an http(s) origin without embedded credentials")
    if parts.query or parts.fragment:
        raise ValueError("public URL must not include query parameters or fragments")
    return clean


def _validate_bind(host: str, allow_lan_http: bool) -> None:
    if host not in {"127.0.0.1", "localhost", "::1"} and not allow_lan_http:
        raise ValueError(
            "non-loopback bind requires --allow-lan-http; prefer binding 127.0.0.1 behind Tailscale Funnel or Caddy HTTPS"
        )


def _extract_tag_book_ids(payload: dict[str, Any]) -> list[str]:
    raw_items = payload.get("Items") if "Items" in payload else payload.get("items")
    if not isinstance(raw_items, list):
        return []
    ids: list[str] = []
    for entry in raw_items:
        if isinstance(entry, dict):
            raw_id = entry.get("RevisionId") or entry.get("revisionId") or entry.get("EntityId") or entry.get("entityId")
            if isinstance(raw_id, str) and raw_id.strip():
                ids.append(raw_id.strip())
    return ids


def _render_shelf_html(store: KoboSyncStore, notice: str = "") -> bytes:
    """Minimal monochrome private shelf page for saving/unsaving/deleting/restoring editions."""
    all_editions = store.list_editions(include_removed=True)
    active = [ed for ed in all_editions if not ed.removed]
    removed_candidates: list[PublishedEdition] = []
    seen_removed: set[tuple[str, str]] = set()
    for ed in all_editions:
        if ed.removed and (key := (ed.issue_date, ed.sha256)) not in seen_removed:
            cand = (store.books_dir / ed.filename).resolve()
            if cand.parent == store.books_dir and cand.is_file():
                seen_removed.add(key)
                removed_candidates.append(ed)

    def _row_html(ed: PublishedEdition, *, is_removed: bool = False) -> str:
        path = (store.books_dir / ed.filename).resolve()
        epub_path = path if path.parent == store.books_dir and path.is_file() else None
        info = extract_cover_info(epub_path, issue_date=ed.issue_date, title=ed.title, language=ed.language)
        meta = [f"{max(1, round(ed.size_bytes / 1024))} KB"]
        if info.reading_minutes:
            meta.append(f"~{info.reading_minutes} min")
        if info.story_count:
            meta.append(f"{info.story_count} stories")
        badge = ' <span class="badge">Saved</span>' if ed.pinned and not is_removed else ""
        lead = f'<div class="lead">{html.escape(info.lead_headline)}</div>' if info.lead_headline else ""
        bid = html.escape(ed.book_id, quote=True)
        buttons = (
            '<button type="submit" name="action" value="restore">Restore &amp; Save</button>'
            if is_removed else
            f'<button type="submit" name="action" value="{"unkeep" if ed.pinned else "keep"}">'
            f'{"Unsave" if ed.pinned else "Save"}</button> '
            '<button type="submit" name="action" value="delete" class="danger">Delete</button>'
        )
        return (
            f'<li><div class="row"><div><strong>{html.escape(ed.title)}</strong>{badge}'
            f'<div class="meta">{html.escape(ed.issue_date)} · {html.escape(" · ".join(meta))}</div>{lead}</div>'
            f'<div class="actions"><form method="post" action="shelf">'
            f'<input type="hidden" name="book_id" value="{bid}"/>{buttons}</form></div></div></li>'
        )

    active_html = "".join(_row_html(ed) for ed in active) or "<li>No active editions on shelf.</li>"
    removed_section = ""
    if removed_candidates:
        shown = removed_candidates[:20]
        removed_section = (
            f"<details><summary>Archived / removed ({len(shown)})</summary>"
            f"<ul>{''.join(_row_html(ed, is_removed=True) for ed in shown)}</ul></details>"
        )
    banner = f'<p class="notice">{html.escape(notice)}</p>' if notice else ""
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"/><title>agu shelf</title><style>'
        'body{font-family:system-ui,-apple-system,sans-serif;max-width:680px;margin:24px auto;padding:0 16px;color:#111;background:#fff;line-height:1.45}'
        'h1{font-size:1.5rem;margin:0 0 4px}.sub{color:#555;font-size:.9rem;margin:0 0 18px}'
        '.notice{padding:8px 12px;border:1px solid #111;margin:0 0 16px;font-size:.9rem}'
        'ul{list-style:none;padding:0;margin:0}li{border-top:1px solid #ddd;padding:12px 0}'
        '.row{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}'
        '.meta{font-size:.85rem;color:#555;margin-top:2px}.lead{font-size:.85rem;color:#333;margin-top:4px}'
        '.badge{display:inline-block;font-size:.75rem;border:1px solid #111;padding:1px 6px;margin-left:6px;vertical-align:middle}'
        '.actions{flex-shrink:0;white-space:nowrap}'
        'button{background:#fff;color:#111;border:1px solid #111;padding:5px 10px;font-size:.85rem;cursor:pointer}'
        'button.danger{border-color:#777;color:#555}details{margin-top:24px}summary{cursor:pointer;color:#444;font-size:.9rem}'
        '</style></head><body><h1>agu shelf</h1>'
        '<p class="sub">Saved editions are never auto-pruned. Changes appear on your Kobo on next Sync. '
        'On Kobo itself, adding an edition to any Collection also saves it, and Remove from My Books deletes it.</p>'
        f'{banner}<ul>{active_html}</ul>{removed_section}</body></html>'
    ).encode("utf-8")


def make_kobo_server(
    store: KoboSyncStore,
    *,
    host: str = "127.0.0.1",
    port: int = 8787,
    public_url: str | None = None,
    proxy_store: bool = True,
    allow_lan_http: bool = False,
    kobo_store_origin: str = _KOBO_STORE_ORIGIN,
    kobo_cdn_origin: str = _KOBO_CDN_ORIGIN,
    cover_style: str = "aperture",
    kepub: bool = True,
    log_stream=None,
) -> ThreadingHTTPServer:
    """Create a threaded HTTP server speaking Kobo Nickel's sync protocol."""
    _validate_bind(host, allow_lan_http)
    token = store.ensure_token()
    fixed_public = _normalize_public_url(public_url) if public_url else None
    upstream_store, upstream_cdn = kobo_store_origin.rstrip("/"), kobo_cdn_origin.rstrip("/")
    prefix = f"/kobo/{token}"
    resolved_cover_style = cover_style if cover_style in COVER_STYLES else "aperture"
    cover_cache = _LRUCache(48)
    kepub_cache = _LRUCache(16)

    def _safe_epub_path(edition: PublishedEdition) -> Path | None:
        try:
            return store.epub_file(edition)
        except FileNotFoundError:
            return None

    def _cached_kepub(edition: PublishedEdition) -> bytes:
        return kepub_cache.get_or_compute(
            (edition.book_id, edition.sha256),
            lambda: epub_to_kepub_bytes(store.epub_file(edition).read_bytes()),
        )

    def _cached_cover(edition: PublishedEdition, width: int, height: int) -> bytes:
        return cover_cache.get_or_compute(
            (edition.book_id, edition.sha256, width, height, resolved_cover_style),
            lambda: render_cover_jpeg(edition, width, height, epub_path=_safe_epub_path(edition), style=resolved_cover_style),
        )

    def _metadata_for(edition: PublishedEdition, kobo_base: str) -> dict[str, object]:
        epub_path = _safe_epub_path(edition)
        kepub_size = len(_cached_kepub(edition)) if (kepub and epub_path is not None) else None
        return _book_metadata(edition, kobo_base, epub_path=epub_path, kepub_size=kepub_size)

    def log_event(event: str, **fields: object) -> None:
        if log_stream is None:
            return
        line = redact_secrets(json.dumps({"time": _iso_utc(), "event": event, **fields}, ensure_ascii=False))
        try:
            log_stream.write(line + "\n")
            log_stream.flush()
        except OSError:
            pass

    class ReusableThreadingHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, format: str, *args: object) -> None:
            pass  # Never emit raw request paths (they carry /kobo/<token>).

        def _origin(self) -> str:
            if fixed_public is not None:
                return fixed_public
            proto = self.headers.get("X-Forwarded-Proto", "http").split(",", 1)[0].strip().lower()
            proto = proto if proto in {"http", "https"} else "http"
            host_hdr = self.headers.get("X-Forwarded-Host", "").split(",", 1)[0].strip() or self.headers.get("Host", "").strip()
            return f"{proto}://{host_hdr}" if host_hdr else f"http://{host}:{self.server.server_port}"

        def _kobo_base(self) -> str:
            return f"{self._origin()}{prefix}"

        def _send_bytes(
            self, status: int, body: bytes, content_type: str, *,
            extra_headers: dict[str, str] | None = None, head_only: bool = False,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if not head_only and body:
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass

        def _send_json(
            self, status: int, payload: object, *,
            extra_headers: dict[str, str] | None = None, head_only: bool = False,
        ) -> None:
            self._send_bytes(
                status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8", extra_headers=extra_headers, head_only=head_only,
            )

        def _send_file(self, path: Path, filename: str, *, head_only: bool = False) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/epub+zip")
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if not head_only:
                try:
                    with path.open("rb") as stream:
                        shutil.copyfileobj(stream, self.wfile, 65536)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass

        def _read_body(self) -> bytes | None:
            raw_len = self.headers.get("Content-Length")
            if not raw_len:
                return b""
            if not raw_len.isdigit():
                self._send_json(400, {"error": "invalid Content-Length"})
                return None
            length = int(raw_len)
            if length > _MAX_BODY_BYTES:
                self._send_json(413, {"error": "request body too large"})
                return None
            return self.rfile.read(length) if length else b""

        def _forward_headers(self, *, raw_kobo_sync_token: str | None = None) -> dict[str, str]:
            out = {
                k: v for k, v in self.headers.items()
                if k.lower() != "x-kobo-synctoken" and (k.lower() in _FORWARD_REQUEST_HEADERS or k.lower().startswith("x-kobo-"))
            }
            if raw_kobo_sync_token:
                out["x-kobo-synctoken"] = raw_kobo_sync_token
            return out

        def _proxy_upstream(
            self, method: str, rel_path: str, query: str, body: bytes, *,
            origin: str | None = None, raw_kobo_sync_token: str | None = None,
        ) -> httpx.Response:
            target = (origin or upstream_store) + rel_path + (f"?{query}" if query else "")
            with httpx.Client(timeout=25.0, follow_redirects=False) as client:
                return client.request(
                    method, target,
                    headers=self._forward_headers(raw_kobo_sync_token=raw_kobo_sync_token),
                    content=body or None,
                )

        def _relay_response(self, response: httpx.Response, *, head_only: bool = False) -> None:
            extra = {
                k: v for k, v in response.headers.items()
                if k.lower() not in _HOP_BY_HOP_HEADERS and k.lower() != "content-type"
                and (k.lower().startswith("x-kobo-") or k.lower() in {"location", "etag", "last-modified"})
            }
            self._send_bytes(
                response.status_code, response.content,
                response.headers.get("content-type", "application/json; charset=utf-8"),
                extra_headers=extra, head_only=head_only,
            )

        def _proxy_or_404(self, method: str, rel_path: str, query: str, body: bytes, *, head_only: bool = False, msg: str = "not found") -> None:
            if proxy_store:
                self._proxy_and_relay(method, rel_path, query, body, head_only=head_only)
            else:
                self._send_json(404, {"error": msg}, head_only=head_only)

        def _handle_shelf(self, method: str, query: str, body: bytes, *, head_only: bool) -> None:
            if method in {"GET", "HEAD"}:
                notice = parse_qs(query).get("msg", [""])[0]
                self._send_bytes(200, _render_shelf_html(store, notice=notice), "text/html; charset=utf-8", head_only=head_only)
                return
            form = parse_qs(body.decode("utf-8", errors="replace"))
            action = (form.get("action", [""])[0] or "").strip().lower()
            bid = (form.get("book_id", [""])[0] or "").strip()
            msg = ""
            if action in {"keep", "unkeep"}:
                ed = store.set_pinned(bid, action == "keep")
                verb = "Saved" if action == "keep" else "Unsaved"
                msg = f"{verb} {ed.title}." if ed else "Edition not found."
                log_event(f"shelf_{action}", book_id=bid)
            elif action == "delete":
                msg = "Deleted edition (will clear on next Kobo Sync)." if store.mark_removed(bid) else "Edition not found."
                log_event("shelf_delete", book_id=bid)
            elif action == "restore":
                ed = store.restore(bid, pin=True)
                msg = f"Restored & saved {ed.title}." if ed else "Archive copy unavailable."
                log_event("shelf_restore", book_id=bid)
            self._send_bytes(200, _render_shelf_html(store, notice=msg), "text/html; charset=utf-8")

        def _handle_tag_route(self, method: str, rel_path: str, query: str, body: bytes, *, head_only: bool) -> bool:
            if method == "POST" and rel_path.lower() == "/v1/library/tags":
                payload = _parse_json_obj(body)
                book_ids = _extract_tag_book_ids(payload)
                local_ids = [b for b in book_ids if store.get_edition(b) is not None]
                foreign_ids = [b for b in book_ids if b not in local_ids]
                if local_ids or not proxy_store:
                    tag_id, pinned = store.create_tag(str(payload.get("Name", "Saved")), local_ids)
                    log_event("tag_created", tag_id=tag_id, pinned_count=len(pinned))
                    if foreign_ids and proxy_store:
                        self._proxy_and_relay(method, rel_path, query, body, head_only=head_only)
                    else:
                        self._send_json(201, tag_id)
                else:
                    self._proxy_and_relay(method, rel_path, query, body, head_only=head_only)
                return True

            if method == "POST" and (m := re.fullmatch(r"/v1/library/tags/([^/]+)/items(/delete)?", rel_path, re.I)):
                tag_id, is_delete = m.group(1), bool(m.group(2))
                book_ids = _extract_tag_book_ids(_parse_json_obj(body))
                local_ids = [b for b in book_ids if store.get_edition(b) is not None]
                foreign_ids = [b for b in book_ids if b not in local_ids]
                status = 200 if is_delete else 201
                if local_ids:
                    if is_delete:
                        store.remove_tag_items(tag_id, local_ids)
                        log_event("tag_items_removed", tag_id=tag_id, count=len(local_ids))
                    else:
                        store.add_tag_items(tag_id, local_ids)
                        log_event("tag_items_added", tag_id=tag_id, count=len(local_ids))
                    if foreign_ids and proxy_store:
                        self._proxy_and_relay(method, rel_path, query, body, head_only=head_only)
                    else:
                        self._send_bytes(status, b"", "application/json; charset=utf-8")
                elif proxy_store:
                    self._proxy_and_relay(method, rel_path, query, body, head_only=head_only)
                else:
                    self._send_bytes(status, b"", "application/json; charset=utf-8")
                return True

            if method == "DELETE" and (m := re.fullmatch(r"/v1/library/tags/([^/]+)", rel_path, re.I)):
                tag_id = m.group(1)
                had_local, removed = store.delete_tag(tag_id)
                if had_local:
                    log_event("tag_deleted", tag_id=tag_id, unpinned_count=removed)
                    self._send_bytes(200, b"", "application/json; charset=utf-8")
                else:
                    if removed:
                        log_event("tag_items_removed", tag_id=tag_id, count=removed)
                    if proxy_store:
                        self._proxy_and_relay(method, rel_path, query, body, head_only=head_only)
                    else:
                        self._send_bytes(200, b"", "application/json; charset=utf-8")
                return True
            return False

        def _dispatch(self, method: str) -> None:
            parsed = urlsplit(self.path)
            raw_path, query, head_only = parsed.path, parsed.query, method == "HEAD"

            if raw_path == "/ping" and method in {"GET", "HEAD"}:
                self._send_bytes(200, b"pong", "text/plain; charset=utf-8", head_only=head_only)
                return
            if not raw_path.startswith("/kobo/"):
                self._send_json(404, {"error": "not found"}, head_only=head_only)
                return

            path_token, _, sub = raw_path[len("/kobo/"):].partition("/")
            if not hmac.compare_digest(path_token.encode("utf-8"), token.encode("ascii")):
                log_event("auth_denied", method=method)
                self._send_json(401, {"error": "unauthorized"}, head_only=head_only)
                return

            rel_path = "/" + sub
            body = b""
            if method in {"POST", "PUT", "PATCH"}:
                if (body_bytes := self._read_body()) is None:
                    return
                body = body_bytes

            if rel_path in {"/shelf", "/shelf/"} and method in {"GET", "HEAD", "POST"}:
                self._handle_shelf(method, query, body, head_only=head_only)
                return
            if rel_path == "/v1/initialization" and method in {"GET", "HEAD"}:
                self._handle_initialization(query, head_only=head_only)
                return
            if rel_path == "/v1/library/sync" and method in {"GET", "HEAD"}:
                self._handle_sync(query, head_only=head_only)
                return

            if rel_path == "/latest.epub" and method in {"GET", "HEAD"}:
                editions = store.list_editions()
                if not editions:
                    self._send_json(404, {"error": "no editions published"}, head_only=head_only)
                    return
                latest = editions[0]
                self._send_file(store.epub_file(latest), f"agu-{latest.issue_date}.epub", head_only=head_only)
                log_event("download_latest", book_id=latest.book_id)
                return

            if method in {"GET", "HEAD"} and (m := re.fullmatch(r"/v1/download/([0-9a-f-]+?)(\.kepub\.epub|\.epub)?", rel_path)):
                book_id, ext = m.group(1), m.group(2)
                edition = store.get_edition(book_id)
                if edition is None:
                    self._send_json(404, {"error": "edition not found"}, head_only=head_only)
                    return
                if ext == ".kepub.epub":
                    data = _cached_kepub(edition)
                    self._send_bytes(
                        200, data, "application/epub+zip",
                        extra_headers={"Content-Disposition": f'attachment; filename="agu-{edition.issue_date}.kepub.epub"'},
                        head_only=head_only,
                    )
                    log_event("book_download", book_id=book_id, format="KEPUB", size_bytes=len(data))
                else:
                    self._send_file(store.epub_file(edition), f"agu-{edition.issue_date}.epub", head_only=head_only)
                    log_event("book_download", book_id=book_id, format="EPUB3", size_bytes=edition.size_bytes)
                return

            if method in {"GET", "HEAD"} and (m := re.fullmatch(r"/v1/library/([^/]+)/metadata", rel_path)):
                book_id = m.group(1)
                if edition := store.get_edition(book_id):
                    self._send_json(200, [_metadata_for(edition, self._kobo_base())], head_only=head_only)
                    log_event("book_metadata", book_id=book_id)
                else:
                    self._proxy_or_404(method, rel_path, query, body, head_only=head_only)
                return

            if self._handle_tag_route(method, rel_path, query, body, head_only=head_only):
                return

            if m := re.fullmatch(r"/v1/library/([^/]+)/state", rel_path):
                book_id = m.group(1)
                if edition := store.get_edition(book_id):
                    if method in {"GET", "HEAD"}:
                        self._send_json(200, [store.get_reading_state(edition)], head_only=head_only)
                        return
                    if method == "PUT":
                        try:
                            payload = json.loads(body.decode("utf-8")) if body else {}
                        except (ValueError, UnicodeError):
                            self._send_json(400, {"error": "invalid JSON"})
                            return
                        states = payload.get("ReadingStates", [])
                        if isinstance(states, list) and states and isinstance(states[0], dict):
                            store.save_reading_state(book_id, states[0])
                        self._send_json(200, {
                            "RequestResult": "Success",
                            "UpdateResults": [{
                                "EntitlementId": book_id,
                                "CurrentBookmarkResult": {"Result": "Success"},
                                "StatisticsResult": {"Result": "Success"},
                                "StatusInfoResult": {"Result": "Success"},
                            }],
                        })
                        log_event("reading_state_updated", book_id=book_id)
                        return
                self._proxy_or_404(method, rel_path, query, body, head_only=head_only)
                return

            if method == "DELETE" and (m := re.fullmatch(r"/v1/library/([^/]+)", rel_path)):
                book_id = m.group(1)
                if store.mark_removed(book_id):
                    self._send_bytes(204, b"", "application/json; charset=utf-8")
                    log_event("book_removed", book_id=book_id)
                else:
                    self._proxy_or_404(method, rel_path, query, body, head_only=head_only)
                return

            if method in {"GET", "HEAD"} and (m := re.fullmatch(r"/v1/books/([^/]+)/thumbnail/(\d+)/(\d+)/(.+/image\.jpg)", rel_path)):
                book_id, w_s, h_s, tail = m.groups()
                if edition := store.get_edition(book_id):
                    self._send_bytes(200, _cached_cover(edition, int(w_s), int(h_s)), "image/jpeg", head_only=head_only)
                elif proxy_store:
                    self._proxy_and_relay("GET", f"/book-images/{book_id}/{w_s}/{h_s}/{tail}", "", b"", origin=upstream_cdn, head_only=head_only)
                else:
                    self._send_json(404, {"error": "thumbnail not found"}, head_only=head_only)
                return

            if proxy_store:
                self._proxy_and_relay(method, rel_path, query, body, head_only=head_only)
                return
            if rel_path == "/v1/auth/device" and method == "POST":
                req = _parse_json_obj(body)
                self._send_json(200, {
                    "AccessToken": secrets.token_hex(16), "RefreshToken": secrets.token_hex(16),
                    "TokenType": "Bearer", "TrackingId": str(uuid.uuid4()), "UserKey": str(req.get("UserKey", "")),
                })
                return
            if rel_path == "/v1/analytics/gettests":
                self._send_json(200, {"Result": "Success", "TestKey": self.headers.get("x-kobo-userkey", ""), "Tests": {}}, head_only=head_only)
                return
            self._send_json(404, {"error": "route not handled in offline mode"}, head_only=head_only)

        def _handle_initialization(self, query: str, *, head_only: bool) -> None:
            resources: dict[str, object] = dict(_FALLBACK_RESOURCES)
            if proxy_store:
                try:
                    upstream = self._proxy_upstream("GET", "/v1/initialization", query, b"")
                    if upstream.status_code == 200 and isinstance((data := upstream.json()), dict) and isinstance(data.get("Resources"), dict):
                        resources = dict(data["Resources"])
                except (httpx.HTTPError, ValueError):
                    log_event("initialization_proxy_fallback")
            base = self._kobo_base()
            resources.update({
                "library_sync": f"{base}/v1/library/sync",
                "library_metadata": f"{base}/v1/library/{{Ids}}/metadata",
                "reading_state": f"{base}/v1/library/{{Ids}}/state",
                "delete_entitlement": f"{base}/v1/library/{{Ids}}",
                "tags": f"{base}/v1/library/tags",
                "tag_items": f"{base}/v1/library/tags/{{TagId}}/Items",
                "delete_tag": f"{base}/v1/library/tags/{{TagId}}",
                "delete_tag_items": f"{base}/v1/library/tags/{{TagId}}/items/delete",
                "image_host": self._origin(),
                "image_url_template": f"{base}/v1/books/{{ImageId}}/thumbnail/{{Width}}/{{Height}}/false/image.jpg",
                "image_url_quality_template": f"{base}/v1/books/{{ImageId}}/thumbnail/{{Width}}/{{Height}}/{{Quality}}/{{IsGreyscale}}/image.jpg",
            })
            log_event("initialization", status=200)
            self._send_json(200, {"Resources": resources}, extra_headers={"x-kobo-apitoken": "e30="}, head_only=head_only)

        def _handle_sync(self, query: str, *, head_only: bool) -> None:
            incoming = SyncToken.decode(self.headers.get("x-kobo-synctoken"))
            base = self._kobo_base()
            editions, has_more_local = store.changes_since(incoming.seq, limit=_SYNC_PAGE_LIMIT)
            items: list[dict[str, object]] = []
            next_seq = incoming.seq
            for edition in editions:
                next_seq = max(next_seq, edition.seq)
                if edition.removed:
                    items.append({"ChangedEntitlement": {"BookEntitlement": _book_entitlement(edition), "BookMetadata": _removed_metadata(edition)}})
                else:
                    items.append({"NewEntitlement": {
                        "BookEntitlement": _book_entitlement(edition),
                        "BookMetadata": _metadata_for(edition, base),
                        "ReadingState": store.get_reading_state(edition),
                    }})
            next_kobo, should_continue = incoming.kobo, has_more_local
            if not has_more_local and proxy_store:
                try:
                    upstream = self._proxy_upstream("GET", "/v1/library/sync", query, b"", raw_kobo_sync_token=incoming.kobo or None)
                    if upstream.status_code == 200:
                        if isinstance((upstream_items := upstream.json()), list):
                            items.extend(upstream_items)
                        if upstream_token := upstream.headers.get("x-kobo-synctoken"):
                            next_kobo = upstream_token
                        if upstream.headers.get("x-kobo-sync", "").lower() == "continue":
                            should_continue = True
                except (httpx.HTTPError, ValueError):
                    log_event("sync_proxy_fallback", local_items=len(items))
            if not has_more_local:
                next_seq = max(next_seq, store.latest_seq())
            headers = {"x-kobo-synctoken": SyncToken(seq=next_seq, kobo=next_kobo).encode()}
            if should_continue:
                headers["x-kobo-sync"] = "continue"
            log_event("library_sync", local_items=len(editions), total_items=len(items), continue_sync=should_continue)
            self._send_json(200, items, extra_headers=headers, head_only=head_only)

        def _proxy_and_relay(
            self, method: str, rel_path: str, query: str, body: bytes, *,
            origin: str | None = None, head_only: bool = False,
        ) -> None:
            try:
                upstream = self._proxy_upstream(method, rel_path, query, body, origin=origin)
                log_event("proxy", method=method, status=upstream.status_code)
                self._relay_response(upstream, head_only=head_only)
            except httpx.HTTPError:
                log_event("proxy_error", method=method)
                self._send_json(502, {"error": "upstream Kobo service unavailable"}, head_only=head_only)

        def do_GET(self) -> None: self._dispatch("GET")
        def do_HEAD(self) -> None: self._dispatch("HEAD")
        def do_POST(self) -> None: self._dispatch("POST")
        def do_PUT(self) -> None: self._dispatch("PUT")
        def do_DELETE(self) -> None: self._dispatch("DELETE")
        def do_PATCH(self) -> None: self._dispatch("PATCH")

    return ReusableThreadingHTTPServer((host, port), Handler)


def write_kobo_config_snippet(store: KoboSyncStore, public_url: str, output: Path) -> Path:
    """Write a private [OneStoreServices] fragment for Kobo eReader.conf."""
    origin = _normalize_public_url(public_url)
    if urlsplit(origin).hostname in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Kobo cannot reach localhost; provide your Pi/Tailscale/LAN URL")
    snippet = (
        "# Private bearer credential: never commit or share this file.\n"
        "# Back up .kobo/Kobo/Kobo eReader.conf before editing.\n"
        "# Replace only these two keys inside [OneStoreServices]:\n"
        "[OneStoreServices]\n"
        f"api_endpoint={origin}/kobo/{store.ensure_token()}\n"
        f"image_host={origin}\n"
    )
    target = Path(output)
    _private_write_new(target, snippet)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agu-kobo", description="Self-hosted native Kobo Sync server for agu (no Calibre required)")
    sub = parser.add_subparsers(dest="command", required=True)

    def _cmd(name: str, help_text: str) -> argparse.ArgumentParser:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--store", type=Path, required=True)
        return cmd

    _cmd("init", "initialize the Kobo sync store and private token")

    pub = _cmd("publish", "validate and publish an EPUB edition for Kobo Sync")
    pub.add_argument("--epub", type=Path, required=True)
    pub.add_argument("--profile", default="default")
    pub.add_argument("--date", dest="day")
    pub.add_argument("--title")

    lst = _cmd("list", "list published editions in the Kobo sync store")
    lst.add_argument("--all", dest="include_removed", action="store_true", help="include archived/removed editions")

    prune = _cmd("prune", "keep the newest N editions and archive older ones off Kobo")
    prune.add_argument("--keep", type=int, default=14, help="number of recent editions to keep active")
    prune.add_argument("--profile", default=None, help="limit pruning to one profile slug")
    prune.add_argument("--delete-files", action="store_true", help="also delete pruned EPUB files from disk")

    _cmd("remove", "mark one edition removed so Kobo archives it on next Sync").add_argument(
        "--book-id", required=True, help="book_id, unique prefix, or YYYY-MM-DD issue date"
    )
    _cmd("keep", "pin/save an edition so rolling prune never deletes it").add_argument("target", help="book_id, unique prefix, or YYYY-MM-DD issue date")
    _cmd("unkeep", "unpin an edition so rolling prune may rotate it off later").add_argument("target", help="book_id, unique prefix, or YYYY-MM-DD issue date")

    restore = _cmd("restore", "restore an archived edition whose EPUB is still on disk")
    restore.add_argument("target", help="book_id, unique prefix, or YYYY-MM-DD issue date")
    restore.add_argument("--no-pin", action="store_true", help="restore without pinning against future prune")

    serve = _cmd("serve", "run the native Kobo Sync HTTP server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8787)
    serve.add_argument("--public-url", help="external HTTPS origin, e.g. https://pi.tailnet.ts.net")
    serve.add_argument("--no-proxy", action="store_true", help="disable storeapi.kobo.com pass-through")
    serve.add_argument("--no-kepub", action="store_true", help="serve standard EPUB3 instead of KePub")
    serve.add_argument("--allow-lan-http", action="store_true", help="allow binding a non-loopback address")
    serve.add_argument("--cover-style", choices=COVER_STYLES, default=os.environ.get("AGU_KOBO_COVER_STYLE", "aperture"),
                       help="editorial cover style: aperture (poster) or none (plain title)")

    cfg = _cmd("kobo-config", "write private [OneStoreServices] snippet for Kobo eReader.conf")
    cfg.add_argument("--public-url", required=True)
    cfg.add_argument("--output", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        store = KoboSyncStore(args.store)
        if args.command == "init":
            store.ensure_token()
            print(f"Initialized agu Kobo sync store at {store.root} (token saved privately at {store.token_path})")
            return 0
        if args.command == "publish":
            ed = store.publish(args.epub, profile=args.profile, day=args.day, title=args.title)
            print(json.dumps({"book_id": ed.book_id, "title": ed.title, "issue_date": ed.issue_date, "size_bytes": ed.size_bytes, "sha256": ed.sha256}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "list":
            rows = [
                {"seq": e.seq, "book_id": e.book_id, "issue_date": e.issue_date, "title": e.title,
                 "size_bytes": e.size_bytes, "pinned": e.pinned, **({"removed": e.removed} if args.include_removed else {})}
                for e in store.list_editions(include_removed=args.include_removed)
            ]
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        if args.command == "prune":
            pruned = store.prune(args.keep, profile=args.profile, delete_files=args.delete_files)
            print(json.dumps({"kept_limit": args.keep, "pruned_count": len(pruned), "pruned_book_ids": [e.book_id for e in pruned]}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "remove":
            target = store.resolve_edition(args.book_id, include_removed=False)
            if target is None or not store.mark_removed(target.book_id):
                raise ValueError(f"edition not found: {args.book_id}")
            print(json.dumps({"removed": True, "book_id": target.book_id, "issue_date": target.issue_date}, indent=2))
            return 0
        if args.command in {"keep", "unkeep"}:
            pinned = args.command == "keep"
            ed = store.set_pinned(args.target, pinned)
            if ed is None:
                raise ValueError(f"edition not found: {args.target}")
            print(json.dumps({"pinned": pinned, "book_id": ed.book_id, "issue_date": ed.issue_date}, indent=2))
            return 0
        if args.command == "restore":
            ed = store.restore(args.target, pin=not args.no_pin)
            if ed is None:
                raise ValueError(f"archived edition not found or EPUB copy missing: {args.target}")
            print(json.dumps({"restored": True, "pinned": ed.pinned, "book_id": ed.book_id, "issue_date": ed.issue_date, "seq": ed.seq}, indent=2))
            return 0
        if args.command == "kobo-config":
            out = write_kobo_config_snippet(store, args.public_url, args.output)
            print(f"Saved private Kobo config snippet to {out} (no device files were modified)")
            return 0
        server = make_kobo_server(
            store, host=args.host, port=args.port, public_url=args.public_url,
            proxy_store=not args.no_proxy, allow_lan_http=args.allow_lan_http,
            cover_style=args.cover_style, kepub=not args.no_kepub, log_stream=sys.stderr,
        )
        print(
            f"agu-kobo listening on {args.host}:{server.server_port} "
            f"(proxy_store={'on' if not args.no_proxy else 'off'}; bearer tokens are never logged)",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0
    except (OSError, ValueError, FileExistsError) as error:
        print(f"agu-kobo failed: {redact_secrets(str(error))}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
