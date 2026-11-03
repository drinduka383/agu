from dataclasses import replace
from datetime import UTC, datetime
import json
from pathlib import Path

import pytest

from ereader_digest.discovery import Signal
from ereader_digest.kaagu import composition as c
from ereader_digest.kaagu.autonomous import SourceCorpus, story_from_signal
from ereader_digest.models import ReaderProfile, StoryContentBlock

AT = datetime(2026, 10, 12, 8, tzinfo=UTC)
TEXT = "We tested a tendon actuator with twelve participants. Results reduced metabolic cost by 18 percent compared with the baseline controller."


def story(identity, text=TEXT):
    return story_from_signal(Signal(identity, "Tendon actuator robotics experiment", "https://example.org/" + identity,
                                    "arXiv", AT.isoformat(), text, "research", "robotics", "en"), AT)


def profile():
    return ReaderProfile(11, "Kosovo", {"robotics": 3}, specific_interests={"robotics": 3}, maximum_reading_minutes=12)


def compose(stories, *, evidence=(), costs=None, history=None):
    corpus = SourceCorpus("fixture", AT, (), tuple(stories), Path("."), assessment_stories=tuple(evidence))
    return c.compose_corpus(corpus, profile(), "reader", history, now=AT)


def test_private_evidence_is_assessed_but_never_published_or_reported_as_prose():
    raw = story("private")
    visible = replace(raw, content_blocks=())
    result = compose([visible], evidence=[raw])
    decision = result.decisions[0]
    assert decision["editorial_information_value"]["level"] == "substantial"
    assert decision["renderable_information_value"]["level"] == "limited"
    assert decision["profile_relevance"]["passed"]
    assert not decision["publication_eligible"]
    assert decision["status"] == "below_information_value_floor"
    assert not result.plan
    assert "18 percent" not in json.dumps(result.decisions)
    assert TEXT not in c.render_story_xhtml(visible)
    assert visible.content_blocks == ()


def test_profile_evidence_and_information_value_are_independent():
    raw = story("unmatched")
    visible = replace(raw, content_blocks=())
    corpus = SourceCorpus("fixture", AT, (), (visible,), Path("."), assessment_stories=(raw,))
    other = replace(profile(), interests={"coffee": 3}, specific_interests={"coffee": 3})
    decision = c.compose_corpus(corpus, other, "other").decisions[0]
    assert decision["editorial_information_value"]["level"] == "substantial"
    assert not decision["profile_gate_passed"]
    assert decision["status"] == "filtered"


def test_information_floor_precedes_exhausted_budget(monkeypatch):
    strong, thin = story("strong"), story("thin", "This topic concerns tendon actuator robotics.")
    monkeypatch.setattr(c, "rendered_story_cost", lambda s: (720 if s.id == strong.id else 70, ""))
    result = compose([strong, thin])
    decisions = {d["story_id"]: d for d in result.decisions}
    assert decisions[thin.id]["status"] == "below_information_value_floor"
    assert result.used_seconds == 720


def test_eligible_story_still_reports_hard_budget_exclusion(monkeypatch):
    first, second = story("first"), story("second")
    monkeypatch.setattr(c, "rendered_story_cost", lambda s: (710, ""))
    result = compose([first, second])
    assert result.used_seconds == 710
    assert sorted(d["status"] for d in result.decisions) == ["over_maximum", "selected"]


@pytest.mark.parametrize("level,expected", [("supported", 650), ("substantial", 710)])
def test_soft_target_crossing_requires_substantial_visible_evidence(monkeypatch, level, expected):
    first, second = story("first"), story("second")
    original = c.editorial_information_value
    def assess(s, local=None):
        value = original(s, local)
        return {**value, "level": "substantial" if s.id == first.id else level}
    monkeypatch.setattr(c, "editorial_information_value", assess)
    monkeypatch.setattr(c, "_editorial_order", lambda d, s: (s.id != first.id,))
    monkeypatch.setattr(c, "rendered_story_cost", lambda s: (650 if s.id == first.id else 60, ""))
    result = compose([first, second])
    assert result.used_seconds == expected
    if level == "supported":
        assert result.decisions[1]["status"] == "after_target"
        assert "substantial" in result.decisions[1]["selection_reason"]


def test_soft_target_uses_reader_configuration(monkeypatch):
    first, second = story("first"), story("second")
    monkeypatch.setattr(c, "_editorial_order", lambda d, s: (s.id != first.id,))
    monkeypatch.setattr(c, "rendered_story_cost", lambda s: (650 if s.id == first.id else 60, ""))
    corpus = SourceCorpus("fixture", AT, (), (first, second), Path("."))
    result = c.compose_corpus(corpus, replace(profile(), target_reading_minutes=12), "longer")
    assert result.used_seconds == 710


def test_private_evidence_does_not_change_published_continuity():
    published = story("published")
    initial = compose([published])
    repeat = compose([published], history=initial.history)
    assert not repeat.plan
    assert repeat.decisions[0]["continuity"] == "unchanged"


def test_private_evidence_does_not_enter_story_repr_or_edition_items():
    raw = story("private-repr")
    visible = replace(raw, content_blocks=())
    corpus = SourceCorpus("fixture", AT, (), (visible,), Path("."), assessment_stories=(raw,))
    assert TEXT not in repr(corpus)
    assert TEXT not in repr(visible)


def test_public_interface_assessment_permission_is_separate_from_reuse():
    from ereader_digest.kaagu.autonomous import _assessment_permitted, source_text_is_reusable
    assert _assessment_permitted("pubmed", {})
    assert not source_text_is_reusable("pubmed", {})
    assert not _assessment_permitted("pubmed", {"assessment_permission": "denied"})
    assert not _assessment_permitted("unknown", {})
    assert not _assessment_permitted("rss", {"assessment_permission": "no_automated_analysis"})


def test_snapshot_assessment_evidence_cannot_leak_to_epub_or_reports(tmp_path, monkeypatch):
    import hashlib
    import socket
    import zipfile
    from ereader_digest.kaagu import autonomous as a
    private = Signal("private-feed", "Tendon actuator robotics experiment", "https://example.org/private-feed",
                     "Example RSS", AT.isoformat(), TEXT + " Private sentinel qwertyasdf.",
                     "research", "robotics", "en")
    public = replace(private, identity="public-api", url="https://arxiv.org/abs/2610.00001",
                     source="arXiv", text=TEXT)
    enriched = replace(private, identity="linked-page", url="https://example.org/linked-page", enriched=True)
    monkeypatch.setattr(a, "normalize_snapshot", lambda snapshot: (private, public, enriched))
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    data = a._json_bytes({"captured_at": AT.isoformat(), "observations": []})
    (snapshot / "discovery.json").write_bytes(data)
    (snapshot / "manifest.json").write_bytes(a._json_bytes({
        "schema": 1, "kind": "agu-autonomous-corpus", "created_at": AT.isoformat(), "end": AT.isoformat(),
        "discovery_file": "discovery.json", "discovery_sha256": hashlib.sha256(data).hexdigest(),
    }))
    corpus, _ = a.load_autonomous_snapshot(snapshot)
    assert len(corpus.assessment_stories) == 1
    assert corpus.assessment_stories[0].content_blocks[0].text == private.text
    assert all(not story.content_blocks for story in corpus.stories if story.source_items[0].source_id == "rss")
    assert "qwertyasdf" not in repr(corpus)
    reader = tmp_path / "reader.toml"
    reader.write_text('city = "Prishtina"\ncountry_region = "Kosovo"\nlanguages = ["en"]\n[reading_time]\nminimum_minutes = 1\ntarget_minutes = 3\nmaximum_minutes = 12\n[specific_interests]\nrobotics = 3\n')
    def no_network(*args, **kwargs):
        raise AssertionError("network forbidden")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(a, "capture_autonomous_snapshot", no_network)
    report = a.run_morning(reader, tmp_path / "review" / "agu.epub", tmp_path / "missing-history.json",
                           snapshot, replay=True, review=True)
    assert report["history_written"] is False
    assert len(report["selected_stories"]) == 1
    assert "qwertyasdf" not in json.dumps(report)
    for path in (tmp_path / "review").glob("*.json"):
        assert "qwertyasdf" not in path.read_text()
    with zipfile.ZipFile(tmp_path / "review" / "agu.epub") as archive:
        assert archive.testzip() is None
        assert all(b"qwertyasdf" not in archive.read(name) for name in archive.namelist())
    assert not (tmp_path / "missing-history.json").exists()


def test_october_nine_selected_sequence_boundary_control():
    # Synthetic costs preserve the validated 8-item boundary, without publisher text or IDs.
    costs = (100, 90, 85, 80, 100, 96, 64, 72)
    used = 0
    selected = []
    for index, cost in enumerate(costs):
        if used < 660 and used + cost <= 720 and c._soft_extension_allowed(used, cost, 660, {"level": "substantial"}):
            selected.append(index)
            used += cost
    assert selected == list(range(8))
    assert used == 687


def test_text_padding_receives_no_new_information_advantage():
    # This does not assert that the existing 70-word profile weakness is repaired.
    short = story("short", "A tendon actuator was tested. Results improved control by 18 percent.")
    padded = replace(short, content_blocks=(StoryContentBlock("summary", short.content_blocks[0].text +
                      " Background context remains background context." * 30),))
    assert c.editorial_information_value(short)["level"] == c.editorial_information_value(padded)["level"]


def test_explicit_analysis_denial_preserves_provenance_and_withholds_even_reusable_text():
    from ereader_digest.kaagu.autonomous import _assessment_provenance, _licensed_direct_story
    raw = story("denied")
    provenance = replace(raw.provenance[0], record_metadata=(*raw.provenance[0].record_metadata,
                         ("assessment_permission", "denied")))
    denied = replace(raw, provenance=(provenance,))
    checked = _assessment_provenance(denied, allowed=False)
    assert dict(checked.provenance[0].record_metadata)["assessment_permission"] == "denied"
    assert not _licensed_direct_story(checked).content_blocks


def test_partial_permitted_treatment_uses_visible_evidence_for_published_diagnostics():
    raw = story("partial", TEXT + " Private sentinel qwertyasdf.")
    visible = replace(raw, content_blocks=(StoryContentBlock("summary",
                      "The tendon actuator uses a controller. The prototype has 12 joints."),))
    result = compose([visible, story("complete")], evidence=[raw])
    decision = next(d for d in result.decisions if d["story_id"] == visible.id)
    assert decision["publication_eligible"]
    assert decision["selected"]
    assert decision["renderable_information_value"]["level"] == "supported"
    assert decision["editorial_information_value"]["level"] == "substantial"
    assert "qwertyasdf" not in json.dumps(result.decisions)
    assert "qwertyasdf" not in result.edition.items[0].body_xhtml
