from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .epub import build_epub
from .extract import clean_to_xhtml
from .models import Edition, Item, PublicationConfig
from .phase2b_prepare import (
    KALLXO_SYNDICATION_FOOTER,
    PreparationError,
    PreparationResult,
    _word_count,
    prepare_snapshot,
)
from .phase2b_select import (
    SelectionError,
    SelectionResult,
    load_canonical_profiles,
    run_selections,
)
from .phase2b_snapshot import SnapshotError

PROFILE_NAME = "primary"
TARGET_MINUTES = 12
DEFAULT_OUTPUT = Path("output/agu-phase-2b-development-edition-2026-09-08.epub")


class PublicationError(RuntimeError):
    """A selected Story cannot be resolved to its prepared publication document."""


@dataclass(frozen=True, slots=True)
class PublicationResult:
    preparation: PreparationResult
    selection: SelectionResult
    edition: Edition
    selected_story_ids: tuple[str, ...]
    published_reading_seconds: int
    output_path: Path


def _publication_config(output_path: Path) -> PublicationConfig:
    return PublicationConfig(
        title="agu Phase 2B development edition",
        language="sq",
        timezone="Europe/Brussels",
        hours=24,
        max_items=12,
        output_dir=output_path.parent,
        database=Path("var/phase-2b/development.sqlite3"),
        concurrency=1,
        connect_timeout_seconds=1,
        read_timeout_seconds=1,
        max_response_bytes=1,
    )


def resolve_publication_items(
    preparation: PreparationResult,
    selection: SelectionResult,
) -> tuple[tuple[Item, ...], tuple[str, ...], int]:
    runs = [
        run for run in selection.runs
        if run.name == PROFILE_NAME and run.result.profile.target_reading_minutes == TARGET_MINUTES
    ]
    if len(runs) != 1:
        raise PublicationError("canonical primary 12-minute selection is missing or ambiguous")
    run = runs[0]
    prepared_by_id = {value.story.id: value for value in preparation.stories}
    documents_by_id = {value.id: value for value in preparation.documents}
    items: list[Item] = []
    story_ids: list[str] = []
    total_seconds = 0
    for planned in run.result.items:
        prepared = prepared_by_id.get(planned.story.id)
        if prepared is None:
            raise PublicationError(f"selected Story is absent from preparation: {planned.story.id}")
        document = documents_by_id.get(prepared.representative_document_id)
        if document is None:
            raise PublicationError(f"representative document is missing: {planned.story.id}")
        if planned.presentation_depth != "standard" or planned.estimated_reading_seconds != document.reading_seconds:
            raise PublicationError(f"selector cost does not match publication document: {planned.story.id}")
        if KALLXO_SYNDICATION_FOOTER.search(document.publication_text):
            raise PublicationError(f"selected publication document retains KALLXO chrome: {document.id}")
        body_xhtml = clean_to_xhtml(document.publication_text, document.canonical_url)
        if _word_count(body_xhtml) != document.word_count:
            raise PublicationError(f"XHTML cleanup changed publication words: {document.id}")
        source_items = [item for item in prepared.story.source_items if item.key == document.id]
        if len(source_items) != 1:
            raise PublicationError(f"representative Item resolution is ambiguous: {planned.story.id}")
        items.append(replace(
            source_items[0],
            body_xhtml=body_xhtml,
            estimated_reading_minutes=max(1, round(document.reading_seconds / 60)),
            image=None,
        ))
        story_ids.append(planned.story.id)
        total_seconds += document.reading_seconds
    if total_seconds != run.result.used_seconds:
        raise PublicationError("published reading time does not equal selector usage")
    return tuple(items), tuple(story_ids), total_seconds


def build_development_edition(
    snapshot: Path,
    annotations: Path,
    events: Path,
    output_path: Path = DEFAULT_OUTPUT,
) -> PublicationResult:
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    now = datetime.fromisoformat(manifest["cutoff"].replace("Z", "+00:00"))
    preparation = prepare_snapshot(snapshot, annotations, events)
    selection = run_selections(preparation, load_canonical_profiles(), now=now)
    items, story_ids, total_seconds = resolve_publication_items(preparation, selection)
    publication = _publication_config(output_path)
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
    build_epub(edition, publication, output_path)
    return PublicationResult(
        preparation=preparation,
        selection=selection,
        edition=edition,
        selected_story_ids=story_ids,
        published_reading_seconds=total_seconds,
        output_path=output_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the canonical Phase 2B development EPUB")
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--annotations", type=Path, default=Path("config/phase-2b-annotations.toml"))
    parser.add_argument("--events", type=Path, default=Path("config/phase-2b-events.toml"))
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    arguments = parser.parse_args(argv)
    try:
        result = build_development_edition(
            arguments.snapshot, arguments.annotations, arguments.events, arguments.output
        )
        print(json.dumps({
            "output": str(result.output_path),
            "prepared_sha256": result.preparation.prepared_sha256,
            "published_reading_seconds": result.published_reading_seconds,
            "selected_story_ids": result.selected_story_ids,
            "selector_ready_story_count": len(result.selection.ready_story_ids),
        }, indent=2, sort_keys=True))
        return 0
    except (
        OSError, ValueError, json.JSONDecodeError, SnapshotError, PreparationError,
        SelectionError, PublicationError,
    ) as error:
        print(f"publication failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
