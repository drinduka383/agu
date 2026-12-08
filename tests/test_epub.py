from datetime import UTC, datetime
from dataclasses import replace
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile
from xml.etree import ElementTree as ET
from io import BytesIO

import pytest
from PIL import Image

from ereader_digest import epub as epub_module
from ereader_digest.epub import build_epub
from ereader_digest.extract import clean_to_xhtml
from ereader_digest.models import Edition, Item, PublicationConfig
from ereader_digest.models import ArticleImage
from ereader_digest.images import prepare_image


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


def test_editions_without_exact_seconds_keep_native_per_item_estimates():
    edition = replace(sample_edition(), items=(
        replace(sample_item(), estimated_reading_minutes=2),
        replace(sample_item(), key="c" * 64, estimated_reading_minutes=3),
    ))

    assert edition.reading_time_seconds is None
    assert edition.estimated_reading_minutes == 5


def quality_edition() -> Edition:
    fixtures = Path(__file__).parent / "fixtures"
    return replace(sample_edition(), items=tuple(
        replace(sample_item(), key=str(index) * 64,
                source_name="Raspberry Pi" if index == 1 else "NASA",
                title="A descriptive article title with " + "additional detail " * 8,
                body_xhtml=clean_to_xhtml((fixtures / name).read_text(encoding="utf-8"), "https://example.test/story"))
        for index, name in enumerate(("raspberry-pi.html", "nasa-details.html", "nasa-press-footer.html", "structured-article.html"), 1)
    ))


def image_edition() -> Edition:
    items = []
    for index, format in enumerate(('JPEG', 'PNG'), 1):
        output = BytesIO()
        with Image.new('RGB', (800, 600), '#526879') as image:
            image.save(output, format=format)
        asset = prepare_image(ArticleImage('https://example.test/photo', 'Device & display', 'Photo <caption> & credit'),
                              output.getvalue(), 'image/jpeg' if format == 'JPEG' else 'image/png')
        items.append(replace(sample_item(), key=str(index)*64, image=asset))
    return replace(sample_edition(), items=tuple(items))


def test_images_are_local_manifested_decodable_and_deterministic(tmp_path):
    edition = image_edition()
    first = build_epub(edition, _publication(tmp_path), tmp_path/'images.epub')
    second = build_epub(edition, _publication(tmp_path), tmp_path/'images-again.epub')
    assert first.read_bytes() == second.read_bytes()
    with ZipFile(first) as archive:
        ns = {'h':'http://www.w3.org/1999/xhtml', 'opf':'http://www.idpf.org/2007/opf'}
        package = ET.fromstring(archive.read('EPUB/package.opf'))
        resources = {n.get('href'): n.get('media-type') for n in package.findall('.//opf:item', ns)}
        root = ET.fromstring(archive.read('EPUB/section-001-example-source.xhtml'))
        root2 = ET.fromstring(archive.read('EPUB/section-001-example-source-02.xhtml'))
        figures = root.findall('.//h:figure', ns) + root2.findall('.//h:figure', ns)
        assert len(figures) == 2
        first_article = root.find('.//h:article', ns)
        assert [node.tag.rsplit('}', 1)[-1] for node in first_article] == ['h2', 'p', 'figure', 'p', 'p']
        for figure in figures:
            image = figure.find('h:img', ns)
            path = image.get('src')
            assert path.startswith('images/') and resources[path] in {'image/jpeg', 'image/png'}
            assert image.get('alt') == 'Device & display'
            assert figure.find('h:figcaption', ns).text == 'Photo <caption> & credit'
            with Image.open(BytesIO(archive.read('EPUB/'+path))) as decoded:
                decoded.verify()
            assert root.find('.//h:a/h:img', ns) is None


def test_quality_issue_has_compact_toc_and_structured_articles(tmp_path: Path) -> None:
    edition = quality_edition()
    issue = build_epub(edition, _publication(tmp_path), tmp_path / "quality.epub")
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    with ZipFile(issue) as archive:
        nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
        sections = nav.findall(".//h:nav/h:ol/h:li", ns)
        titles = nav.findall(".//h:nav/h:ol/h:li/h:ol/h:li/h:a", ns)
        assert len(sections) == 2 and len(titles) == 4
        assert all(len(n.text) <= 72 and n.text.endswith("…") for n in titles)
        issue_date = nav.find(".//h:p[@class='issue-date']", ns)
        assert issue_date is not None and issue_date.text == "4 September 2026"
        assert all(section.find("h:a", ns).get("class") == "section-label" for section in sections)
        for link in nav.findall(".//h:a", ns):
            path, _, anchor = link.get("href").partition("#")
            page = ET.fromstring(archive.read("EPUB/" + path))
            if anchor:
                assert page.find(f".//*[@id='{anchor}']") is not None
        text = archive.read("EPUB/section-001-raspberry-pi.xhtml").decode()
        assert edition.items[0].title in text
        assert "<pre><code>" in text and "<h3>The little language</h3>" in text
        assert "Raspberry Pi · 4 September 2026 · ~1 min" in text
        title_page = ET.fromstring(archive.read("EPUB/title.xhtml"))
        assert title_page.find(".//h:h1", ns).text == "agu"
        assert "white-space: pre-wrap" in archive.read("EPUB/style.css").decode()
        assert not any(n.endswith((".jpg", ".png", ".jpeg")) for n in archive.namelist())


def test_canonical_edition_presentation_contract(tmp_path: Path) -> None:
    item = replace(sample_item(), section="Science", estimated_reading_minutes=3)
    edition = replace(sample_edition(), items=(item,))
    issue = build_epub(edition, _publication(tmp_path), tmp_path / "contract.epub")
    ns = {"h": "http://www.w3.org/1999/xhtml"}

    with ZipFile(issue) as archive:
        title = ET.fromstring(archive.read("EPUB/title.xhtml"))
        assert title.find(".//h:h1", ns).text == "agu"
        title_meta = " ".join(title.find(".//h:p[@class='meta']", ns).itertext())
        assert "4 September 2026" in title_meta
        assert "~3 min" in title_meta
        assert "Issue date:" not in title_meta
        assert "Estimated reading time:" not in title_meta

        nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
        assert nav.find(".//h:p[@class='issue-date']", ns).text == "4 September 2026"
        assert nav.find(".//h:nav/h:h1", ns).text == "Contents"
        section_link = nav.find(".//h:nav/h:ol/h:li/h:a", ns)
        assert section_link.text == "Science" and section_link.get("class") == "section-label"

        page = ET.fromstring(archive.read("EPUB/section-001-science.xhtml"))
        heading = page.find(".//h:main/h:h1", ns)
        assert heading.text == "Science" and heading.get("class") == "section-label"
        article = page.find(".//h:article", ns)
        assert article.find("h:h2", ns).text == "A <safe> title"
        metadata = " ".join(article.find("h:p[@class='meta']", ns).itertext())
        assert metadata == "Example Source · 4 September 2026 · ~3 min"
        assert article.findall("h:p", ns)[1].text == "Readable & safe."
        assert article.find("h:p[@class='source-link']/h:a", ns).text == "Read original"
        assert article.find("h:figure", ns) is None
        assert [node.tag.rsplit("}", 1)[-1] for node in article] == ["h2", "p", "p", "p"]
        assert "font-weight: 700" in archive.read("EPUB/style.css").decode()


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
        assert "Example Source · 4 September 2026 · ~1 min" in section
        assert "Read original" in section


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


def test_contents_page_renders_text_index_with_full_titles_and_metadata(tmp_path: Path) -> None:
    items = (
        replace(
            sample_item(),
            key="1" * 64,
            source_name="Radio Evropa e Lirë",
            section="Local",
            title="Prishtina mes borës dhe akullit me titull të plotë pa shkurtime në indeks",
            language="sq",
            estimated_reading_minutes=2,
        ),
        replace(
            sample_item(),
            key="2" * 64,
            source_name="Sixth Tone",
            section="China",
            title="New Chinese Genetics Study",
            language="en",
            estimated_reading_minutes=3,
        ),
    )
    edition = replace(sample_edition(), items=items)
    issue = build_epub(edition, _publication(tmp_path), tmp_path / "contents.epub")
    ns = {"h": "http://www.w3.org/1999/xhtml", "opf": "http://www.idpf.org/2007/opf"}

    with ZipFile(issue) as archive:
        opf = ET.fromstring(archive.read("EPUB/package.opf"))
        spine_ids = [ref.get("idref") for ref in opf.findall(".//opf:spine/opf:itemref", ns)]
        assert spine_ids[:2] == ["title-page", "contents-page"]
        assert "nav" not in spine_ids

        title = ET.fromstring(archive.read("EPUB/title.xhtml"))
        assert title.find(".//h:main[@class='title-page']/h:div[@class='title-box']", ns) is not None

        contents = ET.fromstring(archive.read("EPUB/contents.xhtml"))
        front = contents.find(".//h:main[@class='contents']/h:div[@class='contents-page']", ns)
        assert front is not None
        assert [child.tag.rsplit("}", 1)[-1] for child in front] == ["p", "h1", "ol"]
        assert front.find("h:p[@class='issue-date']", ns).text == "4 September 2026"
        assert front.find("h:h1", ns).text == "Contents"
        assert contents.find(".//h:table", ns) is None
        section_labels = [
            n.text
            for n in contents.findall(".//h:ol[@class='contents-sections']/h:li/h:span[@class='section-label']", ns)
        ]
        assert section_labels == ["Local", "China"]
        titles = [n.text for n in contents.findall(".//h:a[@class='toc-link']/h:span[@class='toc-title']", ns)]
        assert titles == [
            "Prishtina mes borës dhe akullit me titull të plotë pa shkurtime në indeks",
            "New Chinese Genetics Study",
        ]
        metas = [n.text for n in contents.findall(".//h:span[@class='toc-meta']", ns)]
        assert metas == ["Radio Evropa e Lirë · Shqip · ~2 min", "Sixth Tone · ~3 min"]
        css = archive.read("EPUB/style.css").decode()
        assert ".title-box { margin: 5.2% 9.5% 0 9.5%; }" in css
        assert ".contents-page { margin: 3% 2% 0 2%; }" in css
        assert "a span, .toc-title { color: #000000 !important; }" in css
        assert "#555" not in css and "#666" not in css
        for link in contents.findall(".//h:a", ns):
            path, _, anchor = link.get("href").partition("#")
            page = ET.fromstring(archive.read("EPUB/" + path))
            if anchor:
                assert page.find(f".//*[@id='{anchor}']") is not None


def test_embedded_cover_places_cover_at_spine_zero_and_matches_front_margins(tmp_path: Path) -> None:
    pub = replace(_publication(tmp_path), cover_style="aperture", font_scale=1.9)
    edition = sample_edition()
    first = build_epub(edition, pub, tmp_path / "cover-1.epub")
    second = build_epub(edition, pub, tmp_path / "cover-2.epub")
    assert first.read_bytes() == second.read_bytes()

    ns = {"opf": "http://www.idpf.org/2007/opf"}
    with ZipFile(first) as archive:
        names = set(archive.namelist())
        assert {"EPUB/cover.xhtml", "EPUB/images/cover.png"}.issubset(names)
        with Image.open(BytesIO(archive.read("EPUB/images/cover.png"))) as img:
            assert img.format == "PNG"
            assert img.size == (1072, 1448)

        opf = ET.fromstring(archive.read("EPUB/package.opf"))
        spine_ids = [ref.get("idref") for ref in opf.findall(".//opf:spine/opf:itemref", ns)]
        assert spine_ids[:3] == ["cover-page", "title-page", "contents-page"]
        items = {el.get("id"): el for el in opf.findall(".//opf:manifest/opf:item", ns)}
        assert items["cover-page"].get("properties") == "svg"
        assert items["cover-image"].get("properties") == "cover-image"

        css = archive.read("EPUB/style.css").decode()
        assert ".title-box { margin: 3% 2% 0 2%; }" in css
        assert ".contents-page { margin: 3% 2% 0 2%; }" in css


def test_kepub_conversion_and_grayscale_eink_compression(tmp_path: Path) -> None:
    from ereader_digest.kepub import epub_to_kepub_bytes

    photo_buf = BytesIO()
    with Image.new("RGB", (1600, 1000), (40, 120, 180)) as im:
        im.save(photo_buf, format="JPEG", quality=92)
    img_asset = prepare_image(
        ArticleImage("https://example.test/p.jpg", "Test photo", "Test caption"),
        photo_buf.getvalue(),
        "image/jpeg",
    )
    edition = sample_edition()
    edition = replace(edition, items=(replace(edition.items[0], image=img_asset), *edition.items[1:]))

    pub_color = replace(_publication(tmp_path), cover_style="aperture", grayscale_images=False)
    pub_gray = replace(_publication(tmp_path), cover_style="aperture", grayscale_images=True)
    color_path = build_epub(edition, pub_color, tmp_path / "color.epub")
    gray_path = build_epub(edition, pub_gray, tmp_path / "gray.epub")

    with ZipFile(gray_path) as archive:
        cov = archive.read("EPUB/images/cover.png")
        assert len(cov) < 220_000
        with Image.open(BytesIO(cov)) as im:
            assert im.format == "PNG" and im.mode == "L" and im.size == (1072, 1448)
        art_imgs = [n for n in archive.namelist() if n.startswith("EPUB/images/") and n != "EPUB/images/cover.png"]
        assert len(art_imgs) == 1
        with Image.open(BytesIO(archive.read(art_imgs[0]))) as im:
            assert im.mode == "L" and max(im.size) <= 900

    assert gray_path.stat().st_size <= color_path.stat().st_size

    kepub_bytes = epub_to_kepub_bytes(gray_path.read_bytes())
    with ZipFile(BytesIO(kepub_bytes)) as kz, ZipFile(gray_path) as ez:
        assert kz.testzip() is None
        assert "book-columns" not in kz.read("EPUB/cover.xhtml").decode("utf-8")
        story_name = next(n for n in kz.namelist() if n.startswith("EPUB/section-"))
        k_root = ET.fromstring(kz.read(story_name))
        e_root = ET.fromstring(ez.read(story_name))
        assert "".join(k_root.itertext()) == "".join(e_root.itertext())
        story_xml = kz.read(story_name).decode("utf-8")
        assert 'id="book-columns"' in story_xml
        assert 'id="book-inner"' in story_xml
        assert 'class="koboSpan"' in story_xml
        assert '<div id="story-top"/>' in story_xml or '<div id="story-top"></div>' in story_xml
