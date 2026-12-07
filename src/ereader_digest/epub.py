from __future__ import annotations

import hashlib
import html
import re
import tempfile
import textwrap
import zipfile
from collections import OrderedDict
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from .cover import COVER_STYLES, CoverInfo, render_cover_png
from .images import EINK_MAX_DIMENSION, optimize_embedded_image
from .models import Edition, Item, PublicationConfig
from .reading_time import normalize_language_tag

_PUBLICATION_TITLE = "agu"
_COVER_WIDTH = 1072
_COVER_HEIGHT = 1448
_LANGUAGE_LABELS = {
    "sq": "Shqip",
    "en": "English",
    "zh": "中文",
    "ja": "日本語",
    "ko": "한국어",
    "de": "Deutsch",
    "fr": "Français",
    "es": "Español",
    "it": "Italiano",
    "pt": "Português",
    "sr": "Srpski",
    "hr": "Hrvatski",
    "bs": "Bosanski",
    "tr": "Türkçe",
}

_CSS = """
body { font-family: serif; color: #000000; line-height: 1.5; margin: 0; padding: 0; }
main { display: block; margin: 0; padding: 0; }
.title-box { margin: 5.2% 9.5% 0 9.5%; }
.contents-page { margin: 3% 2% 0 2%; }
.story-page { margin: 2% 2% 0 2%; }
body > .issue-date { margin: 3% 2% 0.6em; }
body > nav { margin: 0 2%; }
h1, h2 { font-family: sans-serif; line-height: 1.2; color: #000000; }
h1, h2, h3, h4 { break-after: avoid; page-break-after: avoid; }
h1 { margin-top: 0; }
article { margin: 0 0 1.8em; }
article + article { border-top: 1px solid #000000; padding-top: 1.4em; }
#story-top { height: 0; margin: 0; padding: 0; }
article p { margin: 0 0 0.75em; }
article h3, article h4 { font-family: inherit; font-size: 1em; font-weight: 700; line-height: 1.3; margin: 1.1em 0 0.35em; }
.meta { font-size: 0.85em; font-style: italic; color: #000000; }
.issue-date { font-style: italic; color: #000000; margin: 0 0 0.55em; }
.section-label { font-weight: 700; color: #000000; }
.editorial-label { font-family: inherit; font-size: 1em; font-weight: 700; line-height: 1.25; margin: 0.7em 0 0.2em; }
.editorial-label + ul, .editorial-label + ol { margin-top: 0.15em; }
article ul, article ol { margin: 0.35em 0 0.8em; padding-left: 1.25em; }
article li { margin-bottom: 0.35em; }
.key-facts { margin: 0.35em 0 0.8em; }
.timeline ol { padding-left: 1.35em; }
.source-link, .code-note { font-size: 0.9em; }
.sources { font-size: 0.85em; margin-top: 0.6em; }
figure { margin: 1em 0; }
figure img { display: block; max-width: 100%; height: auto; margin: 0 auto; }
figcaption { font-size: 0.85em; margin-top: 0.4em; }
figcaption small { display: block; font-size: 0.85em; }
pre { font-size: 0.85em; line-height: 1.2; white-space: pre-wrap; overflow-wrap: break-word; margin: 0.6em 0; }
code, kbd, samp { font-family: monospace; }
blockquote { margin: 0.9em 1em; padding-left: 0.85em; border-left: 2px solid #000000; font-style: italic; }
nav ol { padding-left: 1.2em; margin: 0.25em 0; }
nav > ol { list-style: none; padding-left: 0; }
nav > ol > li { margin-bottom: 0.5em; }
a, a:link, a:visited, a:hover, a:active { color: #000000 !important; border-bottom: none !important; text-decoration: none !important; }
a span, .toc-title { color: #000000 !important; }
article a { text-decoration: underline !important; text-underline-offset: 0.14em; }
.contents h1 { margin: 0 0 0.65em; }
.contents-sections { list-style: none; padding-left: 0; margin: 0; }
.contents-sections > li { margin-bottom: 0.75em; }
.contents-items { padding-left: 1.15em; margin: 0.25em 0 0; }
.contents-items > li { margin-bottom: 0.5em; }
.toc-link { font-weight: 400; }
.toc-meta { font-size: 0.85em; font-style: italic; color: #000000; }
""".strip()


def _stylesheet(font_scale: float = 1.0, *, has_cover: bool = False) -> str:
    css = _CSS
    if has_cover:
        # With cover.xhtml at spine[0], title.xhtml moves to spine[1] and receives
        # Kobo's native reading margins identically to contents.xhtml.
        css = css.replace(
            ".title-box { margin: 5.2% 9.5% 0 9.5%; }",
            ".title-box { margin: 3% 2% 0 2%; }",
            1,
        )
    if abs(font_scale - 1.0) < 1e-6:
        return css
    scale = f"{font_scale:.3g}"
    return (
        f"{css}\n"
        f"main {{ font-size: {scale}em; }}\n"
        "main div, main p, main li, main td, main blockquote, main table { font-size: inherit; }\n"
        "main .meta, main .sources, main figcaption, main pre, main .toc-meta { font-size: 0.85em; }\n"
        "main .source-link, main .code-note { font-size: 0.9em; }"
    )


def _story_href(section_index: int, section_name: str, story_index: int) -> str:
    base = f"section-{section_index:03d}-{_slug(section_name)}"
    return f"{base}.xhtml" if story_index == 1 else f"{base}-{story_index:02d}.xhtml"


def build_epub(
    edition: Edition,
    publication: PublicationConfig,
    output_path: Path,
) -> Path:
    generated_at = edition.generated_at.astimezone(UTC)
    if publication.grayscale_images:
        edition = replace(
            edition,
            items=tuple(
                replace(
                    item,
                    image=optimize_embedded_image(
                        item.image, grayscale=True, max_dimension=EINK_MAX_DIMENSION
                    ),
                )
                if item.image and item.image.data
                else item
                for item in edition.items
            ),
        )
    sections = _sections(edition.items)
    extra_languages = tuple(dict.fromkeys(
        lang
        for item in edition.items
        if (lang := normalize_language_tag(item.language))
        and lang.casefold() != (normalize_language_tag(publication.language) or publication.language).casefold()
    ))
    cover_style = (publication.cover_style or "").strip().lower()
    has_cover = cover_style in COVER_STYLES
    files: dict[str, bytes] = {
        "META-INF/container.xml": _container().encode(),
        "EPUB/style.css": _stylesheet(publication.font_scale, has_cover=has_cover).encode(),
        "EPUB/title.xhtml": _title_page(publication, edition).encode(),
        "EPUB/contents.xhtml": _contents_page(publication, edition, sections).encode(),
        "EPUB/nav.xhtml": _navigation(publication, edition, sections).encode(),
    }
    if has_cover:
        cover_info = _edition_cover_info(publication, edition, sections, extra_languages)
        files["EPUB/images/cover.png"] = render_cover_png(
            cover_info, _COVER_WIDTH, _COVER_HEIGHT, style=cover_style
        )
        files["EPUB/cover.xhtml"] = _cover_page(publication.language).encode()
    section_files: list[str] = []
    for index, (source, source_items) in enumerate(sections.items(), start=1):
        for story_idx, item in enumerate(source_items, start=1):
            href = _story_href(index, source, story_idx)
            name = f"EPUB/{href}"
            section_files.append(name)
            files[name] = _section_page(publication.language, source, (item,)).encode()
    images = {item.image.href: item.image for item in edition.items if item.image and item.image.data}
    for href, image in images.items():
        files[f"EPUB/{href}"] = image.data
    files["EPUB/package.opf"] = _package(
        publication, edition.id, generated_at, edition.publication_date, section_files,
        {href: image.media_type for href, image in images.items()},
        extra_languages=extra_languages,
        has_cover=has_cover,
    ).encode()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=output_path.parent, prefix=f".{output_path.name}.", suffix=".tmp", delete=False
    ) as handle:
        temporary = Path(handle.name)
    timestamp = _zip_timestamp(generated_at)
    try:
        with zipfile.ZipFile(temporary, "w") as archive:
            _write(archive, "mimetype", b"application/epub+zip", timestamp, zipfile.ZIP_STORED)
            for name in sorted(files):
                _write(archive, name, files[name], timestamp, zipfile.ZIP_DEFLATED)
        _validate_epub(temporary)
        temporary.replace(output_path)
    finally:
        temporary.unlink(missing_ok=True)
    return output_path


def default_output_path(publication: PublicationConfig, generated_at: datetime) -> Path:
    date = generated_at.astimezone(ZoneInfo(publication.timezone)).date().isoformat()
    return publication.output_dir / f"{_slug(publication.title)}-{date}.epub"


def _sections(items: tuple[Item, ...]) -> OrderedDict[str, tuple[Item, ...]]:
    values: OrderedDict[str, list[Item]] = OrderedDict()
    for item in items:
        label = item.section.strip() if item.section and item.section.strip() else item.source_name
        values.setdefault(label, []).append(item)
    return OrderedDict((key, tuple(value)) for key, value in values.items())


def _container() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def _title_page(publication: PublicationConfig, edition: Edition) -> str:
    title = publication.title_page_title or _PUBLICATION_TITLE
    return _xhtml(
        publication.language,
        title,
        f'<main class="title-page"><div class="title-box"><h1>{html.escape(title)}</h1>'
        f'<p class="meta">{_display_date(edition.publication_date)}<br/>'
        f"~{edition.estimated_reading_minutes} min</p></div></main>",
    )


def _language_label(tag: str | None, primary_language: str) -> str | None:
    normalized = normalize_language_tag(tag)
    primary = normalize_language_tag(primary_language) or primary_language
    if not normalized:
        return None
    base = normalized.split("-", 1)[0].casefold()
    primary_base = primary.split("-", 1)[0].casefold()
    if base == primary_base:
        return None
    return _LANGUAGE_LABELS.get(base, normalized.upper())


def _contents_page(
    publication: PublicationConfig,
    edition: Edition,
    sections: OrderedDict[str, tuple[Item, ...]],
) -> str:
    entries: list[str] = []
    for index, (section_name, items) in enumerate(sections.items(), start=1):
        story_items: list[str] = []
        for story_idx, item in enumerate(items, start=1):
            story_href = _story_href(index, section_name, story_idx)
            lang_label = _language_label(item.language, publication.language)
            minutes = max(1, int(item.estimated_reading_minutes))
            meta_parts = [part for part in (item.source_name, lang_label, f"~{minutes} min") if part]
            meta_html = (
                f'<br/><span class="toc-meta">{html.escape(" · ".join(meta_parts))}</span>'
                if meta_parts
                else ""
            )
            article_lang = normalize_language_tag(item.language)
            lang_attrs = (
                f' lang="{html.escape(article_lang, quote=True)}" xml:lang="{html.escape(article_lang, quote=True)}"'
                if article_lang
                else ""
            )
            # Kobo KePub's footnote-popup heuristic fires on both bare file links and
            # anchors nested inside text blocks (kobolabs/epub-spec#32). Linking to an
            # empty #story-top div directly under <body> (outside <main>/<article>)
            # fails Kobo's >=9-char rule so tapping Contents jumps straight to the story.
            # Wrapping the link text in <span class="toc-title"> also bypasses Kobo
            # libnickel's hardcoded `a:link { color: #696969 !important; }` gray rule.
            story_items.append(
                f'<li><a class="toc-link" href="{story_href}#story-top"{lang_attrs}>'
                f'<span class="toc-title">{html.escape(item.title)}</span></a>{meta_html}</li>'
            )
        entries.append(
            f'<li><span class="section-label">{html.escape(section_name)}</span>'
            f'<ol class="contents-items">{"".join(story_items)}</ol></li>'
        )
    list_html = (
        f'<ol class="contents-sections">{"".join(entries)}</ol>'
        if entries
        else "<p>No articles were published in this issue.</p>"
    )
    body = (
        f'<main class="contents"><div class="contents-page">'
        f'<p class="issue-date">{html.escape(_display_date(edition.publication_date))}</p>'
        f"<h1>Contents</h1>"
        f"{list_html}</div></main>"
    )
    return _xhtml(publication.language, "Contents", body)


def _navigation(
    publication: PublicationConfig,
    edition: Edition,
    sections: OrderedDict[str, tuple[Item, ...]],
) -> str:
    entries: list[str] = []
    for index, (source, items) in enumerate(sections.items(), start=1):
        section_href = _story_href(index, source, 1)
        articles = "".join(
            f'<li><a href="{_story_href(index, source, story_idx)}">'
            f'{html.escape(item.navigation_title or textwrap.shorten(item.title, width=72, placeholder="…"))}</a></li>'
            for story_idx, item in enumerate(items, start=1)
        )
        entries.append(
            f'<li><a class="section-label" href="{section_href}">{html.escape(source)}</a><ol>{articles}</ol></li>'
        )
    if not entries:
        entries.append("<li><span>No articles were published in this issue.</span></li>")
    body = (
        f'<p class="issue-date">{_display_date(edition.publication_date)}</p>'
        f'<nav epub:type="toc" id="toc" role="doc-toc"><h1>Contents</h1>'
        f"<ol>{''.join(entries)}</ol></nav>"
    )
    return _xhtml(publication.language, "Contents", body)


def _section_page(language: str, source: str, items: tuple[Item, ...]) -> str:
    articles: list[str] = []
    for item in items:
        metadata = [
            value
            for value in (
                item.source_name,
                item.publication_date_display or _display_datetime(item.published_at),
                f"~{item.estimated_reading_minutes} min",
            )
            if value
        ]
        meta = f'<p class="meta">{html.escape(" · ".join(metadata))}</p>' if metadata else ""
        has_sources_line = '<p class="sources">' in item.body_xhtml
        source_link = (
            f'<p class="source-link"><a href="{html.escape(item.canonical_url, quote=True)}">'
            "Read original</a></p>"
            if item.canonical_url and not has_sources_line
            else ""
        )
        figure = ""
        if item.image and item.image.data:
            image = item.image
            caption_text = html.escape(image.caption).replace("\n", "<br/>")
            credit = f"<small>Credit: {html.escape(image.credit)}</small>" if image.credit else ""
            caption = f"<figcaption>{caption_text}{credit}</figcaption>" if caption_text or credit else ""
            image_tag = (f'<img src="{image.href}" alt="{html.escape(image.alt, quote=True)}" '
                         f'width="{image.width}" height="{image.height}"/>')
            linked_image = (f'<a href="{html.escape(image.source_page_url, quote=True)}">{image_tag}</a>'
                            if image.source_page_url else image_tag)
            figure = f"<figure>{linked_image}{caption}</figure>"
        article_lang = normalize_language_tag(item.language)
        lang_attrs = (
            f' lang="{html.escape(article_lang, quote=True)}" xml:lang="{html.escape(article_lang, quote=True)}"'
            if article_lang
            else ""
        )
        articles.append(
            f'<article id="{_article_id(item)}"{lang_attrs}>'
            f"<h2>{html.escape(item.title)}</h2>"
            f"{meta}{figure}{item.body_xhtml}{source_link}</article>"
        )
    return _xhtml(
        language,
        source,
        f'<div id="story-top"></div><main class="story-page"><h1 class="section-label">{html.escape(source)}</h1>{"".join(articles)}</main>',
    )


def _edition_cover_info(
    publication: PublicationConfig,
    edition: Edition,
    sections: OrderedDict[str, tuple[Item, ...]],
    extra_languages: tuple[str, ...],
) -> CoverInfo:
    primary = (normalize_language_tag(publication.language) or publication.language).split("-", 1)[0].lower()
    langs: list[str] = [primary]
    for lang in extra_languages:
        base = lang.split("-", 1)[0].lower()
        if base and base not in langs:
            langs.append(base)
    headlines = [item.title.strip() for item in edition.items if item.title and item.title.strip()]
    sec_totals = tuple(
        (name, sum(max(1, int(item.estimated_reading_minutes)) for item in items))
        for name, items in sections.items()
    )
    return CoverInfo(
        issue_date=edition.publication_date.isoformat(),
        title=_display_date(edition.publication_date),
        reading_minutes=max(1, int(edition.estimated_reading_minutes)),
        story_count=len(edition.items),
        languages=tuple(langs),
        lead_headline=headlines[0] if headlines else "",
        secondary_headlines=tuple(headlines[1:]) if len(headlines) > 1 else (),
        sections=sec_totals,
    )


def _cover_page(language: str) -> str:
    language = html.escape(language, quote=True)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="{language}" xml:lang="{language}">
<head><meta charset="UTF-8"/><title>Cover</title><style type="text/css">html, body {{ margin: 0; padding: 0; width: 100%; height: 100%; background: #ffffff; }} svg {{ display: block; width: 100%; height: 100%; }}</style></head>
<body epub:type="cover"><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="100%" height="100%" viewBox="0 0 {_COVER_WIDTH} {_COVER_HEIGHT}" preserveAspectRatio="xMidYMid meet"><image width="{_COVER_WIDTH}" height="{_COVER_HEIGHT}" xlink:href="images/cover.png"/></svg></body>
</html>
"""


def _package(
    publication: PublicationConfig,
    issue_id: str,
    generated_at: datetime,
    issue_date: object,
    section_files: list[str],
    images: dict[str, str],
    *,
    extra_languages: tuple[str, ...] = (),
    has_cover: bool = False,
) -> str:
    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="style" href="style.css" media-type="text/css"/>',
    ]
    spine: list[str] = []
    if has_cover:
        manifest.append('<item id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml" properties="svg"/>')
        manifest.append('<item id="cover-image" href="images/cover.png" media-type="image/png" properties="cover-image"/>')
        spine.append('<itemref idref="cover-page"/>')
    manifest.extend([
        '<item id="title-page" href="title.xhtml" media-type="application/xhtml+xml"/>',
        '<item id="contents-page" href="contents.xhtml" media-type="application/xhtml+xml"/>',
    ])
    spine.extend(['<itemref idref="title-page"/>', '<itemref idref="contents-page"/>'])
    for index, (href, media_type) in enumerate(images.items(), 1):
        manifest.append(f'<item id="image-{index}" href="{href}" media-type="{media_type}"/>')
    for index, filename in enumerate(section_files, start=1):
        item_id = f"section-{index:03d}"
        manifest.append(
            f'<item id="{item_id}" href="{filename.removeprefix("EPUB/")}" '
            'media-type="application/xhtml+xml"/>'
        )
        spine.append(f'<itemref idref="{item_id}"/>')
    modified = generated_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    package_title = (
        f"{publication.title} — {_display_date(issue_date)}"
        if isinstance(issue_date, date)
        else publication.title
    )
    extra_lang_tags = "".join(
        f"\n    <dc:language>{html.escape(lang)}</dc:language>" for lang in extra_languages
    )
    cover_meta = '\n    <meta name="cover" content="cover-image"/>' if has_cover else ""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" xml:lang="{html.escape(publication.language, quote=True)}">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="pub-id">{html.escape(issue_id)}</dc:identifier>
    <dc:title>{html.escape(package_title)}</dc:title>
    <dc:language>{html.escape(publication.language)}</dc:language>{extra_lang_tags}
    <dc:date>{issue_date}</dc:date>
    <meta property="dcterms:modified">{modified}</meta>{cover_meta}
  </metadata>
  <manifest>{''.join(manifest)}</manifest>
  <spine>{''.join(spine)}</spine>
</package>
"""


def _xhtml(language: str, title: str, body: str) -> str:
    language = html.escape(language, quote=True)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="{language}" xml:lang="{language}">
<head><meta charset="UTF-8"/><title>{html.escape(title)}</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>{body}</body>
</html>
"""


def article_id(item_key: str) -> str:
    return f"article-{hashlib.sha256(item_key.encode('utf-8')).hexdigest()[:16]}"


def _article_id(item: Item) -> str:
    return article_id(item.key)


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return slug[:60] or "issue"


def _display_datetime(value: datetime | None) -> str | None:
    return _display_date(value.date()) if value else None


def _display_date(value: date) -> str:
    months = (
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    )
    return f"{value.day} {months[value.month - 1]} {value.year}"


def _zip_timestamp(value: datetime) -> tuple[int, int, int, int, int, int]:
    value = value.astimezone(UTC)
    year = max(1980, value.year)
    return year, value.month, value.day, value.hour, value.minute, value.second // 2 * 2


def _write(
    archive: zipfile.ZipFile,
    name: str,
    value: bytes,
    timestamp: tuple[int, int, int, int, int, int],
    compression: int,
) -> None:
    info = zipfile.ZipInfo(name, timestamp)
    info.compress_type = compression
    info.external_attr = 0o644 << 16
    archive.writestr(info, value)


def _validate_epub(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if not names or names[0] != "mimetype":
                raise ValueError("mimetype must be the first archive entry")
            if archive.getinfo("mimetype").compress_type != zipfile.ZIP_STORED:
                raise ValueError("mimetype must be stored without compression")
            if archive.read("mimetype") != b"application/epub+zip":
                raise ValueError("incorrect EPUB mimetype")
            required = {"META-INF/container.xml", "EPUB/package.opf", "EPUB/nav.xhtml"}
            if not required.issubset(names):
                raise ValueError("required EPUB files are missing")
            if archive.testzip() is not None:
                raise ValueError("EPUB archive contains a corrupt file")
            for name in names:
                if ".." in PurePosixPath(name).parts or name.startswith("/"):
                    raise ValueError("unsafe EPUB archive path")
                if name.endswith((".xml", ".xhtml", ".opf")):
                    ElementTree.fromstring(archive.read(name))
    except (KeyError, ElementTree.ParseError, zipfile.BadZipFile) as error:
        raise ValueError(f"invalid EPUB package: {error}") from error
