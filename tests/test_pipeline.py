from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import httpx

from ereader_digest import feeds as feeds_module
from ereader_digest.unified import build_edition, load_agu_config

NOW = datetime(2026, 9, 4, 6, tzinfo=UTC)


def _rss(source: str, guid: str, *, bad_entry: bool = False) -> bytes:
    malformed = (
        '<item><title>Bad link</title><link>ftp://example.test/file</link>'
        '<pubDate>Fri, 04 Sep 2026 05:00:00 GMT</pubDate></item>'
        if bad_entry
        else ""
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<rss version="2.0"><channel><title>{source}</title>'
        f'<item><title>{source} story</title><guid>{guid}</guid>'
        f'<link>https://example.test/{guid}</link><pubDate>Fri, 04 Sep 2026 05:00:00 GMT</pubDate>'
        f'<author>Editor</author><description><![CDATA[<p>Scientists in the {source} international laboratory published new open-source telemetry results covering European grid stability, robotics sensors, and climate instrumentation deployed across twelve monitoring stations this morning.</p>]]></description></item>'
        f'{malformed}</channel></rss>'
    ).encode()


def test_unified_build_survives_bad_feed_and_uses_etag_cache(tmp_path: Path, monkeypatch) -> None:
    payloads = {
        "/one": _rss("One", "one-item", bad_entry=True),
        "/two": _rss("Two", "two-item"),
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
    monkeypatch.setattr(feeds_module.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))

    cfg_path = tmp_path / "agu.toml"
    cfg_path.write_text(
        '[edition]\ntitle = "Fixture Paper"\ntimezone = "UTC"\nfetch_images = false\n'
        '[[feeds]]\nid = "one"\nname = "One"\nurl = "https://fixture.test/one"\npriority = 3\n'
        '[[feeds]]\nid = "two"\nname = "Two"\nurl = "https://fixture.test/two"\npriority = 2\n'
        '[[feeds]]\nid = "bad"\nname = "Bad"\nurl = "https://fixture.test/bad"\npriority = 1\n',
        encoding="utf-8",
    )
    cfg = load_agu_config(cfg_path)
    first = build_edition(cfg, as_of=NOW, output_path=tmp_path / "first.epub")
    second = build_edition(cfg, as_of=NOW, output_path=tmp_path / "second.epub", review=True)

    assert Path(first["epub_path"]).exists()
    assert first["story_count"] == 2
    assert request_counts == {"/one": 2, "/two": 2, "/bad": 2}
    assert second["story_count"] == 0  # Already published in SQLite continuity


def test_full_feed_content_retains_clean_publication_structure(tmp_path: Path, monkeypatch) -> None:
    fixtures = Path(__file__).parent / "fixtures"
    entries = "".join(
        f'<item><title>{name}</title><guid>{name}</guid><link>https://example.test/{name}</link>'
        '<pubDate>Fri, 04 Sep 2026 05:00:00 GMT</pubDate>'
        f'<content:encoded><![CDATA[{(fixtures / name).read_text(encoding="utf-8")}]]></content:encoded></item>'
        for name in ("raspberry-pi.html", "nasa-details.html", "nasa-press-footer.html")
    )
    payload = (
        '<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
        f'<channel><title>Fixtures</title>{entries}</channel></rss>'
    ).encode()

    def response(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://fixture.test/feed":
            return httpx.Response(200, content=payload, headers={"content-type": "application/rss+xml"})
        return httpx.Response(404)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(response), **kwargs))

    cfg_path = tmp_path / "agu.toml"
    cfg_path.write_text(
        '[edition]\ntitle = "Quality Paper"\ntimezone = "UTC"\nfetch_images = false\n'
        'minimum_minutes = 1\ntarget_minutes = 20\nmaximum_minutes = 30\n'
        '[[feeds]]\nid = "fixtures"\nname = "Fixtures"\nurl = "https://fixture.test/feed"\n'
        'section = "Fixtures"\nextract_linked_pages = true\n',
        encoding="utf-8",
    )
    result = build_edition(load_agu_config(cfg_path), as_of=NOW, output_path=tmp_path / "quality.epub")
    assert result["story_count"] == 3
    with ZipFile(result["epub_path"]) as archive:
        fixture_files = sorted(n for n in archive.namelist() if n.startswith("EPUB/section-001-fixtures"))
        assert len(fixture_files) == 3
        pages = [archive.read(name).decode() for name in fixture_files]
        body = "\n".join(pages)
        ns = {"h": "http://www.w3.org/1999/xhtml"}
        for page_text in pages:
            root = ET.fromstring(page_text)
            assert not root.findall(".//h:pre", ns)
            assert not root.findall(".//h:figure", ns)
        assert "This article includes a code example in the original source." in body
        assert "A visualization scientist" in body and "A consultant" in body
        for residue in ("figcaption", "Last Updated", "-end-", "subscribe", "pre-production"):
            assert residue not in body
