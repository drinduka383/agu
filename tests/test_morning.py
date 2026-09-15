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

    edition, report, _ = morning.compose(profile, snapshot, {}, "alpha-prishtina")
    actual_seconds = sum(item.estimated_reading_minutes * 60 for item in edition.items)

    assert report["maximum_seconds"] == 12 * 60
    assert actual_seconds == report["used_seconds"]
    assert actual_seconds <= report["maximum_seconds"]
    assert len(edition.items) == 1
    assert set(report["published_titles"]) != {
        "d-Matrix Adopts NVIDIA NVLink Fusion for Rack-Scale XPU Deployment",
        "Inside Architect Labs’ Two-Week Chip Design",
    }
