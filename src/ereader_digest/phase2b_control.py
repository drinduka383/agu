from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .editorial import select_edition
from .extract import clean_to_xhtml
from .epub import build_epub
from .models import Edition, PublicationConfig
from .phase2b_prepare import PreparationError, PreparationResult, prepare_snapshot
from .phase2b_publish import PublicationError, resolve_publication_items
from .phase2b_select import ProfileRun, SelectionResult, load_canonical_profiles
from .phase2b_snapshot import SnapshotError

EXPECTED_STORY_COUNT = 51
EXPECTED_READY_COUNT = 12
PROFILE_NAME = "primary"
TARGET_MINUTES = 12
DEFAULT_SNAPSHOT = Path("var/phase-2b-control/snapshot-2026-09-09T071500Z")
DEFAULT_ANNOTATIONS = Path("config/phase-2b-control-2026-09-09-annotations.toml")
DEFAULT_EVENTS = Path("config/phase-2b-control-2026-09-09-events.toml")
DEFAULT_OUTPUT = Path("output/agu-phase-2b-control-edition-2026-09-09.epub")


class ControlError(RuntimeError):
    """The Sep 9 control fixture violates its reviewed boundary."""


def run_control_selection(preparation: PreparationResult, now: datetime) -> SelectionResult:
    if len(preparation.stories) != EXPECTED_STORY_COUNT:
        raise ControlError(f"expected {EXPECTED_STORY_COUNT} control Stories, got {len(preparation.stories)}")
    ready = tuple(value for value in preparation.stories if value.selector_ready)
    if len(ready) != EXPECTED_READY_COUNT:
        raise ControlError(f"expected {EXPECTED_READY_COUNT} selector-ready control Stories, got {len(ready)}")
    profile = dict(load_canonical_profiles())[PROFILE_NAME]
    if profile.target_reading_minutes != TARGET_MINUTES:
        raise ControlError("canonical primary reading budget changed")
    result = select_edition(tuple(value.story for value in ready), profile, now=now)
    return SelectionResult(
        preparation=preparation,
        now=now,
        ready_story_ids=tuple(value.story.id for value in ready),
        runs=(ProfileRun(PROFILE_NAME, result),),
    )


def build_control_edition(
    snapshot: Path = DEFAULT_SNAPSHOT,
    annotations: Path = DEFAULT_ANNOTATIONS,
    events: Path = DEFAULT_EVENTS,
    output: Path = DEFAULT_OUTPUT,
) -> tuple[SelectionResult, Edition, int]:
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    now = datetime.fromisoformat(manifest["cutoff"].replace("Z", "+00:00"))
    preparation = prepare_snapshot(
        snapshot, annotations, events, publication_cleaner=clean_to_xhtml
    )
    selection = run_control_selection(preparation, now)
    items, story_ids, total_seconds = resolve_publication_items(preparation, selection)
    publication = PublicationConfig(
        title="agu Sep 9 Phase 2B control edition", language="sq",
        timezone="Europe/Brussels", hours=24, max_items=12,
        output_dir=output.parent, database=Path("var/phase-2b-control/state.sqlite3"),
        concurrency=1, connect_timeout_seconds=1, read_timeout_seconds=1,
        max_response_bytes=1,
    )
    identity = json.dumps({
        "snapshot_id": preparation.snapshot_id,
        "prepared_sha256": preparation.prepared_sha256,
        "profile": PROFILE_NAME,
        "target_minutes": TARGET_MINUTES,
        "story_ids": story_ids,
    }, sort_keys=True, separators=(",", ":"))
    edition = Edition(
        id="urn:sha256:" + hashlib.sha256(identity.encode()).hexdigest(),
        profile_name=PROFILE_NAME,
        generated_at=now,
        publication_date=now.astimezone(ZoneInfo(publication.timezone)).date(),
        target_reading_minutes=TARGET_MINUTES,
        items=items,
    )
    build_epub(edition, publication, output)
    return selection, edition, total_seconds


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Sep 9 Phase 2B historical control EPUB")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    parser.add_argument("--annotations", type=Path, default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--events", type=Path, default=DEFAULT_EVENTS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    try:
        selection, edition, total = build_control_edition(args.snapshot, args.annotations, args.events, args.output)
        run = selection.runs[0].result
        print(json.dumps({
            "output": str(args.output), "prepared_sha256": selection.preparation.prepared_sha256,
            "selector_ready_story_count": len(selection.ready_story_ids),
            "selected_story_ids": [item.story.id for item in run.items],
            "published_reading_seconds": total,
            "edition_id": edition.id,
        }, indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, json.JSONDecodeError, SnapshotError, PreparationError,
            PublicationError, ControlError) as error:
        print(f"control publication failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
