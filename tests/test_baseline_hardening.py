"""Regression tests for baseline hardening, EPUB IDs, exclusions, Kagi image bounds, and packaging."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from ereader_digest import kagi
from ereader_digest.discovery import EricBackend, FeedBackend, PlosBackend, PubMedBackend, Request, Signal
from ereader_digest.epub import article_id, build_epub
from ereader_digest.models import ArticleImage, Edition, Item, PublicationConfig
from ereader_digest.story_render import (
    editorial_information_value,
    matches_exclusion_term,
    render_story_xhtml,
    story_from_signal,
)
from ereader_digest.unified import _atomic_json


NOW = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)


def _pub(tmp_path: Path, title: str = "Morning Agu") -> PublicationConfig:
    return PublicationConfig(
        title=title,
        language="en",
        timezone="UTC",
        hours=24,
        max_items=10,
        output_dir=tmp_path,
        database=tmp_path / "state.sqlite3",
        concurrency=1,
        connect_timeout_seconds=1,
        read_timeout_seconds=1,
        max_response_bytes=100_000,
    )


def _item(key: str, title: str) -> Item:
    return Item(
        key=key,
        source_id="openalex",
        source_name="OpenAlex",
        source_priority=0,
        source_item_id=key,
        canonical_url="https://example.org/paper",
        title=title,
        author=None,
        published_at=NOW,
        first_seen_at=NOW,
        body_xhtml="<p>Concrete experimental findings with measurements.</p>",
        section="Curiosities",
    )


def test_epub_article_ids_are_unique_valid_ncnames_without_prefix_collisions(tmp_path: Path) -> None:
    keys = (
        "kaagu-agu:openalex:" + "1" * 64,
        "kaagu-agu:openalex:" + "2" * 64,
        "kaagu-agu:arxiv:" + "3" * 64,
        "kaagu-agu:arxiv:" + "4" * 64,
    )
    edition = Edition(
        id="urn:sha256:" + "a" * 64,
        profile_name="reader",
        generated_at=NOW,
        publication_date=NOW.date(),
        target_reading_minutes=10,
        items=tuple(_item(key, f"Paper {idx}") for idx, key in enumerate(keys, 1)),
    )
    out = build_epub(edition, _pub(tmp_path), tmp_path / "issue.epub")
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    with ZipFile(out) as archive:
        story_files = [
            "EPUB/section-001-curiosities.xhtml",
            "EPUB/section-001-curiosities-02.xhtml",
            "EPUB/section-001-curiosities-03.xhtml",
            "EPUB/section-001-curiosities-04.xhtml",
        ]
        ids = []
        for path in story_files:
            page = ET.fromstring(archive.read(path))
            article = page.find(".//h:article", ns)
            assert article is not None
            ids.append(article.get("id"))
        assert len(ids) == 4
        assert len(set(ids)) == 4
        assert all(re.fullmatch(r"article-[0-9a-f]{16}", value or "") for value in ids)
        assert ids == [article_id(key) for key in keys]

        # Contents links target the standalone empty <div id="story-top"> directly
        # under <body> (outside <main>/<article>) per kobolabs/epub-spec#32 so Kobo
        # KePub jumps directly instead of opening a footnote popup.
        expected_hrefs = [p.removeprefix("EPUB/") for p in story_files]
        contents = ET.fromstring(archive.read("EPUB/contents.xhtml"))
        contents_hrefs = [a.get("href") for a in contents.findall(".//h:a[@class='toc-link']", ns)]
        assert contents_hrefs == [f"{href}#story-top" for href in expected_hrefs]
        for path in story_files:
            page = ET.fromstring(archive.read(path))
            body_children = list(page.find("h:body", ns))
            assert body_children[0].tag.rsplit("}", 1)[-1] == "div"
            assert body_children[0].get("id") == "story-top"
            assert "".join(body_children[0].itertext()) == ""

        nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
        nav_hrefs = [a.get("href") for a in nav.findall(".//h:nav/h:ol/h:li/h:ol/h:li/h:a", ns)]
        assert nav_hrefs == expected_hrefs

        css = archive.read("EPUB/style.css").decode("utf-8")
        assert "break-inside: avoid" not in css
        assert "page-break-inside: avoid" not in css


def test_epub_package_title_includes_publication_title_and_date(tmp_path: Path) -> None:
    edition = Edition(
        id="urn:agu:issue&1",
        profile_name="reader",
        generated_at=NOW,
        publication_date=NOW.date(),
        target_reading_minutes=10,
        items=(_item("key-1", "First story"),),
    )
    out = build_epub(edition, _pub(tmp_path, title="Agu & Friends"), tmp_path / "dated.epub")
    ns = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
    with ZipFile(out) as archive:
        pkg = ET.fromstring(archive.read("EPUB/package.opf"))
        assert pkg.findtext("opf:metadata/dc:title", namespaces=ns) == "Agu & Friends — 2 December 2026"
        assert pkg.findtext("opf:metadata/dc:identifier", namespaces=ns) == "urn:agu:issue&1"


def test_capture_selected_images_marks_rejected_url_failed_so_loop_terminates(tmp_path: Path) -> None:
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    raw_categories = json.dumps({
        "batchId": "batch-1",
        "createdAt": NOW.isoformat(),
        "categories": [{"categoryId": "tech", "categoryName": "Tech", "id": "cat-1"}],
    }).encode()
    raw_stories = json.dumps({"stories": []}).encode()
    (snapshot / "raw").mkdir()
    (snapshot / "raw" / "000-batch_categories.json").write_bytes(raw_categories)
    (snapshot / "raw" / "001-stories.json").write_bytes(raw_stories)
    history_raw = b'{"schema": 1, "stories": {}}\n'
    (snapshot / "history-input.json").write_bytes(history_raw)
    manifest = {
        "schema": 1,
        "kind": "kaagu-kagi-batch",
        "batch_id": "batch-1",
        "created_at": NOW.isoformat(),
        "captured_at": NOW.isoformat(),
        "language": "en",
        "category_ids": ["tech"],
        "history_input_sha256": kagi._sha256(history_raw),
        "responses": [
            {"kind": "batch_categories", "path": "raw/000-batch_categories.json", "sha256": kagi._sha256(raw_categories)},
            {"kind": "stories", "category_id": "tech", "offset": 0, "path": "raw/001-stories.json", "sha256": kagi._sha256(raw_stories)},
        ],
    }
    (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    story = story_from_signal(
        Signal("s1", "Robotics update", "https://example.org/s1", "arXiv", NOW.isoformat(),
               "Abstract text.", "research", "robotics", "en"),
        NOW,
    )
    story = replace(story, image_candidates=(ArticleImage("https://untrusted.example/img.jpg", "alt", "cap"),))
    assert kagi.stories_needing_images(snapshot, (story,)) == (story,)
    kagi.capture_selected_images(snapshot, (story,))
    assert kagi.stories_needing_images(snapshot, (story,)) == ()


def test_atomic_json_cleans_up_temp_file_on_failure(tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    with pytest.raises(TypeError):
        _atomic_json(target, {"bad": object()})
    assert not list(tmp_path.glob("*.tmp"))
    _atomic_json(target, {"ok": True})
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}


def test_exclusion_matches_word_boundaries_plural_and_cjk() -> None:
    assert not matches_exclusion_term("crime", "algorithm learns to discriminate tactile signals and incriminate noise")
    assert matches_exclusion_term("crime", "report on cyber crimes in 2026")
    assert matches_exclusion_term("八卦", "娱乐八卦新闻汇总")
    assert not matches_exclusion_term("八卦", "开源假肢机器人控制框架")


def test_unified_research_backends_normalize_arxiv_pubmed_eric_and_plos() -> None:
    arxiv_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2601.12345v1</id>
    <updated>2026-12-01T10:00:00Z</updated>
    <published>2026-12-01T10:00:00Z</published>
    <title>Compliant Tendon Prosthetic Hand</title>
    <summary>We present a compliant tendon-driven prosthetic hand tested across 18 grasping tasks with 92% success.</summary>
    <author><name>Ada Researcher</name></author>
    <link rel="alternate" href="https://arxiv.org/abs/2601.12345v1"/>
  </entry>
</feed>"""
    signals = FeedBackend().normalize(arxiv_xml, Request("arxiv", "arXiv", "https://export.arxiv.org/api/query", "robotics", "research preprint"), 5)
    assert len(signals) == 1
    story = story_from_signal(signals[0], NOW)
    assert story.title == "Compliant Tendon Prosthetic Hand"
    assert editorial_information_value(story)["level"] in {"supported", "substantial"}
    assert "Compliant Tendon" not in render_story_xhtml(story)
    assert "92% success" in render_story_xhtml(story)

    pubmed_xml = b"""<?xml version="1.0"?>
<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345678</PMID><Article>
  <Journal><Title>Biomedical Journal</Title><JournalIssue><PubDate><Year>2026</Year></PubDate></JournalIssue></Journal>
  <ArticleTitle>Myoelectric hand feedback study</ArticleTitle>
  <Abstract><AbstractText>Tactile feedback improved grip accuracy by 30%.</AbstractText></Abstract>
  <AuthorList><Author><ForeName>Ada</ForeName><LastName>Lovelace</LastName></Author></AuthorList>
</Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""
    pm_sigs = PubMedBackend().normalize(pubmed_xml, Request("pubmed", "PubMed", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi", "prosthetics", "research result"), 5)
    assert len(pm_sigs) == 1 and story_from_signal(pm_sigs[0], NOW).provenance[0].source_system == "pubmed"

    eric_json = json.dumps({"response": {"docs": [{"id": "ED123456", "title": "Project-Based Engineering Pedagogy", "description": "Hands-on studio classes improved retention.", "publicationdateyear": 2026, "author": ["J. Dewey"]}]}}).encode()
    er_sigs = EricBackend().normalize(eric_json, Request("eric", "ERIC", "https://api.ies.ed.gov/eric/", "education", "research result"), 5)
    assert len(er_sigs) == 1 and story_from_signal(er_sigs[0], NOW).provenance[0].source_system == "eric"

    plos_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>https://doi.org/10.1371/journal.pone.0000001</id>
    <title>Open Ecology Field Study</title>
    <summary>by Ada Researcher. Field sensors tracked river biodiversity across 12 basins.</summary>
    <author><name>Ada Researcher</name></author>
    <link rel="alternate" href="https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0000001"/>
    <published>2026-12-01T00:00:00Z</published>
  </entry>
</feed>"""
    pl_sigs = PlosBackend().normalize(plos_xml, Request("plos", "PLOS ONE", "https://journals.plos.org/plosone/feed/atom", "science", "research result"), 5)
    assert len(pl_sigs) == 1 and not pl_sigs[0].text.startswith("by Ada")
    assert story_from_signal(pl_sigs[0], NOW).provenance[0].source_system == "plos"


def test_structured_story_renders_scannable_points_deduped_against_summary() -> None:
    from ereader_digest.models import PresentationOption, Story, StoryContentBlock

    story = Story(
        id="story:structured",
        title="RISC-V verification reaches 2.0",
        source_items=(_item("s1", "RISC-V 2.0"),),
        topics=("risc_v",),
        locations=(),
        scope="global",
        public_importance=2,
        confidence=3,
        options=(PresentationOption("standard", 60),),
        content_blocks=(
            StoryContentBlock("summary", "The open-source verification suite reached version 2.0."),
            StoryContentBlock("talking_point", "The open-source verification suite reached version 2.0."),
            StoryContentBlock("technical_detail", "Pipeline checks: Automated equivalence checks cover RV64GC stages."),
            StoryContentBlock("talking_point", "Adoption: Nineteen universities adopted the open toolchain."),
            StoryContentBlock("timeline", "Initial specification published.", display_date="March 2024", iso_date="2024-03"),
            StoryContentBlock("background", "The effort began as an academic verification kit."),
        ),
    )
    xhtml = render_story_xhtml(story)
    assert '<h3 class="editorial-label">Technical details</h3>' in xhtml
    assert "<li><strong>Pipeline checks:</strong> Automated equivalence checks cover RV64GC stages.</li>" in xhtml
    assert '<ul class="key-facts"><li><strong>Adoption:</strong> Nineteen universities adopted the open toolchain.</li></ul>' in xhtml
    # Exact duplicate of summary must not be repeated in key-facts
    assert xhtml.count("reached version 2.0") == 1
    assert '<section class="timeline"><h3 class="editorial-label">Timeline</h3><ol><li><time datetime="2024-03">March 2024</time> — Initial specification published.</li></ol></section>' in xhtml
    assert '<h3 class="editorial-label">Background</h3>' in xhtml
    assert '<p class="sources">Sources: <a href="https://example.org/paper">OpenAlex</a></p>' in xhtml


def test_epub_font_scale_emits_relative_main_em_rule(tmp_path: Path) -> None:
    edition = Edition(
        id="urn:agu:font-scale",
        profile_name="reader",
        generated_at=NOW,
        publication_date=NOW.date(),
        target_reading_minutes=10,
        items=(_item("s1", "Scaled story"),),
    )
    default_epub = build_epub(edition, _pub(tmp_path), tmp_path / "default.epub")
    with ZipFile(default_epub) as zf:
        default_css = zf.read("EPUB/style.css").decode("utf-8")
    assert "main { font-size:" not in default_css

    scaled_pub = PublicationConfig(
        title="agu",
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
        font_scale=1.5,
    )
    scaled_epub = build_epub(edition, scaled_pub, tmp_path / "scaled.epub")
    with ZipFile(scaled_epub) as zf:
        scaled_css = zf.read("EPUB/style.css").decode("utf-8")
    assert "main { font-size: 1.5em; }" in scaled_css
    assert "main p, main li, main td, main blockquote, main table { font-size: inherit; }" in scaled_css
