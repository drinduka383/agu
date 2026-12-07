"""Tests for agu's editorial e-ink cover generator and Prishtina contour asset."""
from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

from PIL import Image

from ereader_digest.cover import (
    CoverInfo,
    _load_prishtina_contours,
    extract_cover_info,
    format_description,
    render_cover_jpeg,
    render_cover_png,
)
from ereader_digest.epub import build_epub
from ereader_digest.models import Edition, Item, PublicationConfig


def _bilingual_epub(tmp_path: Path) -> Path:
    pub = PublicationConfig(
        title="agu",
        language="en",
        timezone="Europe/Belgrade",
        hours=24,
        max_items=10,
        output_dir=tmp_path,
        database=tmp_path / "unused.sqlite3",
        concurrency=1,
        connect_timeout_seconds=1,
        read_timeout_seconds=1,
        max_response_bytes=100_000,
    )
    dt = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
    items = (
        Item(
            key="item-1",
            source_id="robotics",
            source_name="MIT News",
            source_priority=1,
            source_item_id="1",
            canonical_url="https://example.org/1",
            title="Tendon-driven finger exoskeleton cuts actuator mass in half",
            author=None,
            published_at=dt,
            first_seen_at=dt,
            body_xhtml="<p>Engineering details about compliant tendon actuators.</p>",
            section="Robotics",
            language="en",
            estimated_reading_minutes=4,
        ),
        Item(
            key="item-2",
            source_id="rel",
            source_name="Radio Evropa e Lirë",
            source_priority=2,
            source_item_id="2",
            canonical_url="https://example.org/2",
            title="KEK modernizimi i njësive energjetike në Kosovë",
            author=None,
            published_at=dt,
            first_seen_at=dt,
            body_xhtml="<p>Raportim vendor në gjuhën shqipe mbi rrjetin energjetik.</p>",
            section="Local",
            language="sq",
            estimated_reading_minutes=3,
        ),
        Item(
            key="item-3",
            source_id="science",
            source_name="Quanta",
            source_priority=1,
            source_item_id="3",
            canonical_url="https://example.org/3",
            title="Open-weight reasoning models without scale bloat",
            author=None,
            published_at=dt,
            first_seen_at=dt,
            body_xhtml="<p>Architectural notes on small reasoning transformers.</p>",
            section="Science",
            language="en",
            estimated_reading_minutes=4,
        ),
    )
    edition = Edition(
        id="urn:agu:2026-12-02",
        profile_name="drin",
        generated_at=dt,
        publication_date=dt.date(),
        target_reading_minutes=11,
        items=items,
    )
    return build_epub(edition, pub, tmp_path / "agu-2026-12-02.epub")


def test_prishtina_contour_asset_loads_offline() -> None:
    contours = _load_prishtina_contours()
    assert len(contours) >= 50
    assert any(is_index for is_index, _ in contours)
    assert any(not is_index for is_index, _ in contours)


def test_extract_cover_info_reads_bilingual_epub_metadata(tmp_path: Path) -> None:
    epub_path = _bilingual_epub(tmp_path)
    info = extract_cover_info(epub_path, issue_date="2026-12-02", title="2 December 2026")
    assert info.story_count == 3
    assert info.reading_minutes == 11
    assert info.languages == ("en", "sq")
    assert info.lead_headline == "Tendon-driven finger exoskeleton cuts actuator mass in half"
    assert info.secondary_headlines == (
        "KEK modernizimi i njësive energjetike në Kosovë",
        "Open-weight reasoning models without scale bloat",
    )
    assert [sec for sec, _ in info.sections] == ["Robotics", "Local", "Science"]
    desc = format_description(info)
    assert "2 December 2026" in desc
    assert "~11 min" in desc
    assert "EN / SQ" in desc
    assert "Tendon-driven finger exoskeleton" in desc


def test_render_cover_aperture_and_broadsheet_sizes(tmp_path: Path) -> None:
    info = extract_cover_info(_bilingual_epub(tmp_path), issue_date="2026-12-02", title="2 December 2026")
    for style in ("aperture", "broadsheet"):
        for size in ((149, 198), (300, 450), (600, 800)):
            jpeg = render_cover_jpeg(info, size[0], size[1], style=style)
            with Image.open(BytesIO(jpeg)) as img:
                assert img.format == "JPEG"
                assert img.size == size
                gray = img.convert("L")
                if style == "aperture":
                    # Flat matte dark top transitioning sharply into strict pure-white bottom obi
                    assert gray.getpixel((6, 6)) < 60
                    assert gray.getpixel((6, size[1] - 6)) > 245
                else:
                    # Newsprint paper broadsheet has bright margins
                    assert gray.getpixel((4, 4)) > 230

    full_png = render_cover_png(info, 1072, 1448, style="aperture")
    assert len(full_png) < 220_000
    with Image.open(BytesIO(full_png)) as png_img:
        assert png_img.format == "PNG"
        assert png_img.mode == "L"
        assert png_img.size == (1072, 1448)
        png_upper = png_img.crop((0, 0, 1072, 1000)).tobytes()

    full_jpeg = render_cover_jpeg(info, 1072, 1448, style="aperture")
    assert len(full_jpeg) < 350_000
    with Image.open(BytesIO(full_jpeg)) as img:
        assert img.format == "JPEG"
        assert img.mode == "L"
        assert img.size == (1072, 1448)
        # Matte upper field remains uniformly dark down to the obi boundary (no gradient)
        top_strip = img.crop((0, 0, 1072, 40)).tobytes()
        low_field_strip = img.crop((0, int(1448 * 0.65), 1072, int(1448 * 0.69))).tobytes()
        obi_strip = img.crop((0, int(1448 * 0.72), 1072, int(1448 * 0.74))).tobytes()
        assert sum(top_strip) / len(top_strip) < 30
        assert sum(low_field_strip) / len(low_field_strip) < 35
        assert sum(obi_strip) / len(obi_strip) > 250
        # Zero dark-field pixels cross the 4-bit e-ink truncation boundary (0..15 -> L0)
        jpg_upper = img.crop((0, 0, 1072, 1000)).tobytes()
        assert sum(1 for raw, dec in zip(png_upper, jpg_upper) if raw == 0 and dec >= 16) == 0


def test_render_cover_handles_minimal_cover_info() -> None:
    minimal = CoverInfo(issue_date="2026-12-02", title="2 December 2026")
    for style in ("aperture", "broadsheet"):
        jpeg = render_cover_jpeg(minimal, 300, 450, style=style)
        with Image.open(BytesIO(jpeg)) as img:
            assert img.size == (300, 450)
