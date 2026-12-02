from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
from xml.etree import ElementTree as ET
from zipfile import ZipFile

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


def test_full_feed_content_retains_publication_structure(tmp_path: Path, monkeypatch) -> None:
    fixtures = Path(__file__).parent / "fixtures"
    entries = "".join(
        f'<item><title>{name}</title><guid>{name}</guid><link>https://example.test/{name}</link>'
        '<pubDate>Fri, 04 Sep 2026 05:00:00 GMT</pubDate>'
        f'<content:encoded><![CDATA[{(fixtures / name).read_text(encoding="utf-8")}]]></content:encoded></item>'
        for name in ("raspberry-pi.html", "nasa-details.html", "nasa-press-footer.html")
    )
    payload = ('<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
               f'<channel><title>Fixtures</title>{entries}</channel></rss>').encode()
    requests = []
    def response(request):
        url = str(request.url)
        requests.append(url)
        if url == "https://fixture.test/feed":
            return httpx.Response(200, content=payload, headers={"content-type": "application/rss+xml"})
        assert url in {"https://example.test/engine.jpg", "https://example.test/cardputer.jpeg"}
        return httpx.Response(404)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(response), **kwargs))
    config = Config(
        PublicationConfig("Quality Paper", "en", "UTC", 24, 10, tmp_path,
                          tmp_path / "quality.sqlite3", 2, 1, 2, 100_000),
        (FeedConfig("fixtures", "Fixtures", "https://fixture.test/feed", extract_linked_pages=True),),
    )
    result = run(config, now=NOW)
    assert result.selected_count == 3 and result.article_failures == result.feed_failures == 0
    assert requests == [
        "https://fixture.test/feed",
        "https://example.test/engine.jpg",
        "https://example.test/cardputer.jpeg",
    ]
    with ZipFile(result.output_path) as archive:
        fixture_files = sorted(n for n in archive.namelist() if n.startswith("EPUB/section-001-fixtures"))
        assert len(fixture_files) == 3
        pages = [archive.read(name).decode() for name in fixture_files]
        body = "\n".join(pages)
        ns = {"h": "http://www.w3.org/1999/xhtml"}
        for page_text in pages:
            root = ET.fromstring(page_text)
            assert not root.findall(".//h:pre", ns)
            assert not root.findall(".//h:figure", ns)
            assert not root.findall(".//h:ul", ns)
            assert not root.findall(".//h:ol", ns)
        assert "This article includes a code example in the original source." in body
        assert "A visualization scientist; A test director; An engineer; An accessibility researcher; A consultant." in body
        for residue in ("figcaption", "Last Updated", "-end-", "subscribe", "pre-production"):
            assert residue not in body
