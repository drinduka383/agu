from __future__ import annotations

import base64
from dataclasses import asdict, replace
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from ereader_digest.discovery import Budgets, OpenAlexBackend, Request, Signal, compile_plan
from ereader_digest.kaagu import autonomous
from ereader_digest.kaagu.autonomous import (
    SourceCorpus,
    capture_autonomous_snapshot,
    run_morning,
    story_from_signal,
    source_text_is_reusable,
)
from ereader_digest.kaagu.composition import compose_corpus, profile_relevance
from ereader_digest.models import LocalInformationPreferences, ReaderProfile


CAPTURED = datetime(2026, 10, 12, 8, tzinfo=UTC)


def _signal(source: str, text: str) -> Signal:
    return Signal(
        identity="https://example.org/record/1",
        title="A measured change in human learning",
        url="https://example.org/record/1",
        source=source,
        published="2026-10-11T10:00:00+00:00",
        text=text,
        kind="research result",
        topic="education",
        language="en",
    )


def test_arxiv_and_openalex_descriptive_abstracts_are_attributed_as_cc0_metadata():
    text = "We tested two learning methods in a preregistered classroom study."

    arxiv = story_from_signal(_signal("arXiv", text), CAPTURED)
    openalex = story_from_signal(_signal("OpenAlex", text), CAPTURED)

    assert arxiv.content_blocks[0].text == text
    assert openalex.content_blocks[0].text == text
    assert dict(arxiv.provenance[0].record_metadata)["license_identity"] == "CC0 1.0"
    assert dict(openalex.provenance[0].record_metadata)["license_identity"] == "CC0 1.0"


def test_unlicensed_rss_description_is_not_published_as_article_text():
    text = "A long publisher-written summary that is useful evidence but not licensed for redistribution."
    story = story_from_signal(_signal("ScienceDaily education", text), CAPTURED)

    assert story.content_blocks == ()
    assert story.title == "A measured change in human learning"
    assert story.source_items[0].canonical_url == "https://example.org/record/1"


def test_cc_by_publisher_record_is_reusable_but_unknown_or_nd_license_is_not():
    assert source_text_is_reusable("plos", {
        "license_status": "record_metadata",
        "license_identity": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
    })
    assert not source_text_is_reusable("plos", {
        "license_status": "publisher_default_record_exception_unchecked",
        "license_identity": "CC BY 4.0",
    })
    assert not source_text_is_reusable("plos", {
        "license_status": "record_metadata",
        "license_identity": "CC BY-NC-ND 4.0",
    })


def test_metadata_only_story_has_no_reusable_editorial_body():
    story = story_from_signal(_signal("GitHub", "Release notes are not repository code."), CAPTURED)

    assert not story.content_blocks
    assert not source_text_is_reusable("github", {})


def test_reader_profiles_keep_provider_and_context_preferences_independent():
    base = ReaderProfile(
        target_reading_minutes=8,
        location="Prishtina, Kosovo",
        interests={"education": 3},
        broad_interests={"education": 3},
        specific_interests={"education": 3},
    )

    philosophy_reader = replace(
        base,
        interests={"philosophy": 3},
        broad_interests={"philosophy": 3},
        specific_interests={"philosophy": 3},
        enabled_providers=("rss", "openalex"),
        contextual_interests={"philosophy": ("human agency",)},
    )

    assert base.specific_interests != philosophy_reader.specific_interests
    assert base.enabled_providers != philosophy_reader.enabled_providers
    assert base.contextual_interests != philosophy_reader.contextual_interests


def test_contextual_interest_requires_its_configured_context():
    story = story_from_signal(_signal("arXiv", "An education study measured project-based learning outcomes."), CAPTURED)
    base = ReaderProfile(
        target_reading_minutes=8, location="Prishtina, Kosovo", interests={"education": 3},
        specific_interests={"education": 3}, contextual_interests={"education": ("learner autonomy",)},
    )

    assert not profile_relevance(story, base)["passed"]
    relevant = story_from_signal(_signal("arXiv", "A learner autonomy study measured project-based learning outcomes."), CAPTURED)
    assert profile_relevance(relevant, base)["passed"]


def test_enabled_provider_profile_limits_the_discovery_plan():
    profile = ReaderProfile(
        target_reading_minutes=8, location="Prishtina, Kosovo", interests={"education": 3},
        specific_interests={"education": 3}, enabled_providers=("rss",),
    )
    plan = compile_plan(profile, CAPTURED, budgets=Budgets(queries=20, per_query=3, candidates=40))

    assert plan.requests
    assert {request.backend for request in plan.requests} == {"rss"}
    with pytest.raises(ValueError, match="unknown enabled provider"):
        compile_plan(replace(profile, enabled_providers=("llm",)), CAPTURED)


def test_three_profiles_select_different_material_without_history_leakage():
    signals = (
        Signal("a", "Soft robotics improves prosthetic walking", "https://example.org/a",
               "arXiv", "2026-10-11T10:00:00+00:00",
               "We tested a tendon actuator in prosthetic walking. Results reduced energy use by 20 percent.",
               "research preprint", "biorobotics", "en"),
        Signal("b", "Philosophical study of human reasoning", "https://example.org/b",
               "OpenAlex", "2026-10-11T10:00:00+00:00",
               "We studied philosophical reasoning. Results show a measurable change in human judgment.",
               "research result", "philosophy", "en"),
        Signal("c", "RISC-V memory design improves throughput", "https://example.org/c",
               "OpenAlex", "2026-10-11T10:00:00+00:00",
               "We measured a RISC-V memory architecture. Results improve throughput by 15 percent.",
               "research result", "risc_v", "en"),
    )
    stories = tuple(story_from_signal(signal, CAPTURED) for signal in signals)
    corpus = SourceCorpus("fixture", CAPTURED, (), stories, Path("."))
    profiles = (
        ReaderProfile(5, "Kosovo", {"biorobotics": 3}, specific_interests={"biorobotics": 3}),
        ReaderProfile(5, "Kosovo", {"philosophy": 3}, specific_interests={"philosophy": 3}),
        ReaderProfile(5, "Kosovo", {"risc_v": 3}, specific_interests={"risc_v": 3}),
    )

    selected = [compose_corpus(corpus, profile, f"reader-{index}").plan
                for index, profile in enumerate(profiles)]

    assert [tuple(item.story.id for item in edition) for edition in selected] == [
        (stories[0].id,), (stories[1].id,), (stories[2].id,),
    ]


def test_autonomous_capture_never_fetches_linked_article_pages(tmp_path, monkeypatch):
    observed = {}

    async def capture_stub(plan, path, *, enrich_pages=True):
        observed["enrich_pages"] = enrich_pages
        path.write_text(json.dumps({
            "schema": 1, "plan": {"budgets": asdict(Budgets()), "requests": [], "profile": {}},
            "captured_at": CAPTURED.isoformat(), "observations": [],
        }), encoding="utf-8")

    from dataclasses import asdict
    monkeypatch.setattr(autonomous, "capture_discovery", capture_stub)
    profile = ReaderProfile(8, "Kosovo", {}, enabled_providers=("rss",))

    capture_autonomous_snapshot(profile, tmp_path / "snapshot", end=CAPTURED, request_delay=0)

    assert observed["enrich_pages"] is False


def test_unlicensed_provider_content_stays_metadata_only():
    assert not source_text_is_reusable("pubmed", {})
    assert not source_text_is_reusable("eric", {"record_license": "CC BY 4.0"})
    assert not source_text_is_reusable("plos", {"license_status": "publisher_default_record_exception_unchecked",
                                                  "license_identity": "CC BY 4.0"})


def test_openalex_abstract_order_and_date_precision_are_preserved():
    backend = OpenAlexBackend()
    request = Request("openalex", "OpenAlex", "https://api.openalex.org/works", "education", "research")
    raw = json.dumps({"results": [{
        "id": "https://openalex.org/W1", "title": "A learning study",
        "publication_date": "2024", "doi": "https://doi.org/10.1234/example",
        "primary_location": {"landing_page_url": "https://journal.example/paper", "source": {"display_name": "Example Journal"}},
        "authorships": [{"author": {"display_name": "A. Researcher"}}],
        "abstract_inverted_index": {"Study": [2], "A": [0], "works.": [3], "carefully": [1]},
    }]}).encode()
    signal = backend.normalize(raw, request, 5)[0]
    story = story_from_signal(signal, CAPTURED)

    assert signal.text == "A carefully Study works."
    assert signal.author == "A. Researcher"
    assert signal.publisher_name == "Example Journal"
    assert story.source_items[0].published_at is None
    assert story.source_items[0].publication_date_display == "2024"
    assert dict(story.provenance[0].record_metadata)["publication_date_raw"] == "2024"
    assert dict(story.provenance[0].record_metadata)["doi"] == "10.1234/example"


def test_reader_visible_cost_uses_actual_source_label():
    from ereader_digest.kaagu.composition import rendered_story_word_count

    story = story_from_signal(_signal("OpenAlex", "A measurable finding."), CAPTURED)
    original = story.source_items[0]
    expanded = replace(original, source_name="OpenAlex Research Index")
    changed = replace(story, source_items=(expanded,))

    # Source name appears in article metadata, CC0 attribution and source line.
    assert rendered_story_word_count(changed) - rendered_story_word_count(story) == 6


def test_openalex_and_year_only_dates_do_not_invent_a_day():
    story = story_from_signal(replace(_signal("OpenAlex", "A measurable finding."),
                                      published="2024", date_precision="year"), CAPTURED)
    assert story.source_items[0].published_at is None
    assert story.source_items[0].publication_date_display == "2024"


def test_exact_doi_deduplication_keeps_all_provenance():
    identity = "https://doi.org/10.1234/shared-paper"
    arxiv = story_from_signal(replace(_signal("arXiv", "A licensed abstract."), identity=identity,
                                     url="https://arxiv.org/abs/1234.00001"), CAPTURED)
    openalex = story_from_signal(replace(_signal("OpenAlex", "The same publication metadata."),
                                         identity=identity, url="https://journal.example/article"), CAPTURED)

    merged = autonomous._merge_exact_publications((arxiv, openalex))

    assert len(merged) == 1
    assert {row.source_system for row in merged[0].provenance} == {"arxiv", "openalex"}
    assert {row.source_id for row in merged[0].source_items} == {"arxiv", "openalex"}


def test_agu_command_preserves_the_existing_config_cli(monkeypatch):
    from ereader_digest import cli

    observed = []
    monkeypatch.setattr(cli, "main", lambda argv=None: observed.extend(argv or ()) or 7)

    assert autonomous.main(["--config", "config/example.toml"]) == 7
    assert observed == ["--config", "config/example.toml"]


def test_date_only_as_of_uses_the_local_issue_date():
    parsed = autonomous._parse_end("2026-10-12")
    assert parsed is not None
    assert parsed.astimezone(autonomous.LOCAL_TIMEZONE).date().isoformat() == "2026-10-12"


def test_offline_review_replay_builds_deterministic_epub_without_history_write(tmp_path, monkeypatch):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    feed = b'''<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>https://arxiv.org/abs/2610.00001</id>
        <title>Soft robotics improves prosthetic walking</title>
        <updated>2026-10-11T10:00:00Z</updated>
        <summary>We tested a tendon-driven soft robot actuator in a controlled walking experiment with twelve participants. The system reduced metabolic cost by 18 percent compared with the baseline controller, but performance dropped at high walking speeds.</summary>
        <author><name>A. Researcher</name></author>
      </entry>
    </feed>'''
    request = Request("arxiv", "arXiv", "https://export.arxiv.org/api/query", "biorobotics", "research")
    discovery = {
        "schema": 1,
        "plan": {"budgets": asdict(Budgets()), "requests": [asdict(request)]},
        "captured_at": CAPTURED.isoformat(),
        "observations": [{
            "request": asdict(request), "status": 200, "normalized_count": 1,
            "body": base64.b64encode(feed).decode(), "sha256": hashlib.sha256(feed).hexdigest(),
        }],
    }
    discovery_bytes = autonomous._json_bytes(discovery)
    (snapshot / "discovery.json").write_bytes(discovery_bytes)
    manifest = {
        "schema": 1, "kind": "agu-autonomous-corpus", "created_at": CAPTURED.isoformat(),
        "end": CAPTURED.isoformat(), "hours": 168, "configured_providers": ["arxiv"],
        "discovery_file": "discovery.json", "discovery_sha256": hashlib.sha256(discovery_bytes).hexdigest(),
        "supplemental_file": None, "supplemental_sha256": None, "supplemental_providers": [],
    }
    (snapshot / "manifest.json").write_bytes(autonomous._json_bytes(manifest))
    profile = tmp_path / "reader.toml"
    profile.write_text('''city = "Prishtina"
country_region = "Kosovo"
languages = ["en"]
[reading_time]
minimum_minutes = 1
target_minutes = 3
maximum_minutes = 5
[specific_interests]
biorobotics = 3
''', encoding="utf-8")
    history = tmp_path / "history.json"
    prior_receipt = {
        "issue_date": "2026-10-11", "edition_id": "prior-reader",
        "edition_timestamp": "2026-10-11T08:00:00+00:00", "story_ids": [],
    }
    history.write_text(json.dumps({"schema": 1, "stories": {},
                                  "publications": {"2026-10-11|prior-reader": prior_receipt}}) + "\n",
                       encoding="utf-8")
    original_history = history.read_bytes()

    first = run_morning(profile, tmp_path / "review-one" / "edition.epub", history, snapshot,
                        replay=True, review=True)
    second = run_morning(profile, tmp_path / "review-two" / "edition.epub", history, snapshot,
                         replay=True, review=True)

    first_epub = Path(first["epub_path"])
    second_epub = Path(second["epub_path"])
    assert first["history_written"] is False
    assert first["response_record_counts"]["arxiv"] == 1
    assert first["selected_stories"][0]["title"] == "Soft robotics improves prosthetic walking"
    assert first_epub.read_bytes() == second_epub.read_bytes()
    assert history.read_bytes() == original_history
    with zipfile.ZipFile(first_epub) as archive:
        assert archive.testzip() is None
        assert "agu — Autonomous Curiosity Review" in archive.read("EPUB/title.xhtml").decode()
        section = next(name for name in archive.namelist() if name.startswith("EPUB/section-"))
        text = archive.read(section).decode()
        assert "Read original" in text
        assert "CC0 1.0" in text

    monkeypatch.setattr(autonomous, "capture_autonomous_snapshot", lambda *args, **kwargs: snapshot)
    published_history = tmp_path / "published-history.json"
    published_history.write_bytes(original_history)
    published = run_morning(profile, tmp_path / "published" / "edition.epub", published_history, snapshot)
    assert published["history_written"] is True
    assert autonomous.read_history(published_history)["stories"]
    assert autonomous.read_history(published_history)["publications"] == {
        "2026-10-11|prior-reader": prior_receipt,
    }

    failed_history = tmp_path / "failed-history.json"
    failed_history.write_bytes(original_history)

    def fail_build(*args, **kwargs):
        raise OSError("fixture build failure")

    monkeypatch.setattr(autonomous, "build_epub", fail_build)
    with pytest.raises(OSError, match="fixture build failure"):
        run_morning(profile, tmp_path / "failed" / "edition.epub", failed_history, snapshot)
    assert failed_history.read_bytes() == original_history
