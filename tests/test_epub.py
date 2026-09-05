from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest

from ereader_digest import epub as epub_module
from ereader_digest.epub import build_epub
from ereader_digest.models import Edition, Item, PublicationConfig


NOW = datetime(2026, 9, 4, 6, tzinfo=UTC)


def _publication(tmp_path: Path) -> PublicationConfig:
    return PublicationConfig(
        title="Test Paper",
        language="en",
        timezone="UTC",
        hours=24,
        max_items=10,
        output_dir=tmp_path,
        database=tmp_path / "state.sqlite3",
        concurrency=3,
        connect_timeout_seconds=1,
        read_timeout_seconds=1,
        max_response_bytes=100_000,
    )


def sample_item() -> Item:
    return Item(
        key="a" * 64,
        source_id="source",
        source_name="Example Source",
        source_priority=1,
        source_item_id="one",
        canonical_url="https://example.test/story?a=1&amp;b=2",
        title="A <safe> title",
        author="Ada Lovelace",
        published_at=NOW,
        first_seen_at=NOW,
        body_xhtml="<p>Readable &amp; safe.</p>",
        has_full_feed_content=True,
    )


def sample_edition() -> Edition:
    return Edition(
        id="urn:sha256:" + "b" * 64,
        profile_name="Test Paper",
        generated_at=NOW,
        publication_date=NOW.date(),
        target_reading_minutes=None,
        items=(sample_item(),),
    )


def test_epub_is_deterministic_and_has_required_structure(tmp_path: Path) -> None:
    first = build_epub(sample_edition(), _publication(tmp_path), tmp_path / "first.epub")
    second = build_epub(sample_edition(), _publication(tmp_path), tmp_path / "second.epub")
    assert first.read_bytes() == second.read_bytes()

    with ZipFile(first) as archive:
        names = archive.namelist()
        assert names[0] == "mimetype"
        assert archive.getinfo("mimetype").compress_type == ZIP_STORED
        assert archive.read("mimetype") == b"application/epub+zip"
        assert "EPUB/package.opf" in names
        assert "EPUB/nav.xhtml" in names
        nav = archive.read("EPUB/nav.xhtml").decode()
        section = archive.read("EPUB/section-001-example-source.xhtml").decode()
        assert "Example Source" in nav and "A &lt;safe&gt; title" in nav
        assert "Ada Lovelace" in section
        assert "~1 min" in section
        assert "Read the original source" in section


def test_invalid_epub_does_not_replace_an_existing_issue(
    tmp_path: Path, monkeypatch
) -> None:
    output = tmp_path / "issue.epub"
    output.write_bytes(b"previous valid issue")
    monkeypatch.setattr(epub_module, "_title_page", lambda *_: "<broken")

    with pytest.raises(ValueError, match="invalid EPUB"):
        build_epub(sample_edition(), _publication(tmp_path), output)

    assert output.read_bytes() == b"previous valid issue"
    assert not output.with_suffix(".epub.tmp").exists()
