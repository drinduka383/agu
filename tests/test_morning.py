from __future__ import annotations

from pathlib import Path

from ereader_digest import morning
from ereader_digest.config import load_reader_profile
from ereader_digest.discovery import Signal
from ereader_digest.treatment import TreatmentResult


ROOT = Path(__file__).parents[1]


def test_luri_treatment_cost_is_a_hard_edition_maximum(monkeypatch) -> None:
    """The Luri 11/12-minute case cannot publish both post-treatment stories."""
    profile = load_reader_profile(ROOT / "config/alpha-prishtina.toml")
    signals = [
        Signal(
            "d-matrix",
            "d-Matrix Adopts NVIDIA NVLink Fusion for Rack-Scale XPU Deployment",
            "https://example.test/d-matrix",
            "NVIDIA Blog",
            "2026-09-10T13:00:21+00:00",
            "nvidia nvlink inference chip " * 120,
            "official statement",
            "nvidia",
            "en",
        ),
        Signal(
            "architect",
            "Inside Architect Labs’ Two-Week Chip Design",
            "https://example.test/architect",
            "EE Times",
            "2026-09-12T02:00:00+00:00",
            "chip design fpga semiconductor " * 420,
            "journalism",
            "fpga",
            "en",
        ),
    ]

    monkeypatch.setattr(morning, "normalize_snapshot", lambda snapshot: signals)

    def treatment(signal, new_facts):
        minutes = 8 if signal.identity == "d-matrix" else 12
        return TreatmentResult(
            body=signal.text,
            minutes=minutes,
            treatment_type="source-text" if minutes == 8 else "extractive-technical",
            source_words=len(signal.text.split()),
            treated_words=len(signal.text.split()),
            selected_sentences=0,
        )

    monkeypatch.setattr(morning, "treat_signal", treatment)
    snapshot = {
        "schema": 1,
        "plan": {
            "start": "2026-09-08T08:00:00+00:00",
            "end": "2026-09-15T08:00:00+00:00",
        },
        "observations": [],
    }

    edition, report, next_history = morning.compose(profile, snapshot, {}, "alpha-prishtina")
    actual_seconds = sum(item.estimated_reading_minutes * 60 for item in edition.items)

    assert report["maximum_seconds"] == 12 * 60
    assert actual_seconds == report["used_seconds"]
    assert actual_seconds <= report["maximum_seconds"]
    assert len(edition.items) == 1
    assert set(report["published_titles"]) != {
        "d-Matrix Adopts NVIDIA NVLink Fusion for Rack-Scale XPU Deployment",
        "Inside Architect Labs’ Two-Week Chip Design",
    }
    assert len(next_history["stories"]) == 1
    selected_story = next(iter(next_history["stories"].values()))
    assert selected_story["update_fingerprint"]
    assert "update_claims" in selected_story


def test_saved_retrieval_variants_do_not_reopen_luri_stories(monkeypatch) -> None:
    profile = load_reader_profile(ROOT / "config/alpha-prishtina.toml")
    dmatrix_base = (
        "AI inference chipmaker d-Matrix announced it will use NVLink Fusion to connect its "
        "next-generation Raptor XPUs to NVIDIA's AI infrastructure platform. "
        "By connecting Raptor to NVIDIA NVLink scale-up networking, NVLink Fusion gives "
        "d-Matrix an accelerated, lower-risk path from custom silicon to large-scale deployment."
    )
    architect_base = (
        "Architect Labs is working with partners to design complex ASICs and chiplets. "
        "The company will announce business engagements soon."
    )
    signals = [
        Signal(
            "https://blogs.nvidia.com/blog/d-matrix-nvlink-fusion",
            "d-Matrix Adopts NVIDIA NVLink Fusion for Rack-Scale XPU Deployment",
            "https://blogs.nvidia.com/blog/d-matrix-nvlink-fusion",
            "NVIDIA Blog", "2026-09-10T13:00:21+00:00",
            dmatrix_base + "\nNVLink Fusion - Quick Answers\nWhat is NVLink Fusion? It connects custom XPUs.",
            "official statement", "nvidia", "en",
        ),
        Signal(
            "https://www.eetimes.com/inside-architect-labs-two-week-chip-design",
            "Inside Architect Labs’ Two-Week Chip Design",
            "https://www.eetimes.com/inside-architect-labs-two-week-chip-design",
            "EE Times", "2026-09-12T02:00:00+00:00",
            "Photo: Ebrahim Hussain (left) and Schuster Tanger (right).\n"
            + architect_base
            + "\nHussain has met companies that know workloads very deeply and are buying chips but are sta",
            "journalism", "fpga", "en",
        ),
    ]
    history = {
        "schema": 1,
        "stories": {
            signal.identity: {
                "facts": morning.facts(base),
                "published_in": "2026-09-14T08:00:00+00:00",
                "title": signal.title,
            }
            for signal, base in ((signals[0], dmatrix_base), (signals[1], architect_base))
        },
    }
    monkeypatch.setattr(morning, "normalize_snapshot", lambda snapshot: signals)
    snapshot = {
        "schema": 1,
        "plan": {"start": "2026-09-08T08:00:00+00:00", "end": "2026-09-15T08:00:00+00:00"},
        "observations": [],
    }

    edition, report, _ = morning.compose(profile, snapshot, history, "alpha-prishtina")

    rows = {row["id"]: row for row in report["decisions"]}
    for identity in (signals[0].identity, signals[1].identity):
        row = rows[identity]
        assert row["history"] == "unchanged"
        assert row["new_update_claims"] == []
        assert row["previous_update_fingerprint"] == row["update_fingerprint"]
        assert row["reasons"] == [
            "continuity: no material update; current claims are covered by prior factual fingerprint"
        ]
    assert not edition.items
    assert report["published_titles"] == []


def test_material_update_detection_accepts_a_new_decision_and_date() -> None:
    previous = morning.material_update_claims(
        "The company announced a chip design partnership for its current platform."
    )
    current = morning.material_update_claims(
        "The company announced a chip design partnership for its current platform. "
        "The board approved release for October 2026."
    )

    new_claims = morning._new_update_claims(current, previous)

    assert len(new_claims) == 1
    assert "October 2026" in new_claims[0]["text"]



def test_material_update_returns_same_story_identity_with_new_development(monkeypatch) -> None:
    profile = load_reader_profile(ROOT / "config/alpha-prishtina.toml")
    identity = "https://example.test/d-matrix-follow-up"
    title = "d-Matrix Adopts NVIDIA NVLink Fusion for Rack-Scale XPU Deployment"
    previous_text = "The company announced a chip design partnership for its current platform."
    current_text = (
        previous_text
        + " The board approved a 2026-10 release for its first customer deployment."
    )
    signal = Signal(
        identity, title, identity, "NVIDIA Blog", "2026-09-14T08:00:00+00:00",
        current_text, "official statement", "nvidia", "en",
    )
    previous_claims = morning.material_update_claims(previous_text)
    previous_fingerprint = morning._update_fingerprint(previous_claims)
    history = {
        "schema": 1,
        "stories": {
            identity: {
                "facts": morning.facts(previous_text),
                "update_fingerprint": previous_fingerprint,
                "update_claims": previous_claims,
                "published_in": "2026-09-13T08:00:00+00:00",
                "title": title,
            }
        },
    }
    monkeypatch.setattr(morning, "normalize_snapshot", lambda snapshot: [signal])

    def treatment(current_signal, new_facts):
        return TreatmentResult(
            body=current_signal.text,
            minutes=1,
            treatment_type="source-text",
            source_words=len(current_signal.text.split()),
            treated_words=len(current_signal.text.split()),
            selected_sentences=0,
        )

    monkeypatch.setattr(morning, "treat_signal", treatment)
    snapshot = {
        "schema": 1,
        "plan": {"start": "2026-09-08T08:00:00+00:00", "end": "2026-09-15T08:00:00+00:00"},
        "observations": [],
    }

    edition, report, next_history = morning.compose(profile, snapshot, history, "alpha-prishtina")

    row = report["decisions"][0]
    assert row["id"] == identity == row["signal_id"]
    assert row["previous_update_fingerprint"] == previous_fingerprint
    assert row["update_fingerprint"] != previous_fingerprint
    assert row["history"] == "textual update"
    assert row["continuity_reason"] == "continuity: material update; new material claim(s) detected"
    assert any("2026-10" in claim["text"] for claim in row["new_update_claims"])
    assert row["selected"] and row["published_to_edition"]
    assert report["published_titles"] == [title]
    assert edition.items
    assert next_history["stories"][identity]["update_fingerprint"] == row["update_fingerprint"]
