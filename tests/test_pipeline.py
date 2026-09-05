from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx

from ereader_digest import feeds as feeds_module
from ereader_digest.models import Config, FeedConfig, PublicationConfig
from ereader_digest.pipeline import run


NOW = datetime(2026, 9, 4, 6, tzinfo=UTC)


def _rss(source: str, guid: str, *, bad_entry: bool = False) -> bytes:
    malformed = """
<item><title>Bad link</title><link>ftp://example.test/file</link>
<pubDate>Fri, 04 Sep 2026 05:00:00 GMT</pubDate></item>""" if bad_entry else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>{source}</title>
<item><title>{source} story</title><guid>{guid}</guid>
<link>http://example.test/{guid}</link><pubDate>Fri, 04 Sep 2026 05:00:00 GMT</pubDate>
<author>Editor</author><description><![CDATA[<p>A useful feed summary for {source}.</p>]]></description></item>
{malformed}
</channel></rss>""".encode()


def test_pipeline_survives_one_bad_feed_and_reruns_cleanly(
    tmp_path: Path, monkeypatch
) -> None:
    payloads = {
        "/one": _rss("One", "shared", bad_entry=True),
        "/two": _rss("Two", "two"),
        "/bad": b"not a feed",
    }
    request_counts: dict[str, int] = {}

    def response(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        request_counts[path] = request_counts.get(path, 0) + 1
        if request.headers.get("If-None-Match") == '"fixture"':
            return httpx.Response(304)
        return httpx.Response(
            200,
            content=payloads[path],
            headers={"Content-Type": "application/rss+xml", "ETag": '"fixture"'},
        )

    transport = httpx.MockTransport(response)
    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=transport, **kwargs)

    monkeypatch.setattr(feeds_module.httpx, "AsyncClient", client)
    config = Config(
        PublicationConfig(
            "Fixture Paper", "en", "UTC", 24, 10, tmp_path, tmp_path / "state.sqlite3",
            2, 1, 2, 100_000,
        ),
        (
            FeedConfig("one", "One", "https://fixture.test/one", 3),
            FeedConfig("two", "Two", "https://fixture.test/two", 2),
            FeedConfig("bad", "Bad", "https://fixture.test/bad", 1),
        ),
    )
    first = run(config, now=NOW)
    second = run(config, now=NOW)

    assert first.output_path.exists()
    assert first.selected_count == second.selected_count == 2
    assert first.feed_failures == second.feed_failures == 1
    assert first.output_path.read_bytes() == second.output_path.read_bytes()
    assert request_counts == {"/one": 2, "/two": 2, "/bad": 2}
