"""Real-socket integration tests for agu's built-in native Kobo Sync server."""
from __future__ import annotations

from datetime import UTC, datetime
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO, StringIO
import json
from pathlib import Path
import threading
import urllib.error
import urllib.request
import zipfile

from PIL import Image
import pytest

from ereader_digest.epub import build_epub
from ereader_digest.kobo_sync import (
    KoboSyncStore,
    SyncToken,
    main as kobo_main,
    make_kobo_server,
    write_kobo_config_snippet,
)
from ereader_digest.models import Edition, Item, PublicationConfig


NOW = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)


def _sample_epub(tmp_path: Path, name: str, day: str = "2026-12-02", title: str = "Morning Agu") -> Path:
    pub = PublicationConfig(
        title=title,
        language="en",
        timezone="UTC",
        hours=24,
        max_items=10,
        output_dir=tmp_path,
        database=tmp_path / "unused.sqlite3",
        concurrency=1,
        connect_timeout_seconds=1,
        read_timeout_seconds=1,
        max_response_bytes=100_000,
    )
    dt = datetime.fromisoformat(f"{day}T07:00:00+00:00")
    item = Item(
        key=f"item-{name}-{day}",
        source_id="src",
        source_name="Example",
        source_priority=0,
        source_item_id=name,
        canonical_url="https://example.org/" + name,
        title=f"Story {name}",
        author="Reporter",
        published_at=dt,
        first_seen_at=dt,
        body_xhtml=f"<p>Fresh morning reporting for {name} on {day}.</p>",
        section="News",
    )
    edition = Edition(
        id=f"urn:agu:{name}:{day}",
        profile_name="reader",
        generated_at=dt,
        publication_date=dt.date(),
        target_reading_minutes=10,
        items=(item,),
    )
    return build_epub(edition, pub, tmp_path / f"{name}.epub")


def _request(url: str, *, method: str = "GET", headers: dict[str, str] | None = None, body: bytes | None = None):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    return urllib.request.urlopen(req, timeout=5)


def test_sync_token_roundtrip_and_legacy_preservation() -> None:
    token = SyncToken(seq=7, kobo="kobo.raw.token")
    encoded = token.encode()
    assert encoded.startswith("AGU.")
    assert SyncToken.decode(encoded) == token
    # Existing raw Kobo store sync token is preserved on first migration.
    assert SyncToken.decode("abc123.def456") == SyncToken(seq=0, kobo="abc123.def456")
    # Corrupt token safely falls back to initial sync.
    assert SyncToken.decode("AGU.!!!not-base64!!!") == SyncToken(seq=0, kobo="")


def test_full_native_kobo_sync_lifecycle_without_calibre(tmp_path: Path) -> None:
    store = KoboSyncStore(tmp_path / "store")
    token = store.ensure_token()
    first_epub = _sample_epub(tmp_path, "day1", "2026-12-01")
    first_bytes = first_epub.read_bytes()
    first_sha = hashlib.sha256(first_bytes).hexdigest()

    published = store.publish(first_epub, profile="drin", day="2026-12-01")
    # Re-publishing the exact same issue is idempotent and does not advance seq.
    again = store.publish(first_epub, profile="drin", day="2026-12-01")
    assert again == published
    assert published.title == "Morning Agu — 1 December 2026"
    assert published.language == "en"

    logs = StringIO()
    server = make_kobo_server(store, port=0, proxy_store=False, log_stream=logs)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    base = f"{origin}/kobo/{token}"
    try:
        with _request(f"{origin}/ping") as resp:
            assert resp.read() == b"pong"

        for bad_url, expected_code in [
            (f"{origin}/", 404),
            (f"{origin}/kobo/{'0' * 32}/v1/initialization", 401),
        ]:
            with pytest.raises(urllib.error.HTTPError) as err:
                _request(bad_url)
            assert err.value.code == expected_code

        # Initialization honors reverse-proxy forwarded headers.
        with _request(
            f"{base}/v1/initialization",
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "pi.example.ts.net"},
        ) as resp:
            assert resp.headers["x-kobo-apitoken"] == "e30="
            resources = json.loads(resp.read())["Resources"]
            assert resources["library_sync"] == f"https://pi.example.ts.net/kobo/{token}/v1/library/sync"
            assert resources["image_host"] == "https://pi.example.ts.net"

        # First sync delivers the published edition.
        with _request(f"{base}/v1/library/sync") as resp:
            sync_token_1 = resp.headers["x-kobo-synctoken"]
            assert sync_token_1.startswith("AGU.")
            payload = json.loads(resp.read())
        assert len(payload) == 1
        entitlement = payload[0]["NewEntitlement"]
        assert entitlement["BookEntitlement"]["Id"] == published.book_id
        assert entitlement["BookMetadata"]["Title"] == "Morning Agu — 1 December 2026"
        download_info = entitlement["BookMetadata"]["DownloadUrls"][0]
        assert download_info["Format"] == "KEPUB"
        assert download_info["DrmType"] == "None"
        assert download_info["Url"].endswith(".kepub.epub")

        # Download the advertised KePub and verify exact Size, ZIP integrity, and koboSpan markup.
        with _request(download_info["Url"]) as resp:
            assert resp.headers["Content-Type"] == "application/epub+zip"
            downloaded_kepub = resp.read()
        assert len(downloaded_kepub) == download_info["Size"]
        with zipfile.ZipFile(BytesIO(downloaded_kepub)) as archive:
            assert archive.testzip() is None
            story_doc = archive.read("EPUB/section-001-news.xhtml").decode("utf-8")
            assert 'id="book-columns"' in story_doc
            assert 'id="book-inner"' in story_doc
            assert 'class="koboSpan"' in story_doc

        # Canonical raw .epub endpoint still serves byte-for-byte original EPUB 3.
        with _request(f"{base}/v1/download/{published.book_id}.epub") as resp:
            assert hashlib.sha256(resp.read()).hexdigest() == first_sha

        # Repeat sync with the returned token yields zero duplicates.
        with _request(f"{base}/v1/library/sync", headers={"x-kobo-synctoken": sync_token_1}) as resp:
            sync_token_2 = resp.headers["x-kobo-synctoken"]
            assert json.loads(resp.read()) == []

        # Stateless cursor: a separate client without a token still receives the edition
        # without corrupting the first device's token.
        with _request(f"{base}/v1/library/sync") as resp:
            assert len(json.loads(resp.read())) == 1

        # Publishing a second day's edition sends only the new edition on next sync.
        second_epub = _sample_epub(tmp_path, "day2", "2026-12-02")
        second = store.publish(second_epub, profile="drin", day="2026-12-02")
        assert second.book_id != published.book_id
        with _request(f"{base}/v1/library/sync", headers={"x-kobo-synctoken": sync_token_2}) as resp:
            sync_token_3 = resp.headers["x-kobo-synctoken"]
            delta = json.loads(resp.read())
        assert [row["NewEntitlement"]["BookEntitlement"]["Id"] for row in delta] == [second.book_id]

        # Metadata, minimalist JPEG cover thumbnail, and reading state roundtrip.
        with _request(f"{base}/v1/library/{second.book_id}/metadata") as resp:
            meta = json.loads(resp.read())
            assert len(meta) == 1 and meta[0]["EntitlementId"] == second.book_id

        with _request(f"{base}/v1/books/{second.book_id}/thumbnail/300/450/false/image.jpg") as resp:
            assert resp.headers["Content-Type"] == "image/jpeg"
            with Image.open(BytesIO(resp.read())) as img:
                assert img.size == (300, 450)

        update = {
            "ReadingStates": [{
                "EntitlementId": second.book_id,
                "StatusInfo": {"Status": "Reading", "TimesStartedReading": 1},
                "CurrentBookmark": {"ProgressPercent": 42},
            }]
        }
        with _request(
            f"{base}/v1/library/{second.book_id}/state",
            method="PUT",
            headers={"Content-Type": "application/json"},
            body=json.dumps(update).encode("utf-8"),
        ) as resp:
            assert json.loads(resp.read())["RequestResult"] == "Success"

        with _request(f"{base}/v1/library/{second.book_id}/state") as resp:
            saved_state = json.loads(resp.read())
            assert saved_state[0]["CurrentBookmark"]["ProgressPercent"] == 42

        # Removing an edition emits IsRemoved=True on the next incremental sync.
        with _request(f"{base}/v1/library/{published.book_id}", method="DELETE") as resp:
            assert resp.status == 204
        with _request(f"{base}/v1/library/sync", headers={"x-kobo-synctoken": sync_token_3}) as resp:
            removed_delta = json.loads(resp.read())
        assert len(removed_delta) == 1
        assert removed_delta[0]["ChangedEntitlement"]["BookEntitlement"]["Id"] == published.book_id
        assert removed_delta[0]["ChangedEntitlement"]["BookEntitlement"]["IsRemoved"] is True
        assert removed_delta[0]["ChangedEntitlement"]["BookMetadata"]["EntitlementId"] == published.book_id

        # Logs never expose the bearer token.
        assert token not in logs.getvalue()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_kobo_store_passthrough_merges_purchased_books_without_leaking_token(tmp_path: Path) -> None:
    seen_upstream: list[tuple[str, str | None]] = []

    class MockKoboStore(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            seen_upstream.append((self.path, self.headers.get("x-kobo-synctoken")))
            if self.path == "/v1/initialization":
                data = json.dumps({
                    "Resources": {
                        "library_sync": "https://storeapi.kobo.com/v1/library/sync",
                        "store_host": "www.kobo.com",
                        "custom_upstream_key": "preserved",
                    }
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path == "/v1/library/sync":
                data = json.dumps([{"NewEntitlement": {"BookEntitlement": {"Id": "purchased-book-1"}}}]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("x-kobo-synctoken", "kobo.next.cursor")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path == "/v1/user/profile":
                data = json.dumps({"User": "ok"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_error(404)

    upstream = HTTPServer(("127.0.0.1", 0), MockKoboStore)
    up_thread = threading.Thread(target=upstream.serve_forever)
    up_thread.start()

    store = KoboSyncStore(tmp_path / "store")
    token = store.ensure_token()
    edition = store.publish(_sample_epub(tmp_path, "local", "2026-12-02"), day="2026-12-02")

    server = make_kobo_server(
        store,
        port=0,
        public_url="https://pi.example.ts.net",
        proxy_store=True,
        kobo_store_origin=f"http://127.0.0.1:{upstream.server_port}",
    )
    srv_thread = threading.Thread(target=server.serve_forever)
    srv_thread.start()
    base = f"http://127.0.0.1:{server.server_port}/kobo/{token}"
    try:
        with _request(f"{base}/v1/initialization") as resp:
            resources = json.loads(resp.read())["Resources"]
            assert resources["custom_upstream_key"] == "preserved"
            assert resources["library_sync"] == f"https://pi.example.ts.net/kobo/{token}/v1/library/sync"

        with _request(f"{base}/v1/library/sync", headers={"x-kobo-synctoken": "kobo.initial.cursor"}) as resp:
            merged_token = SyncToken.decode(resp.headers["x-kobo-synctoken"])
            items = json.loads(resp.read())

        ids = [row["NewEntitlement"]["BookEntitlement"]["Id"] for row in items]
        assert ids == [edition.book_id, "purchased-book-1"]
        assert merged_token.kobo == "kobo.next.cursor"
        assert merged_token.seq == edition.seq

        with _request(f"{base}/v1/user/profile") as resp:
            assert json.loads(resp.read()) == {"User": "ok"}

        # Upstream never sees our private /kobo/<token> path or AGU token wrapper.
        assert all(token not in path for path, _ in seen_upstream)
        assert ("/v1/library/sync", "kobo.initial.cursor") in seen_upstream
    finally:
        server.shutdown()
        srv_thread.join()
        server.server_close()
        upstream.shutdown()
        up_thread.join()
        upstream.server_close()


def test_bind_policy_config_snippet_and_cli(tmp_path: Path, capsys) -> None:
    store = KoboSyncStore(tmp_path / "store")
    with pytest.raises(ValueError, match="allow-lan-http"):
        make_kobo_server(store, host="0.0.0.0", port=0)

    with pytest.raises(ValueError, match="localhost"):
        write_kobo_config_snippet(store, "http://127.0.0.1:8787", tmp_path / "bad.conf")

    snippet = write_kobo_config_snippet(store, "https://pi.example.ts.net", tmp_path / "kobo.conf")
    text = snippet.read_text(encoding="utf-8")
    token = store.read_token()
    assert f"api_endpoint=https://pi.example.ts.net/kobo/{token}" in text
    assert "image_host=https://pi.example.ts.net" in text
    with pytest.raises(FileExistsError):
        write_kobo_config_snippet(store, "https://pi.example.ts.net", tmp_path / "kobo.conf")

    epub = _sample_epub(tmp_path, "cli", "2026-12-02")
    assert kobo_main(["publish", "--store", str(tmp_path / "store"), "--epub", str(epub), "--date", "2026-12-02"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["issue_date"] == "2026-12-02"
    assert kobo_main(["list", "--store", str(tmp_path / "store")]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 1 and listed[0]["book_id"] == out["book_id"]


def test_kobo_prune_archives_older_editions_over_incremental_sync(tmp_path: Path, capsys) -> None:
    store = KoboSyncStore(tmp_path / "store")
    token = store.ensure_token()
    published = [
        store.publish(_sample_epub(tmp_path, f"d{day}", f"2026-12-0{day}"), day=f"2026-12-0{day}")
        for day in (1, 2, 3, 4)
    ]

    server = make_kobo_server(store, host="127.0.0.1", port=0, proxy_store=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with _request(f"{base}/kobo/{token}/v1/library/sync") as first:
            assert first.status == 200
            assert len(json.loads(first.read())) == 4
            sync_token = first.headers["x-kobo-synctoken"]

        # Keep only the 2 newest issues (Dec 3 & Dec 4) and delete pruned files from disk.
        assert kobo_main([
            "prune", "--store", str(tmp_path / "store"), "--keep", "2", "--delete-files"
        ]) == 0
        prune_out = json.loads(capsys.readouterr().out)
        assert prune_out["pruned_count"] == 2
        assert set(prune_out["pruned_book_ids"]) == {published[0].book_id, published[1].book_id}
        assert len(store.list_editions()) == 2
        assert not (store.books_dir / published[0].filename).exists()
        assert (store.books_dir / published[3].filename).is_file()

        # Next Kobo Sync receives ChangedEntitlement IsRemoved=True + BookMetadata for Dec 1 & Dec 2.
        with _request(
            f"{base}/kobo/{token}/v1/library/sync",
            headers={"x-kobo-synctoken": sync_token},
        ) as second:
            assert second.status == 200
            payload = json.loads(second.read())
            assert len(payload) == 2
            removed_ids = {
                entry["ChangedEntitlement"]["BookEntitlement"]["Id"]
                for entry in payload
            }
            assert removed_ids == {published[0].book_id, published[1].book_id}
            assert all(entry["ChangedEntitlement"]["BookEntitlement"]["IsRemoved"] is True for entry in payload)
            assert all("BookMetadata" in entry["ChangedEntitlement"] for entry in payload)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_kobo_deduplicates_agu_title_and_serves_standard_epub_with_editorial_cover(tmp_path: Path) -> None:
    store = KoboSyncStore(tmp_path / "store")
    token = store.ensure_token()
    epub = _sample_epub(tmp_path, "agu-day", "2026-12-02", title="agu")
    published = store.publish(epub, profile="drin", day="2026-12-02")

    # Shelf title strips redundant "agu — " prefix so Kobo shows "2 December 2026" by "agu".
    assert published.title == "2 December 2026"
    assert published.author == "agu"

    server = make_kobo_server(
        store, host="127.0.0.1", port=0, proxy_store=False, cover_style="aperture", kepub=False
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}/kobo/{token}"
    try:
        with _request(f"{base}/v1/library/sync") as resp:
            payload = json.loads(resp.read())
        meta = payload[0]["NewEntitlement"]["BookMetadata"]
        assert meta["Title"] == "2 December 2026"
        assert meta["Contributors"] == ["agu"]
        assert meta["DownloadUrls"][0]["Format"] == "EPUB3"
        assert "Story agu-day" in meta["Description"]

        with _request(f"{base}/v1/books/{published.book_id}/thumbnail/300/450/false/image.jpg") as resp:
            assert resp.headers["Content-Type"] == "image/jpeg"
            with Image.open(BytesIO(resp.read())) as img:
                assert img.size == (300, 450)
                # Bottom paper obi band is strictly white, upper sky is deep pre-dawn dark.
                top_luma = img.convert("L").getpixel((10, 10))
                obi_luma = img.convert("L").getpixel((10, 440))
                assert top_luma < 60
                assert obi_luma > 245
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_kobo_republish_after_delete_mints_fresh_book_id(tmp_path: Path) -> None:
    store = KoboSyncStore(tmp_path / "store")
    epub = _sample_epub(tmp_path, "repub", "2026-12-03", title="agu")
    first = store.publish(epub, profile="default", day="2026-12-03")
    store.save_reading_state(first.book_id, {"ProgressPercent": 12})
    assert store.mark_removed(first.book_id) is True

    republished = store.publish(epub, profile="default", day="2026-12-03")
    assert republished.removed is False
    assert republished.book_id != first.book_id
    assert republished.seq > first.seq
    assert store.publish(epub, profile="default", day="2026-12-03").book_id == republished.book_id
    assert store.get_reading_state(republished)["StatusInfo"]["Status"] == "ReadyToRead"


def test_kobo_collection_pinning_prune_exemption_and_shelf_ui(tmp_path: Path, capsys) -> None:
    store = KoboSyncStore(tmp_path / "store")
    token = store.ensure_token()
    editions = [
        store.publish(_sample_epub(tmp_path, f"issue-{day}", f"2026-12-0{day}", title="agu"), day=f"2026-12-0{day}")
        for day in (3, 4, 5, 6)
    ]

    server = make_kobo_server(store, host="127.0.0.1", port=0, proxy_store=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}/kobo/{token}"
    try:
        # Adding Dec 3 to a Kobo Collection ("Saved") pins it automatically.
        with _request(
            f"{base}/v1/library/tags",
            method="POST",
            headers={"Content-Type": "application/json"},
            body=json.dumps({
                "Name": "Saved",
                "Items": [{"RevisionId": editions[0].book_id, "Type": "ProductRevisionTagItem"}],
            }).encode("utf-8"),
        ) as resp:
            assert resp.status == 201
            tag_id = json.loads(resp.read())
        assert store.get_edition(editions[0].book_id).pinned is True

        # Prune keep_latest=2 rotates off Dec 4 (unpinned) while preserving pinned Dec 3 + newest Dec 5 & Dec 6!
        pruned = store.prune(keep_latest=2)
        assert [ed.book_id for ed in pruned] == [editions[1].book_id]
        active_dates = {ed.issue_date for ed in store.list_editions()}
        assert active_dates == {"2026-12-03", "2026-12-05", "2026-12-06"}

        # Removing Dec 3 from the Collection unpins it.
        with _request(
            f"{base}/v1/library/tags/{tag_id}/items/delete",
            method="POST",
            headers={"Content-Type": "application/json"},
            body=json.dumps({
                "Items": [{"RevisionId": editions[0].book_id, "Type": "ProductRevisionTagItem"}],
            }).encode("utf-8"),
        ) as resp:
            assert resp.status == 200
        assert store.get_edition(editions[0].book_id).pinned is False

        # CLI keep/unkeep work by YYYY-MM-DD date.
        assert kobo_main(["keep", "2026-12-03", "--store", str(tmp_path / "store")]) == 0
        assert json.loads(capsys.readouterr().out)["pinned"] is True
        assert kobo_main(["unkeep", "2026-12-03", "--store", str(tmp_path / "store")]) == 0
        assert json.loads(capsys.readouterr().out)["pinned"] is False

        # Private /shelf HTML UI renders active + removed editions without leaking the bearer token.
        with _request(f"{base}/shelf") as resp:
            html_page = resp.read().decode("utf-8")
            assert "3 December 2026" in html_page
            assert "4 December 2026" in html_page
            assert token not in html_page

        # POST /shelf saves Dec 3 and restores Dec 4.
        with _request(
            f"{base}/shelf",
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=f"action=keep&book_id={editions[0].book_id}".encode("utf-8"),
        ) as resp:
            assert "Saved" in resp.read().decode("utf-8")
        assert store.get_edition(editions[0].book_id).pinned is True

        with _request(
            f"{base}/shelf",
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=f"action=restore&book_id={editions[1].book_id}".encode("utf-8"),
        ) as resp:
            assert "Restored" in resp.read().decode("utf-8")
        assert any(ed.issue_date == "2026-12-04" and ed.pinned for ed in store.list_editions())

        # CLI remove -> list --all -> restore (both pinned and --no-pin).
        assert kobo_main(["remove", "--book-id", "2026-12-04", "--store", str(tmp_path / "store")]) == 0
        capsys.readouterr()
        assert kobo_main(["list", "--all", "--store", str(tmp_path / "store")]) == 0
        all_rows = json.loads(capsys.readouterr().out)
        assert any(r["issue_date"] == "2026-12-04" and r["removed"] is True for r in all_rows)

        assert kobo_main(["restore", "2026-12-04", "--store", str(tmp_path / "store")]) == 0
        restored_out = json.loads(capsys.readouterr().out)
        assert restored_out["restored"] is True
        assert restored_out["pinned"] is True

        assert kobo_main(["remove", "--book-id", "2026-12-04", "--store", str(tmp_path / "store")]) == 0
        capsys.readouterr()
        assert kobo_main(["restore", "2026-12-04", "--no-pin", "--store", str(tmp_path / "store")]) == 0
        restored_unpinned = json.loads(capsys.readouterr().out)
        assert restored_unpinned["restored"] is True
        assert restored_unpinned["pinned"] is False
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_kobo_upstream_tag_pins_local_book_and_proxies_delete(tmp_path: Path) -> None:
    """When a collection is created empty upstream, adding an agu book pins it and deleting proxies upstream."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    upstream_calls: list[tuple[str, str]] = []

    class FakeUpstream(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            upstream_calls.append(("POST", self.path))
            body = json.dumps("upstream-tag-uuid").encode("utf-8")
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_DELETE(self) -> None:
            upstream_calls.append(("DELETE", self.path))
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    up = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
    up_thread = threading.Thread(target=up.serve_forever, daemon=True)
    up_thread.start()

    store = KoboSyncStore(tmp_path / "store")
    token = store.ensure_token()
    ed = store.publish(_sample_epub(tmp_path, "d8", day="2026-12-08"), day="2026-12-08")
    server = make_kobo_server(
        store,
        host="127.0.0.1",
        port=0,
        proxy_store=True,
        kobo_store_origin=f"http://127.0.0.1:{up.server_port}",
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}/kobo/{token}"
        # 1. User creates empty collection "saved agu editions" -> forwarded to upstream Kobo Store
        with _request(
            f"{base}/v1/library/tags",
            method="POST",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"Name": "saved agu editions", "Items": []}).encode("utf-8"),
        ) as resp:
            assert resp.status == 201
            tag_id = json.loads(resp.read())
            assert tag_id == "upstream-tag-uuid"

        # 2. User adds Dec 8 to that collection -> pinned locally!
        with _request(
            f"{base}/v1/library/tags/{tag_id}/items",
            method="POST",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"items": [{"revisionId": ed.book_id}]}).encode("utf-8"),
        ) as resp:
            assert resp.status == 201
        assert store.get_edition(ed.book_id).pinned is True

        # 3. Deleting the upstream collection unpins Dec 8 AND proxies DELETE to upstream Kobo Store!
        with _request(f"{base}/v1/library/tags/{tag_id}", method="DELETE") as resp:
            assert resp.status == 200
        assert store.get_edition(ed.book_id).pinned is False
        assert ("DELETE", f"/v1/library/tags/{tag_id}") in upstream_calls
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
        up.shutdown()
        up_thread.join()
        up.server_close()
