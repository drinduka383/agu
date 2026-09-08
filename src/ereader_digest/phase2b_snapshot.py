from __future__ import annotations

import argparse
import asyncio
import calendar
import hashlib
import html
import json
import os
import platform
import re
import shutil
import sys
import tempfile
import tomllib
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import feedparser
import httpx

from .feeds import normalize_url
from .http_client import safe_error

SCHEMA_VERSION = 1
MAX_RESPONSE_BYTES = 5_000_000
USER_AGENT = "agu/0.1 (+private Phase 2B source snapshot)"


class SnapshotError(RuntimeError):
    """A Phase 2B snapshot could not be captured or replayed safely."""


@dataclass(frozen=True, slots=True)
class FeedCapture:
    source_id: str
    body: bytes | None
    fetched_at: str
    final_url: str | None = None
    status: int | None = None
    headers: dict[str, str] | None = None
    error: str | None = None


def load_roster(path: Path) -> tuple[bytes, tuple[dict[str, Any], ...]]:
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))
    if data.get("version") != 1 or not isinstance(data.get("sources"), list):
        raise SnapshotError("source roster must have version 1 and [[sources]] entries")
    sources = tuple(data["sources"])
    required = {
        "id", "name", "role", "feed_url", "language", "feed_content",
        "timestamp_quality", "update_frequency", "linked_page",
    }
    if any(not isinstance(source, dict) or required - set(source) for source in sources):
        raise SnapshotError("every roster source must contain all frozen source fields")
    ids = [source["id"] for source in sources]
    if any(not isinstance(source_id, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", source_id) for source_id in ids):
        raise SnapshotError("every source ID must be a path-safe lowercase slug")
    if len(sources) != 8 or len(set(ids)) != len(ids):
        raise SnapshotError("the frozen roster must contain eight unique source IDs")
    if any(not source["feed_url"].startswith("https://") for source in sources):
        raise SnapshotError("every frozen feed URL must use HTTPS")
    return raw, sources


def parse_cutoff(value: str) -> datetime:
    try:
        cutoff = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise SnapshotError("cutoff must be an ISO 8601 timestamp") from error
    return _normalize_cutoff(cutoff)


def _normalize_cutoff(cutoff: datetime) -> datetime:
    if cutoff.tzinfo is None:
        raise SnapshotError("cutoff must include a timezone")
    return cutoff.astimezone(UTC)


def _software_metadata() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "feedparser": getattr(feedparser, "__version__", "unknown"),
    }


def _snapshot_id(
    cutoff: datetime,
    roster_hash: str,
    source_records: list[dict[str, Any]],
    software: dict[str, str],
) -> str:
    identity = json.dumps(
        {"software": software, "sources": source_records},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(
        (_iso(cutoff) + "\0" + roster_hash + "\0" + identity).encode()
    ).hexdigest()


async def fetch_roster(sources: tuple[dict[str, Any], ...]) -> tuple[FeedCapture, ...]:
    timeout = httpx.Timeout(connect=5, read=20, write=20, pool=5)
    limits = httpx.Limits(max_connections=3, max_keepalive_connections=3)
    semaphore = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        timeout=timeout,
        limits=limits,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        return tuple(await asyncio.gather(*(
            _fetch_source(client, semaphore, source) for source in sources
        )))


async def _fetch_source(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    source: dict[str, Any],
) -> FeedCapture:
    async with semaphore:
        fetched_at = _iso(datetime.now(UTC))
        url = source["feed_url"]
        try:
            for redirect_count in range(6):
                async with client.stream("GET", url) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location or redirect_count == 5:
                            raise ValueError("feed redirect chain is invalid or too long")
                        next_url = response.url.join(location)
                        if next_url.scheme.lower() != "https":
                            raise ValueError("feed redirect must remain HTTPS")
                        url = str(next_url)
                        continue
                    response.raise_for_status()
                    if response.url.scheme.lower() != "https":
                        raise ValueError("feed URL must remain HTTPS")
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                        raise ValueError(f"response exceeded {MAX_RESPONSE_BYTES} bytes")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise ValueError(f"response exceeded {MAX_RESPONSE_BYTES} bytes")
                    headers = {
                        name: response.headers[name]
                        for name in ("content-type", "etag", "last-modified")
                        if name in response.headers
                    }
                    return FeedCapture(
                        source_id=source["id"],
                        body=bytes(body),
                        fetched_at=fetched_at,
                        final_url=str(response.url),
                        status=response.status_code,
                        headers=headers,
                    )
            raise ValueError("feed redirect chain is too long")
        except (httpx.HTTPError, OSError, ValueError) as error:
            return FeedCapture(source["id"], None, fetched_at, error=safe_error(error))


def capture_snapshot(
    roster_path: Path,
    output_path: Path,
    cutoff: datetime,
) -> dict[str, Any]:
    roster_raw, sources = load_roster(roster_path)
    captures = asyncio.run(fetch_roster(sources))
    manifest = write_snapshot(output_path, roster_raw, sources, captures, cutoff)
    if not manifest["complete"]:
        failed = ", ".join(manifest["source_failures"])
        raise SnapshotError(f"snapshot recorded but incomplete; failed sources: {failed}")
    return manifest


def write_snapshot(
    output_path: Path,
    roster_raw: bytes,
    sources: tuple[dict[str, Any], ...],
    captures: tuple[FeedCapture, ...],
    cutoff: datetime,
) -> dict[str, Any]:
    cutoff = _normalize_cutoff(cutoff)
    if output_path.exists():
        raise SnapshotError(f"snapshot path already exists: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_path.name}.", dir=output_path.parent))
    try:
        (temporary / "feeds").mkdir()
        (temporary / "roster.toml").write_bytes(roster_raw)
        candidates, exclusions, source_records = _normalize_captures(
            temporary, sources, captures, cutoff
        )
        candidate_bytes = _json_lines(candidates)
        exclusion_bytes = _json_lines(exclusions)
        (temporary / "candidates.jsonl").write_bytes(candidate_bytes)
        (temporary / "exclusions.jsonl").write_bytes(exclusion_bytes)
        failures = [record["id"] for record in source_records if record.get("error")]
        counts = Counter(candidate["source_id"] for candidate in candidates)
        roster_hash = hashlib.sha256(roster_raw).hexdigest()
        software = _software_metadata()
        snapshot_id = _snapshot_id(cutoff, roster_hash, source_records, software)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "snapshot_id": snapshot_id,
            "complete": not failures,
            "cutoff": _iso(cutoff),
            "window_start": _iso(cutoff - timedelta(hours=24)),
            "window_hours": 24,
            "window_bounds": "inclusive",
            "roster_file": "roster.toml",
            "roster_sha256": roster_hash,
            "candidate_file": "candidates.jsonl",
            "candidate_sha256": hashlib.sha256(candidate_bytes).hexdigest(),
            "candidate_count": len(candidates),
            "candidate_counts": {source["id"]: counts[source["id"]] for source in sources},
            "exclusion_file": "exclusions.jsonl",
            "exclusion_sha256": hashlib.sha256(exclusion_bytes).hexdigest(),
            "exclusion_count": len(exclusions),
            "exclusion_counts": dict(sorted(Counter(
                exclusion["reason"] for exclusion in exclusions
            ).items())),
            "source_failures": failures,
            "sources": source_records,
            "software": software,
        }
        (temporary / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, output_path)
        return manifest
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise


def _normalize_captures(
    root: Path,
    sources: tuple[dict[str, Any], ...],
    captures: tuple[FeedCapture, ...],
    cutoff: datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    by_id = {capture.source_id: capture for capture in captures}
    candidates: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []
    source_records: list[dict[str, Any]] = []
    for source in sources:
        capture = by_id.get(source["id"])
        if capture is None:
            capture = FeedCapture(
                source["id"], None, _iso(datetime.now(UTC)), error="missing capture result"
            )
        record: dict[str, Any] = {
            "id": source["id"],
            "name": source["name"],
            "feed_url": source["feed_url"],
            "fetched_at": capture.fetched_at,
            "status": capture.status,
            "final_url": capture.final_url,
            "headers": capture.headers or {},
        }
        if capture.error or capture.body is None:
            record["error"] = capture.error or "empty response body"
            record["candidate_count"] = 0
            source_records.append(record)
            continue
        raw_name = f"feeds/{source['id']}.xml"
        (root / raw_name).write_bytes(capture.body)
        record.update(
            raw_feed_file=raw_name,
            feed_bytes=len(capture.body),
            feed_sha256=hashlib.sha256(capture.body).hexdigest(),
        )
        try:
            source_candidates, source_exclusions, parsed_metadata = normalize_feed(
                source, capture.body, cutoff, record["feed_sha256"]
            )
            candidates.extend(source_candidates)
            exclusions.extend(source_exclusions)
            record.update(parsed_metadata)
        except SnapshotError as error:
            record["error"] = str(error)
            record["candidate_count"] = 0
        source_records.append(record)

    candidates, duplicate_exclusions = _deduplicate(candidates)
    exclusions.extend(duplicate_exclusions)
    counts = Counter(candidate["source_id"] for candidate in candidates)
    for record in source_records:
        record["candidate_count"] = counts[record["id"]]
        record["exclusion_counts"] = dict(sorted(Counter(
            exclusion["reason"] for exclusion in exclusions
            if exclusion["source_id"] == record["id"]
        ).items()))
    candidates.sort(key=lambda candidate: (candidate["source_id"], candidate["id"]))
    exclusions.sort(key=lambda exclusion: (
        exclusion["source_id"], exclusion["entry_index"], exclusion["reason"]
    ))
    return candidates, exclusions, source_records


def normalize_feed(
    source: dict[str, Any],
    body: bytes,
    cutoff: datetime,
    feed_sha256: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    parsed = feedparser.parse(body)
    if parsed.bozo and not parsed.entries:
        raise SnapshotError(f"feed parse failed: {parsed.bozo_exception}")
    if not parsed.entries:
        raise SnapshotError("feed contained no entries")
    window_start = cutoff - timedelta(hours=24)
    candidates: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []
    for index, entry in enumerate(parsed.entries):
        candidate, exclusion = _normalize_entry(
            source, entry, index, window_start, cutoff, feed_sha256
        )
        if candidate:
            candidates.append(candidate)
        if exclusion:
            exclusions.append(exclusion)
    metadata = {
        "feed_format": parsed.version or None,
        "feed_language": parsed.feed.get("language"),
        "entry_count": len(parsed.entries),
        "parse_warning": str(parsed.bozo_exception) if parsed.bozo else None,
        "candidate_count_before_deduplication": len(candidates),
    }
    return candidates, exclusions, metadata


def _normalize_entry(
    source: dict[str, Any],
    entry: Any,
    index: int,
    window_start: datetime,
    cutoff: datetime,
    feed_sha256: str,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    title = _plain_text(_text(entry.get("title")))
    raw_url = _text(entry.get("link"))
    source_item_id = _text(entry.get("id") or entry.get("guid"))
    published_at, published_raw, timestamp_field, precision = _entry_timestamp(entry, source)
    base = {
        "source_id": source["id"],
        "entry_index": index,
        "source_item_id": source_item_id,
        "title": title or None,
        "published_raw": published_raw,
    }
    if not title:
        return None, {**base, "reason": "missing_title"}
    if not raw_url:
        return None, {**base, "reason": "missing_url"}
    try:
        canonical_url = normalize_url(raw_url)
    except ValueError:
        return None, {**base, "reason": "invalid_url"}
    base["canonical_url"] = canonical_url
    if published_at is None:
        return None, {**base, "reason": "missing_timestamp"}
    timestamp_details: dict[str, str] = {}
    if precision == "date":
        interval_end = published_at + timedelta(days=1)
        if interval_end <= window_start:
            return None, {**base, "reason": "before_window"}
        if published_at > cutoff:
            return None, {**base, "reason": "after_cutoff"}
        timestamp_details = {
            "published_interval_end": _iso(interval_end),
            "window_membership": (
                "date_overlap_uncertain"
                if published_at < window_start or interval_end > cutoff
                else "date_interval_inside"
            ),
        }
    else:
        if published_at < window_start:
            return None, {**base, "reason": "before_window"}
        if published_at > cutoff:
            return None, {**base, "reason": "after_cutoff"}
    body_html, body_kind = _entry_body(entry, source["feed_content"])
    if not _plain_text(body_html):
        return None, {**base, "reason": "unusable_body"}
    author = _entry_author(entry)
    categories = _entry_categories(entry)
    identity = f"url\0{canonical_url}"
    candidate_id = hashlib.sha256(identity.encode()).hexdigest()
    fingerprint_text = " ".join(
        f"{title}\0{_plain_text(body_html)}".casefold().split()
    )
    return {
        "id": candidate_id,
        "source_id": source["id"],
        "source_name": source["name"],
        "source_item_id": source_item_id,
        "canonical_url": canonical_url,
        "title": title,
        "author": author,
        "published_at": _iso(published_at),
        "published_raw": published_raw,
        "published_precision": precision,
        "timestamp_field": timestamp_field,
        **timestamp_details,
        "source_language": source["language"],
        "entry_language": _text(entry.get("language")),
        "categories": categories,
        "body_kind": body_kind,
        "body_html": body_html,
        "body_sha256": hashlib.sha256(body_html.encode()).hexdigest(),
        "publisher_fingerprint": hashlib.sha256(fingerprint_text.encode()).hexdigest(),
        "provenance": {
            "feed_url": source["feed_url"],
            "feed_sha256": feed_sha256,
            "entry_index": index,
        },
    }, None


def _deduplicate(
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    unique: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []
    by_url: dict[str, dict[str, Any]] = {}
    by_publisher_fingerprint: dict[tuple[str, str], dict[str, Any]] = {}
    for candidate in candidates:
        duplicate = by_url.get(candidate["canonical_url"])
        if duplicate is None:
            duplicate = by_publisher_fingerprint.get(
                (candidate["source_id"], candidate["publisher_fingerprint"])
            )
        if duplicate is not None:
            exclusions.append({
                "source_id": candidate["source_id"],
                "entry_index": candidate["provenance"]["entry_index"],
                "source_item_id": candidate["source_item_id"],
                "canonical_url": candidate["canonical_url"],
                "title": candidate["title"],
                "published_raw": candidate["published_raw"],
                "reason": "exact_duplicate",
                "duplicate_of": duplicate["id"],
            })
            continue
        by_url[candidate["canonical_url"]] = candidate
        by_publisher_fingerprint[
            (candidate["source_id"], candidate["publisher_fingerprint"])
        ] = candidate
        unique.append(candidate)
    return unique, exclusions


def replay_snapshot(snapshot_path: Path, output_path: Path | None = None) -> dict[str, Any]:
    try:
        manifest = json.loads((snapshot_path / "manifest.json").read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise SnapshotError("snapshot manifest is not valid UTF-8 JSON") from error
    required = {
        "schema_version", "snapshot_id", "complete", "cutoff", "window_start",
        "window_hours", "window_bounds", "roster_file", "roster_sha256",
        "candidate_file", "candidate_sha256", "candidate_count", "candidate_counts",
        "exclusion_file", "exclusion_sha256", "exclusion_count", "exclusion_counts",
        "source_failures", "sources", "software",
    }
    if not isinstance(manifest, dict) or required - set(manifest):
        raise SnapshotError("snapshot manifest is missing required fields")
    if manifest["schema_version"] != SCHEMA_VERSION:
        raise SnapshotError("unsupported snapshot schema version")
    expected_files = {
        "roster_file": "roster.toml",
        "candidate_file": "candidates.jsonl",
        "exclusion_file": "exclusions.jsonl",
    }
    if any(manifest[key] != value for key, value in expected_files.items()):
        raise SnapshotError("snapshot manifest contains an unexpected artifact path")

    roster_raw, sources = load_roster(snapshot_path / "roster.toml")
    roster_hash = hashlib.sha256(roster_raw).hexdigest()
    if roster_hash != manifest["roster_sha256"]:
        raise SnapshotError("snapshot roster checksum mismatch")
    frozen_candidate_bytes = _read_hashed_file(
        snapshot_path / "candidates.jsonl", manifest["candidate_sha256"], "candidate"
    )
    frozen_exclusion_bytes = _read_hashed_file(
        snapshot_path / "exclusions.jsonl", manifest["exclusion_sha256"], "exclusion"
    )

    records = manifest["sources"]
    expected_ids = [source["id"] for source in sources]
    if (
        not isinstance(records, list)
        or any(not isinstance(record, dict) for record in records)
        or [record.get("id") for record in records] != expected_ids
    ):
        raise SnapshotError("snapshot source records do not match the frozen roster")
    captures: list[FeedCapture] = []
    for record in records:
        source_id = record["id"]
        raw_name = f"feeds/{source_id}.xml"
        if record.get("raw_feed_file"):
            if record["raw_feed_file"] != raw_name or not record.get("feed_sha256"):
                raise SnapshotError(f"unexpected raw feed record: {source_id}")
            body = _read_hashed_file(
                snapshot_path / raw_name, record["feed_sha256"], f"raw feed: {source_id}"
            )
            captures.append(FeedCapture(
                source_id, body, record.get("fetched_at", ""), record.get("final_url"),
                record.get("status"), record.get("headers") or {},
            ))
        elif record.get("error"):
            captures.append(FeedCapture(
                source_id, None, record.get("fetched_at", ""), error=record["error"]
            ))
        else:
            raise SnapshotError(f"snapshot source has neither feed nor error: {source_id}")

    cutoff = parse_cutoff(manifest["cutoff"])
    if (
        manifest["cutoff"] != _iso(cutoff)
        or manifest["window_start"] != _iso(cutoff - timedelta(hours=24))
        or manifest["window_hours"] != 24
        or manifest["window_bounds"] != "inclusive"
    ):
        raise SnapshotError("snapshot window metadata mismatch")
    if not isinstance(manifest["software"], dict):
        raise SnapshotError("snapshot software metadata is invalid")
    if manifest["snapshot_id"] != _snapshot_id(
        cutoff, roster_hash, records, manifest["software"]
    ):
        raise SnapshotError("snapshot ID mismatch")

    with tempfile.TemporaryDirectory(prefix="agu-phase2b-replay-") as directory:
        root = Path(directory)
        (root / "feeds").mkdir()
        candidates, exclusions, replay_records = _normalize_captures(
            root, sources, tuple(captures), cutoff
        )
        candidate_bytes = _json_lines(candidates)
        exclusion_bytes = _json_lines(exclusions)
    if candidate_bytes != frozen_candidate_bytes:
        raise SnapshotError("replayed candidates differ from the frozen snapshot")
    if exclusion_bytes != frozen_exclusion_bytes:
        raise SnapshotError("replayed exclusions differ from the frozen snapshot")

    candidate_counts = Counter(candidate["source_id"] for candidate in candidates)
    normalized_candidate_counts = {
        source["id"]: candidate_counts[source["id"]] for source in sources
    }
    exclusion_counts = dict(sorted(Counter(
        exclusion["reason"] for exclusion in exclusions
    ).items()))
    failures = [record["id"] for record in replay_records if record.get("error")]
    derived_source_fields = (
        "id", "name", "feed_url", "raw_feed_file", "feed_bytes", "feed_sha256",
        "feed_format", "feed_language", "entry_count", "parse_warning",
        "candidate_count_before_deduplication", "candidate_count", "exclusion_counts", "error",
    )
    if any(
        frozen.get(key) != replayed.get(key)
        for frozen, replayed in zip(records, replay_records, strict=True)
        for key in derived_source_fields
    ):
        raise SnapshotError("snapshot derived source metadata mismatch")
    if manifest["candidate_count"] != len(candidates):
        raise SnapshotError("snapshot candidate count mismatch")
    if manifest["candidate_counts"] != normalized_candidate_counts:
        raise SnapshotError("snapshot per-source candidate counts mismatch")
    if manifest["exclusion_count"] != len(exclusions):
        raise SnapshotError("snapshot exclusion count mismatch")
    if manifest["exclusion_counts"] != exclusion_counts:
        raise SnapshotError("snapshot exclusion counts mismatch")
    if manifest["source_failures"] != failures or manifest["complete"] != (not failures):
        raise SnapshotError("snapshot source failure metadata mismatch")

    candidate_hash = hashlib.sha256(candidate_bytes).hexdigest()
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(candidate_bytes)
    return {
        "snapshot_id": manifest["snapshot_id"],
        "candidate_count": len(candidates),
        "candidate_counts": normalized_candidate_counts,
        "candidate_sha256": candidate_hash,
        "exclusion_count": len(exclusions),
        "verified": True,
    }


def _read_hashed_file(path: Path, expected_hash: Any, label: str) -> bytes:
    try:
        body = path.read_bytes()
    except OSError as error:
        raise SnapshotError(f"snapshot {label} artifact is unreadable") from error
    if not isinstance(expected_hash, str) or hashlib.sha256(body).hexdigest() != expected_hash:
        raise SnapshotError(f"snapshot {label} checksum mismatch")
    return body


def _entry_timestamp(
    entry: Any, source: dict[str, Any]
) -> tuple[datetime | None, str | None, str | None, str | None]:
    for field in ("published", "updated", "created"):
        parsed = entry.get(f"{field}_parsed")
        if not parsed:
            continue
        raw = _text(entry.get(field))
        try:
            value = datetime.fromtimestamp(calendar.timegm(parsed), UTC)
        except (OverflowError, TypeError, ValueError):
            return None, raw, field, None
        if source["timestamp_quality"] == "good-date-only":
            precision = "date"
        elif raw and re.search(r"\d{1,2}:\d{2}:\d{2}", raw):
            precision = "second"
        elif raw and re.search(r"\d{1,2}:\d{2}", raw):
            precision = "minute"
        else:
            precision = "date"
        return value, raw, field, precision
    return None, None, None, None


def _entry_body(entry: Any, policy: str) -> tuple[str, str]:
    summary = _text(entry.get("summary") or entry.get("description"))
    if policy in {"full", "full-or-substantial"}:
        content = entry.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and _text(part.get("value")):
                    return str(part["value"]), "content"
    return summary or "", "summary"


def _entry_author(entry: Any) -> str | None:
    author = _plain_text(_text(entry.get("author")))
    if author:
        return author
    authors = entry.get("authors")
    if isinstance(authors, list):
        names = [_plain_text(_text(value.get("name"))) for value in authors if isinstance(value, dict)]
        joined = ", ".join(name for name in names if name)
        return joined or None
    return None


def _entry_categories(entry: Any) -> list[str]:
    values: list[str] = []
    tags = entry.get("tags")
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, dict):
                value = _plain_text(_text(tag.get("term")))
                if value and value not in values:
                    values.append(value)
    category = _plain_text(_text(entry.get("category")))
    if category and category not in values:
        values.append(category)
    return values


def _plain_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _json_lines(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(
        (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        for row in rows
    )


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _summary(manifest: dict[str, Any]) -> str:
    return json.dumps({
        "snapshot_id": manifest["snapshot_id"],
        "complete": manifest["complete"],
        "cutoff": manifest["cutoff"],
        "window_start": manifest["window_start"],
        "candidate_count": manifest["candidate_count"],
        "candidate_counts": manifest["candidate_counts"],
        "source_failures": manifest["source_failures"],
        "exclusion_counts": manifest["exclusion_counts"],
    }, ensure_ascii=False, indent=2, sort_keys=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Capture or replay the bounded private Phase 2B morning snapshot."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture")
    capture.add_argument("--roster", type=Path, default=Path("config/phase-2b-sources.toml"))
    capture.add_argument("--cutoff", required=True)
    capture.add_argument("--output", type=Path, required=True)
    replay = commands.add_parser("replay")
    replay.add_argument("snapshot", type=Path)
    replay.add_argument("--output", type=Path)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "capture":
            manifest = capture_snapshot(
                arguments.roster, arguments.output, parse_cutoff(arguments.cutoff)
            )
            print(_summary(manifest))
        else:
            print(json.dumps(
                replay_snapshot(arguments.snapshot, arguments.output),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ))
        return 0
    except (OSError, SnapshotError) as error:
        print(f"snapshot failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
