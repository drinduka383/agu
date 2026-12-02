"""Regression tests for baseline hardening, cross-platform fixes, and critical bug fixes."""
from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pytest

from ereader_digest.discovery import Signal, _publisher_domain_consistent
from ereader_digest.epub import article_id, build_epub
from ereader_digest.kaagu import adapter, autonomous, composition, publication_history, supplemental
from ereader_digest.models import ArticleImage, Edition, Item, PublicationConfig, ReaderProfile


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
        section = ET.fromstring(archive.read("EPUB/section-001-curiosities.xhtml"))
        ids = [node.get("id") for node in section.findall(".//h:article", ns)]
        assert len(ids) == 4
        assert len(set(ids)) == 4
        assert all(re.fullmatch(r"article-[0-9a-f]{16}", value or "") for value in ids)
        assert ids == [article_id(key) for key in keys]

        nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
        hrefs = [a.get("href") for a in nav.findall(".//h:nav/h:ol/h:li/h:ol/h:li/h:a", ns)]
        assert [href.split("#", 1)[1] for href in hrefs] == ids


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


def test_publication_history_cross_platform_lock_and_roundtrip(tmp_path: Path) -> None:
    history_path = tmp_path / "history.json"
    initial = publication_history.read_history(history_path)
    assert initial == {"schema": 1, "stories": {}}
    updated = {
        "schema": 1,
        "stories": {
            "story-1": {
                "title": "Test story",
                "source_urls": ["https://example.org/1"],
                "block_signatures": ["sig-1"],
                "update_claims": [],
                "update_fingerprint": "fp-1",
                "published_in": NOW.isoformat(),
            }
        },
    }
    backup = publication_history.save_history(history_path, updated, expected=initial)
    assert backup is None
    assert publication_history.read_history(history_path) == updated
    with pytest.raises(ValueError, match="history changed"):
        publication_history.save_history(history_path, initial, expected=initial)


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
        "history_input_sha256": adapter._sha256(history_raw),
        "responses": [
            {"kind": "batch_categories", "path": "raw/000-batch_categories.json", "sha256": adapter._sha256(raw_categories)},
            {"kind": "stories", "category_id": "tech", "offset": 0, "path": "raw/001-stories.json", "sha256": adapter._sha256(raw_stories)},
        ],
    }
    (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    story = autonomous.story_from_signal(
        Signal("s1", "Robotics update", "https://example.org/s1", "arXiv", NOW.isoformat(),
               "Abstract text.", "research", "robotics", "en"),
        NOW,
    )
    story = replace(story, image_candidates=(ArticleImage("https://untrusted.example/img.jpg", "alt", "cap"),))
    assert adapter.stories_needing_images(snapshot, (story,)) == (story,)
    adapter.capture_selected_images(snapshot, (story,))
    # Rejected URL must be recorded as failed so stories_needing_images terminates cleanly.
    assert adapter.stories_needing_images(snapshot, (story,)) == ()


def test_autonomous_atomic_json_cleans_up_temp_file_on_failure(tmp_path: Path) -> None:
    target = tmp_path / "report.json"
    with pytest.raises(TypeError):
        autonomous._atomic_json(target, {"bad": object()})
    assert not list(tmp_path.glob("*.tmp"))
    autonomous._atomic_json(target, {"ok": True})
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}


def test_autonomous_uses_valid_iana_timezone() -> None:
    source = Path(autonomous.__file__).read_text(encoding="utf-8")
    assert "Europe/Pristina" not in source
    assert ZoneInfo("Europe/Belgrade") is not None


def test_exclusion_matches_word_boundaries_and_plural_without_substring_false_positives() -> None:
    profile = ReaderProfile(
        10, "Kosovo", {"robotics": 3}, specific_interests={"robotics": 3},
        exclusions=("crime",), maximum_reading_minutes=12,
    )
    benign = autonomous.story_from_signal(
        Signal("benign", "Algorithm learns to discriminate tactile signals", "https://example.org/b",
               "arXiv", NOW.isoformat(), "The prosthetic controller can discriminate and not incriminate noise.",
               "research", "robotics", "en"),
        NOW,
    )
    plural = autonomous.story_from_signal(
        Signal("plural", "Report on cyber crimes", "https://example.org/p",
               "arXiv", NOW.isoformat(), "New analysis of online crimes.",
               "research", "robotics", "en"),
        NOW,
    )
    assert composition._excluded(benign, profile) is None
    assert composition._excluded(plural, profile) == "crime"


def test_assessment_only_evidence_terms_are_redacted_in_decisions() -> None:
    raw = autonomous.story_from_signal(
        Signal("priv", "Tendon actuator robotics study", "https://example.org/priv", "arXiv", NOW.isoformat(),
               "We tested a tendon actuator robotics robot prototype with 12 participants and reduced error by 20 percent.",
               "research", "robotics", "en"),
        NOW,
    )
    visible = replace(raw, content_blocks=())
    corpus = autonomous.SourceCorpus("fixture", NOW, (), (visible,), Path("."), assessment_stories=(raw,))
    profile = ReaderProfile(
        10, "Kosovo", {"robotics": 3}, specific_interests={"robotics": 3}, maximum_reading_minutes=12,
    )
    decision = composition.compose_corpus(corpus, profile, "reader", now=NOW).decisions[0]
    assert decision["assessment_only_evidence"] is True
    assert decision["relevant_evidence_terms"]
    assert all(isinstance(term, dict) and "sha256" in term for term in decision["relevant_evidence_terms"])
    assert "robotics" not in json.dumps(decision["relevant_evidence_terms"])


def test_domain_root_respects_multi_label_public_suffixes() -> None:
    assert not _publisher_domain_consistent("https://evil.co.uk/article", "https://www.bbc.co.uk")
    assert _publisher_domain_consistent("https://news.bbc.co.uk/article", "https://www.bbc.co.uk")
    assert not _publisher_domain_consistent("https://evil.rks-gov.net/a", "https://kryeministri.rks-gov.net")


def test_supplemental_packaged_default_config_exists_and_loads() -> None:
    assert supplemental._PACKAGED_CONFIG.is_file()
    loaded = supplemental._load_config(supplemental._PACKAGED_CONFIG)
    assert "arxiv" in loaded and "pubmed" in loaded
