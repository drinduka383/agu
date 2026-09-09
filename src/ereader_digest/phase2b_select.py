from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from .config import load_reader_profile
from .editorial import EditorialResult, family, rejection_reason, select_edition
from .models import ReaderProfile
from .phase2b_prepare import PreparationError, PreparationResult, PreparedStory, prepare_snapshot
from .phase2b_snapshot import SnapshotError

EXPECTED_STORY_COUNT = 48
EXPECTED_SELECTOR_READY_STORY_COUNT = 17
BUDGETS = (8, 12, 20)
CANONICAL_PROFILES = (
    ("primary", Path("config/editorial-example.toml")),
    ("developer", Path("config/editorial-developer.toml")),
    ("regional", Path("config/editorial-regional.toml")),
)


class SelectionError(RuntimeError):
    """Frozen Phase 2B inputs are not safe to pass to the selector."""


@dataclass(frozen=True, slots=True)
class ProfileRun:
    name: str
    result: EditorialResult


@dataclass(frozen=True, slots=True)
class SelectionResult:
    preparation: PreparationResult
    now: datetime
    ready_story_ids: tuple[str, ...]
    runs: tuple[ProfileRun, ...]


def _parse_utc(value: object, label: str) -> datetime:
    if not isinstance(value, str):
        raise SelectionError(f"{label} must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise SelectionError(f"{label} must be an ISO timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SelectionError(f"{label} must include a timezone")
    return parsed.astimezone(UTC)


def load_canonical_profiles(
    paths: tuple[tuple[str, Path], ...] = CANONICAL_PROFILES,
) -> tuple[tuple[str, ReaderProfile], ...]:
    profiles = tuple((name, load_reader_profile(path)) for name, path in paths)
    if len({name for name, _ in profiles}) != len(profiles):
        raise SelectionError("canonical profile names must be unique")
    return profiles


def selector_ready_stories(preparation: PreparationResult) -> tuple[PreparedStory, ...]:
    """Enforce the reviewed Step 3 boundary before any selector invocation."""
    if len(preparation.stories) != EXPECTED_STORY_COUNT:
        raise SelectionError(
            f"expected {EXPECTED_STORY_COUNT} frozen Stories, got {len(preparation.stories)}"
        )
    ready = tuple(story for story in preparation.stories if story.selector_ready)
    if len(ready) != EXPECTED_SELECTOR_READY_STORY_COUNT:
        raise SelectionError(
            "expected exactly "
            f"{EXPECTED_SELECTOR_READY_STORY_COUNT} selector-ready Stories, got {len(ready)}"
        )
    if any(story.needs_review or story.automatic_selection_blocks for story in ready):
        raise SelectionError("selector-ready population contains a reviewed block")
    return ready


def run_selections(
    preparation: PreparationResult,
    profiles: tuple[tuple[str, ReaderProfile], ...],
    *,
    now: datetime,
) -> SelectionResult:
    ready = selector_ready_stories(preparation)
    candidates = tuple(value.story for value in ready)
    runs = tuple(
        ProfileRun(name, select_edition(candidates, replace(profile, target_reading_minutes=budget), now=now))
        for name, profile in profiles
        for budget in BUDGETS
    )
    return SelectionResult(
        preparation=preparation,
        now=now,
        ready_story_ids=tuple(value.story.id for value in ready),
        runs=runs,
    )


def _time(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _row(values: tuple[object, ...]) -> str:
    return "| " + " | ".join(_cell(value) for value in values) + " |"


def _selected_ids(run: ProfileRun) -> tuple[str, ...]:
    return tuple(item.story.id for item in run.result.items)


def render_report(selection: SelectionResult) -> str:
    preparation = selection.preparation
    ready_by_id = {
        value.story.id: value for value in preparation.stories if value.story.id in selection.ready_story_ids
    }
    lines = [
        "# Phase 2B calibrated frozen real-source editorial selection",
        "",
        "Recorded from the exact frozen Step 2 snapshot after one bounded Phase 2A.2 "
        "policy calibration and the bounded KALLXO publication-preparation correction. Only the "
        "17 reviewed selector-ready Stories enter selection. Profiles, annotations, event mappings, "
        "sources, and selector policy are unchanged.",
        "",
        "## Frozen input gate",
        "",
        f"- Snapshot ID: `{preparation.snapshot_id}`",
        f"- Prepared-set SHA-256: `{preparation.prepared_sha256}`",
        f"- Selection clock: `{selection.now.isoformat().replace('+00:00', 'Z')}`",
        f"- Prepared Stories: {len(preparation.stories)}",
        f"- Selector-ready Stories: {len(selection.ready_story_ids)}",
        f"- Excluded before selection: {len(preparation.stories) - len(selection.ready_story_ids)}",
        "",
        f"The 48-Story and exact {EXPECTED_SELECTOR_READY_STORY_COUNT}-ready checks run before "
        "the first selector call. "
        "A changed count fails the run rather than silently changing the candidate pool.",
        "",
        "## Selection summary",
        "",
        "| Profile | Budget | Used | Ceiling | Items | Underfill | Selected Story IDs |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for run in selection.runs:
        result = run.result
        target = result.profile.target_reading_minutes * 60
        lines.append(_row((
            run.name, f"{result.profile.target_reading_minutes}:00", _time(result.used_seconds),
            _time(result.ceiling_seconds), len(result.items), _time(max(0, target - result.used_seconds)),
            ", ".join(_selected_ids(run)) or "none",
        )))

    for run in selection.runs:
        result = run.result
        selected = {item.story.id: item for item in result.items}
        lines += [
            "", f"## {run.name} profile - {result.profile.target_reading_minutes} minutes", "",
            f"Location: {_cell(result.profile.location)}. Interests: "
            + ", ".join(f"{_cell(key)}={value}" for key, value in sorted(result.profile.interests.items()))
            + ".",
            "", "### Editorial order", "",
            "| Order | Story | Family | Cost | Cumulative | Admission |",
            "|---:|---|---|---:|---:|---|",
        ]
        cumulative = 0
        ranking = {row.story.id: row for row in result.ranking}
        for index, item in enumerate(result.items, 1):
            cumulative += item.estimated_reading_seconds
            lines.append(_row((
                index, item.story.id, family(item.story), _time(item.estimated_reading_seconds),
                _time(cumulative), ranking[item.story.id].admission,
            )))
        if not result.items:
            lines.append(_row(("-", "none", "-", "0:00", "0:00", "-")))
        lines += [
            "", "### Candidate outcomes and failure reasons", "",
            "| Story | Cost | Base | Admission | Outcome / reason |",
            "|---|---:|---:|---|---|",
        ]
        for assessment in result.ranking:
            chosen = selected.get(assessment.story.id)
            outcome = (
                f"selected {chosen.presentation_depth}"
                if chosen else rejection_reason(assessment, result)
            )
            lines.append(_row((
                assessment.story.id, _time(ready_by_id[assessment.story.id].reading_seconds),
                assessment.signals.score, assessment.admission, outcome,
            )))

    lines += ["", "## Deterministic failure analysis", ""]
    for name in dict.fromkeys(run.name for run in selection.runs):
        profile_runs = [run for run in selection.runs if run.name == name]
        lines += [f"### {name}", ""]
        previous: set[str] = set()
        for run in profile_runs:
            result = run.result
            selected = set(_selected_ids(run))
            rejected = Counter(
                row.exclusion or "admitted but not selected"
                for row in result.ranking if row.story.id not in selected
            )
            lost = sorted(previous - selected)
            target = result.profile.target_reading_minutes * 60
            lines.append(
                f"- {result.profile.target_reading_minutes} minutes: used {_time(result.used_seconds)}; "
                f"underfill {_time(max(0, target - result.used_seconds))}; "
                f"continuity losses from prior budget: {', '.join(lost) or 'none'}; "
                f"unselected outcomes: "
                + ", ".join(f"{key}={value}" for key, value in sorted(rejected.items()))
                + "."
            )
            previous = selected
        lines.append("")

    signatures: dict[tuple[int, tuple[str, ...]], list[str]] = {}
    for run in selection.runs:
        key = (run.result.profile.target_reading_minutes, _selected_ids(run))
        signatures.setdefault(key, []).append(run.name)
    identical = [
        f"{budget} minutes: {', '.join(names)}"
        for (budget, _), names in signatures.items() if len(names) > 1
    ]
    lines += [
        "Cross-profile identical selections: " + ("; ".join(identical) if identical else "none") + ".",
        "",
        "This report exposes underfill, admission rejection, budget-fit rejection, profile "
        "differentiation, and cross-budget continuity for the calibrated policy. Human review and "
        "the gate classification are recorded in `PHASE_2A_2.md`.",
        "",
        "Publication-document resolution and the development EPUB are recorded separately in "
        "`PHASE_2B_PUBLICATION.md`.",
        "",
    ]
    return "\n".join(lines)


def write_report(selection: SelectionResult, output: Path) -> str:
    report = render_report(selection)
    digest = hashlib.sha256(report.encode("utf-8")).hexdigest()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report, encoding="utf-8")
    return digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run calibrated Phase 2B selection after the corrected 17-Story readiness gate"
    )
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--annotations", type=Path, default=Path("config/phase-2b-annotations.toml"))
    parser.add_argument("--events", type=Path, default=Path("config/phase-2b-events.toml"))
    parser.add_argument("--output", type=Path, default=Path("docs/PHASE_2B_SELECTION.md"))
    arguments = parser.parse_args(argv)
    try:
        manifest = json.loads((arguments.snapshot / "manifest.json").read_text(encoding="utf-8"))
        now = _parse_utc(manifest.get("cutoff"), "snapshot cutoff")
        preparation = prepare_snapshot(arguments.snapshot, arguments.annotations, arguments.events)
        selection = run_selections(preparation, load_canonical_profiles(), now=now)
        digest = write_report(selection, arguments.output)
        print(json.dumps({
            "snapshot_id": preparation.snapshot_id,
            "prepared_sha256": preparation.prepared_sha256,
            "selector_ready_story_count": len(selection.ready_story_ids),
            "profile_count": len({run.name for run in selection.runs}),
            "budget_count": len(BUDGETS),
            "run_count": len(selection.runs),
            "report": str(arguments.output),
            "report_sha256": digest,
        }, indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, json.JSONDecodeError, SnapshotError, PreparationError, SelectionError) as error:
        print(f"selection failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
