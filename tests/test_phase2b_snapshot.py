from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta, timezone
from html import escape
import time
from pathlib import Path

import httpx
import pytest

from ereader_digest.phase2b_snapshot import (
    FeedCapture,
    SnapshotError,
    _fetch_source,
    _normalize_entry,
    load_roster,
    parse_cutoff,
    replay_snapshot,
    write_snapshot,
)


CUTOFF = datetime(2026, 9, 8, 7, 15, tzinfo=UTC)
SOURCE_IDS = (
    "bbc-world",
    "global-voices",
    "kallxo",
    "balkan-insight",
    "mit-news-robotics",
    "elife-recent",
    "sciencedaily-top-science",
    "motorsport-week-f1",
)


def _write_roster(path: Path) -> tuple[bytes, tuple[dict[str, object], ...]]:
    parts = ["version = 1", 'frozen_at = "2026-09-08"', ""]
    for index, source_id in enumerate(SOURCE_IDS):
        parts.extend((
            "[[sources]]",
            f'id = "{source_id}"',
            f'name = "Source {index}"',
            f'role = "role-{index}"',
            f'feed_url = "https://feeds.example.test/{source_id}.xml"',
            'language = "en"',
            f'feed_content = "{"full" if index == 0 else "teaser"}"',
            f'timestamp_quality = "{"good-date-only" if index == 5 else "good"}"',
            'update_frequency = "daily"',
            'linked_page = "not-required"',
            "",
        ))
    path.write_text("\n".join(parts), encoding="utf-8")
    return load_roster(path)


def _item(
    key: str,
    published: str | None,
    *,
    title: str | None = None,
    url: str | None = None,
    summary: str = "<p>Readable summary.</p>",
    content: str | None = None,
) -> str:
    values = ["<item>", f'<guid isPermaLink="false">{escape(key)}</guid>']
    if title is not None or title is None and key != "missing-title":
        values.append(f"<title>{escape(title or key.title())}</title>")
    if url is not None or url is None and key != "missing-url":
        values.append(f"<link>{escape(url or f'https://example.test/{key}')}</link>")
    if published:
        values.append(f"<pubDate>{published}</pubDate>")
    values.append(f"<description><![CDATA[{summary}]]></description>")
    if content is not None:
        values.append(f"<content:encoded><![CDATA[{content}]]></content:encoded>")
    values.extend(("<category>Test category</category>", "</item>"))
    return "".join(values)


def _feed(*items: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        "<channel><title>Fixture feed</title><language>en</language>"
        + "".join(items)
        + "</channel></rss>"
    ).encode()


def _captures(sources: tuple[dict[str, object], ...]) -> tuple[FeedCapture, ...]:
    boundary_feed = _feed(
        _item(
            "window-start",
            "Mon, 07 Sep 2026 07:15:00 GMT",
            content="<p>Full body at the lower boundary.</p>",
        ),
        _item(
            "cutoff",
            "Tue, 08 Sep 2026 07:15:00 GMT",
            content="<p>Full body at the upper boundary.</p>",
        ),
        _item("before-window", "Mon, 07 Sep 2026 07:14:59 GMT"),
        _item("after-cutoff", "Tue, 08 Sep 2026 07:15:01 GMT"),
        _item("missing-time", None),
        _item("missing-title", "Mon, 07 Sep 2026 12:00:00 GMT"),
        _item("missing-url", "Mon, 07 Sep 2026 12:00:00 GMT"),
        _item("empty-body", "Mon, 07 Sep 2026 12:00:00 GMT", summary=""),
        _item(
            "duplicate",
            "Mon, 07 Sep 2026 13:00:00 GMT",
            url="https://example.test/cutoff",
            content="<p>A duplicate URL.</p>",
        ),
    )
    bodies = [boundary_feed]
    for index, source in enumerate(sources[1:], start=1):
        if source["id"] == "elife-recent":
            bodies.append(_feed(
                _item("elife-lower-day", "Mon, 07 Sep 2026 00:00:00 GMT"),
                _item("elife-upper-day", "Tue, 08 Sep 2026 00:00:00 GMT"),
            ))
        else:
            bodies.append(_feed(_item(
                f"story-{index}",
                "Mon, 07 Sep 2026 12:00:00 GMT",
                summary=f"<p>Summary {index}.</p>",
                content=f"<p>Ignored full body {index}.</p>",
            )))
    return tuple(
        FeedCapture(
            source_id=str(source["id"]),
            body=body,
            fetched_at="2026-09-08T07:16:00Z",
            final_url=str(source["feed_url"]),
            status=200,
            headers={"content-type": "application/rss+xml"},
        )
        for source, body in zip(sources, bodies, strict=True)
    )


def test_snapshot_normalizes_inclusive_window_without_linked_page_fetches(tmp_path):
    roster_raw, sources = _write_roster(tmp_path / "roster-source.toml")
    snapshot = tmp_path / "snapshot"

    manifest = write_snapshot(snapshot, roster_raw, sources, _captures(sources), CUTOFF)
    candidates = [json.loads(line) for line in (snapshot / "candidates.jsonl").read_text().splitlines()]
    exclusions = [json.loads(line) for line in (snapshot / "exclusions.jsonl").read_text().splitlines()]

    assert manifest["complete"] is True
    assert manifest["cutoff"] == "2026-09-08T07:15:00Z"
    assert manifest["window_start"] == "2026-09-07T07:15:00Z"
    assert manifest["window_bounds"] == "inclusive"
    assert manifest["candidate_count"] == 10
    assert manifest["candidate_counts"]["bbc-world"] == 2
    assert manifest["candidate_counts"]["elife-recent"] == 2
    assert manifest["exclusion_counts"] == {
        "after_cutoff": 1,
        "before_window": 1,
        "exact_duplicate": 1,
        "missing_timestamp": 1,
        "missing_title": 1,
        "missing_url": 1,
        "unusable_body": 1,
    }
    lower = next(row for row in candidates if row["title"] == "Window-Start")
    assert lower["published_at"] == "2026-09-07T07:15:00Z"
    assert lower["body_kind"] == "content"
    assert "Full body at the lower boundary" in lower["body_html"]
    teaser = next(row for row in candidates if row["source_id"] == "global-voices")
    assert teaser["body_kind"] == "summary"
    assert "Summary 1" in teaser["body_html"]
    assert "Ignored full body" not in teaser["body_html"]
    elife = [row for row in candidates if row["source_id"] == "elife-recent"]
    assert {row["published_precision"] for row in elife} == {"date"}
    assert {row["window_membership"] for row in elife} == {"date_overlap_uncertain"}
    assert {row["published_interval_end"] for row in elife} == {
        "2026-09-08T00:00:00Z",
        "2026-09-09T00:00:00Z",
    }
    assert (snapshot / "roster.toml").read_bytes() == roster_raw
    assert sorted(path.name for path in (snapshot / "feeds").iterdir()) == [
        f"{source_id}.xml" for source_id in sorted(SOURCE_IDS)
    ]
    assert any(row["reason"] == "exact_duplicate" for row in exclusions)


def test_snapshot_replay_is_byte_identical_and_rejects_tampering(tmp_path):
    roster_raw, sources = _write_roster(tmp_path / "roster-source.toml")
    snapshot = tmp_path / "snapshot"
    manifest = write_snapshot(snapshot, roster_raw, sources, _captures(sources), CUTOFF)
    frozen = (snapshot / "candidates.jsonl").read_bytes()
    replayed = tmp_path / "replayed.jsonl"

    result = replay_snapshot(snapshot, replayed)

    assert result["verified"] is True
    assert result["snapshot_id"] == manifest["snapshot_id"]
    assert result["candidate_sha256"] == manifest["candidate_sha256"]
    assert replayed.read_bytes() == frozen

    candidate_file = snapshot / "candidates.jsonl"
    candidate_file.write_bytes(frozen + b"\n")
    with pytest.raises(SnapshotError, match="candidate checksum mismatch"):
        replay_snapshot(snapshot)
    candidate_file.write_bytes(frozen)

    manifest_file = snapshot / "manifest.json"
    manifest_text = manifest_file.read_text()
    changed = json.loads(manifest_text)
    changed["candidate_count"] += 1
    manifest_file.write_text(json.dumps(changed))
    with pytest.raises(SnapshotError, match="candidate count mismatch"):
        replay_snapshot(snapshot)
    manifest_file.write_text(manifest_text)

    changed = json.loads(manifest_text)
    changed["sources"][0]["entry_count"] += 1
    manifest_file.write_text(json.dumps(changed))
    with pytest.raises(SnapshotError, match="snapshot ID mismatch"):
        replay_snapshot(snapshot)
    manifest_file.write_text(manifest_text)

    feed = snapshot / manifest["sources"][0]["raw_feed_file"]
    feed.write_bytes(feed.read_bytes() + b"\n")
    with pytest.raises(SnapshotError, match="raw feed: bbc-world checksum mismatch"):
        replay_snapshot(snapshot)


def test_snapshot_records_source_failure_without_substitution(tmp_path):
    roster_raw, sources = _write_roster(tmp_path / "roster-source.toml")
    captures = list(_captures(sources))
    captures[3] = FeedCapture(
        source_id="balkan-insight",
        body=None,
        fetched_at="2026-09-08T07:16:00Z",
        error="HTTP 503",
    )

    manifest = write_snapshot(tmp_path / "snapshot", roster_raw, sources, tuple(captures), CUTOFF)

    assert manifest["complete"] is False
    assert manifest["source_failures"] == ["balkan-insight"]
    assert manifest["candidate_counts"]["balkan-insight"] == 0
    assert not (tmp_path / "snapshot/feeds/balkan-insight.xml").exists()


def test_replay_verifies_raw_feed_that_failed_to_parse(tmp_path):
    roster_raw, sources = _write_roster(tmp_path / "roster-source.toml")
    captures = list(_captures(sources))
    captures[3] = FeedCapture(
        source_id="balkan-insight",
        body=b"not an RSS or Atom feed",
        fetched_at="2026-09-08T07:16:00Z",
        status=200,
    )
    snapshot = tmp_path / "snapshot"
    manifest = write_snapshot(snapshot, roster_raw, sources, tuple(captures), CUTOFF)

    assert manifest["complete"] is False
    assert replay_snapshot(snapshot)["verified"] is True
    feed = snapshot / "feeds/balkan-insight.xml"
    feed.write_bytes(feed.read_bytes() + b"\n")
    with pytest.raises(SnapshotError, match="raw feed: balkan-insight checksum mismatch"):
        replay_snapshot(snapshot)


def test_equivalent_cutoff_offsets_produce_the_same_snapshot_id(tmp_path):
    roster_raw, sources = _write_roster(tmp_path / "roster-source.toml")
    captures = _captures(sources)
    utc_manifest = write_snapshot(tmp_path / "utc", roster_raw, sources, captures, CUTOFF)
    offset_cutoff = datetime(2026, 9, 8, 9, 15, tzinfo=timezone(timedelta(hours=2)))
    offset_manifest = write_snapshot(
        tmp_path / "offset", roster_raw, sources, captures, offset_cutoff
    )

    assert offset_manifest["snapshot_id"] == utc_manifest["snapshot_id"]
    assert offset_manifest["cutoff"] == utc_manifest["cutoff"]


def test_feed_redirect_chain_cannot_traverse_http(tmp_path):
    _, sources = _write_roster(tmp_path / "roster-source.toml")
    requested_schemes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_schemes.append(request.url.scheme)
        if request.url.path.endswith("bbc-world.xml"):
            return httpx.Response(302, headers={"location": "https://feeds.example.test/middle"})
        if request.url.path == "/middle":
            return httpx.Response(302, headers={"location": "http://feeds.example.test/feed.xml"})
        raise AssertionError("an HTTP redirect target was requested")

    async def fetch() -> FeedCapture:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ) as client:
            return await _fetch_source(client, asyncio.Semaphore(1), sources[0])

    capture = asyncio.run(fetch())

    assert requested_schemes == ["https", "https"]
    assert capture.body is None
    assert capture.error == "feed redirect must remain HTTPS"


def test_roster_rejects_path_traversal_source_id(tmp_path):
    path = tmp_path / "roster.toml"
    _write_roster(path)
    path.write_text(path.read_text().replace('id = "bbc-world"', 'id = "../outside"'))

    with pytest.raises(SnapshotError, match="path-safe lowercase slug"):
        load_roster(path)


@pytest.mark.parametrize("value", ["2026-09-08T07:15:00", "not-a-timestamp"])
def test_cutoff_requires_valid_timezone(value):
    with pytest.raises(SnapshotError):
        parse_cutoff(value)


def test_date_only_interval_must_fit_entirely_for_automatic_window_membership(tmp_path):
    _, sources = _write_roster(tmp_path / "roster-source.toml")
    source = next(value for value in sources if value["id"] == "elife-recent")
    entry = {
        "id": "inside-day",
        "title": "Inside day",
        "link": "https://example.test/inside-day",
        "published": "2026-09-07",
        "published_parsed": time.struct_time((2026, 9, 7, 0, 0, 0, 0, 0, -1)),
        "summary": "<p>Reviewed abstract.</p>",
    }

    candidate, exclusion = _normalize_entry(
        source, entry, 0,
        datetime(2026, 9, 7, 0, 0, tzinfo=UTC),
        datetime(2026, 9, 8, 0, 0, tzinfo=UTC),
        "f" * 64,
    )

    assert exclusion is None
    assert candidate is not None
    assert candidate["published_precision"] == "date"
    assert candidate["published_at"] == "2026-09-07T00:00:00Z"
    assert candidate["published_interval_end"] == "2026-09-08T00:00:00Z"
    assert candidate["window_membership"] == "date_interval_inside"
