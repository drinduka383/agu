from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import shutil
import sys
import tempfile
import tomllib
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .editorial import family
from .models import Item, PresentationOption, Story
from .phase2b_snapshot import SnapshotError, replay_snapshot

WORDS_PER_MINUTE = 220
SCHEMA_VERSION = 1
MIN_STANDARD_WORDS = 100
LONG_PUBLICATION_WORDS = 1000
EVENT_GROUPING_POLICY = "explicit_reviewed_only"
FAMILY_BY_FIRST_TOPIC = {
    "world": "world",
    "science": "science",
    "technology": "technology",
    "engineering": "engineering",
    "robotics": "engineering",
    "prosthetics": "engineering",
    "bci": "engineering",
    "formula_1": "sport",
    "sport": "sport",
    "transportation": "mobility",
    "public_health": "public_health",
    "disaster_response": "world",
}
ALLOWED_CONSEQUENCES = {
    "cross_border", "geopolitical_economic", "historic_scale",
    "widespread_safety", "major_science_technology",
}
ALLOWED_UTILITY_KINDS = {"practical", "professional", "intellectual"}
SOURCE_BODY_KINDS = {
    "bbc-world": {"summary"},
    "global-voices": {"content"},
    "kallxo": {"content"},
    "balkan-insight": {"summary"},
    "mit-news-robotics": {"content"},
    "elife-recent": {"summary"},
    "sciencedaily-top-science": {"summary"},
    "motorsport-week-f1": {"content"},
}
SOURCE_LANGUAGES = {"kallxo": "sq"}
SOURCE_USAGE = {
    "bbc-world": ("feed-teaser-only", "linked-page-rights-unresolved"),
    "global-voices": ("feed-full-content", "cc-by-attribution-required"),
    "kallxo": ("feed-full-or-substantial", "source-language-only", "reuse-rights-unresolved"),
    "balkan-insight": ("feed-teaser-only", "linked-page-rights-unresolved"),
    "mit-news-robotics": ("feed-full-content", "mit-news-attribution-required"),
    "elife-recent": ("feed-abstract-only", "cc-by-attribution-required", "date-only-timestamp"),
    "sciencedaily-top-science": ("feed-summary-only", "linked-full-text-prohibited"),
    "motorsport-week-f1": ("feed-full-or-substantial", "reuse-rights-unresolved"),
}

# Bounded publication-preparation corrections approved for the frozen Phase 2B
# fixture. Stable snapshot IDs ensure no other KALLXO document changes implicitly.
KALLXO_FOOTER_CORRECTIONS = {
    "402bf2d86c3fa88d769a68c6e977d3d621ecc74a865c52903301e57233166646": (101, 89),
    "56377f8cc31dbcfa61024ef5adcf4a9534a08d3e191cc84bcfc9c330650ecde2": (249, 224),
    "7f64fc5ad8829303e7028e2fa1956d38c5fbf68674d21a42b127c407f0dc7666": (575, 557),
    "82ba0409d209f591a782d2e09b99ea0490cfe25261388437595ff31eb10c21c2": (1307, 1284),
    "9d1d4b1c33c808145ed518941b31e6e91c1be187ee52ab9f4dfec6b1e9a976cb": (359, 331),
    "a0238c73680558e5d33a5590f821a74132e9c977abb89ef31d8ffea30d864117": (924, 897),
    # Sep 9 control fixture: the same established KALLXO footer cleanup.
    "1cf7ccf1164303d85ed9876b32d896b95bc927b11846b0a8935c51f463fe55a0": (624, 604),
    "53b24568ef6782a153aeb5b1d31b8ad4e8ea682ef3c60955580b43db5eb3bdf8": (285, 263),
    "720a52dcec63b21d2eb5343003d47f9110208f0ba6b1ae880a7addff7bb2ef24": (672, 648),
    "832fdd415b5d14235db33bc5362e13c20fc79560538af3a0e56f9d858105f753": (295, 275),
    "8c2cfccea9ec68f35c9a84e579de7e53798268d40b9e89c5c91fbb39c8643185": (925, 902),
}
KALLXO_SYNDICATION_FOOTER = re.compile(
    r'<p>The post <a href="(?P<url>[^"]+)">(?P<title>.*?)</a> appeared first on '
    r'<a href="https://kallxo\.com">Raporto Korrupsionin! KALLXO\.com</a>\.</p>\s*$',
    re.DOTALL,
)


class PreparationError(RuntimeError):
    """Frozen Phase 2B candidates or reviewed metadata are inconsistent."""


@dataclass(frozen=True, slots=True)
class PreparedDocument:
    id: str
    source_id: str
    source_name: str
    source_item_id: str | None
    canonical_url: str
    title: str
    author: str | None
    published_at: str
    published_raw: str | None
    published_precision: str
    published_interval_end: str | None
    window_membership: str | None
    source_language: str
    entry_language: str | None
    categories: tuple[str, ...]
    body_kind: str
    publication_text: str
    publication_text_sha256: str
    word_count: int
    reading_seconds: int
    publication_length_class: str
    standard_treatment_eligible: bool
    standard_treatment_reasons: tuple[str, ...]
    usage_constraints: tuple[str, ...]
    provenance: dict[str, Any]


@dataclass(frozen=True, slots=True)
class PreparedStory:
    story: Story
    primary_family: str
    document_ids: tuple[str, ...]
    representative_document_id: str
    representative_reason: str
    event_mapping_kind: str
    event_mapping_reason: str | None
    utility_kinds: tuple[str, ...]
    needs_review: tuple[str, ...]
    automatic_selection_blocks: tuple[str, ...]
    evidence_note: str

    @property
    def reading_seconds(self) -> int:
        return self.story.options[0].reading_seconds

    @property
    def selector_ready(self) -> bool:
        return not self.needs_review and not self.automatic_selection_blocks


@dataclass(frozen=True, slots=True)
class PreparationResult:
    snapshot_id: str
    documents: tuple[PreparedDocument, ...]
    stories: tuple[PreparedStory, ...]
    rejections: tuple[dict[str, str], ...]
    needs_review_count: int
    prepared_sha256: str



def prepare_snapshot(
    snapshot_path: Path,
    annotations_path: Path,
    events_path: Path,
    output_path: Path | None = None,
    publication_cleaner: Callable[[str, str | None], str] | None = None,
) -> PreparationResult:
    replay = replay_snapshot(snapshot_path)
    rows = [json.loads(line) for line in (snapshot_path / "candidates.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()]
    annotations = _load_toml(annotations_path, "annotations")
    events = _load_toml(events_path, "events")
    manifest = json.loads((snapshot_path / "manifest.json").read_text(encoding="utf-8"))
    result = prepare_rows(
        rows, annotations, events, replay["snapshot_id"], manifest["window_start"], manifest["cutoff"],
        publication_cleaner=publication_cleaner,
    )
    if output_path is not None:
        write_prepared(result, output_path)
    return result



def _load_toml(path: Path, table: str) -> dict[str, Any]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise PreparationError(f"cannot read reviewed {table} TOML") from error
    if data.get("version") != SCHEMA_VERSION or not isinstance(data.get(table), list):
        raise PreparationError(f"reviewed {table} must use version 1 and [[{table}]] entries")
    return data



def prepare_rows(
    rows: list[dict[str, Any]],
    annotation_data: dict[str, Any],
    event_data: dict[str, Any],
    snapshot_id: str,
    window_start: str,
    cutoff: str,
    *,
    publication_cleaner: Callable[[str, str | None], str] | None = None,
) -> PreparationResult:
    if annotation_data.get("snapshot_id") != snapshot_id or event_data.get("snapshot_id") != snapshot_id:
        raise PreparationError("review files do not match the frozen snapshot")
    if event_data.get("grouping_policy") != EVENT_GROUPING_POLICY:
        raise PreparationError("event map must require explicit reviewed same-event grouping")
    parsed_window_start = _parse_utc(window_start, "snapshot window start")
    parsed_cutoff = _parse_utc(cutoff, "snapshot cutoff")
    if parsed_cutoff <= parsed_window_start:
        raise PreparationError("snapshot window must end after it starts")
    row_ids = [row.get("id") for row in rows]
    if any(not isinstance(value, str) or not value for value in row_ids) or len(set(row_ids)) != len(row_ids):
        raise PreparationError("snapshot candidates require unique stable IDs")

    documents: dict[str, PreparedDocument] = {}
    rejections: list[dict[str, str]] = []
    for row in rows:
        document, reason = _prepare_document(
            row, parsed_window_start, parsed_cutoff, publication_cleaner
        )
        if document is None:
            rejections.append({"candidate_id": row["id"], "reason": reason or "unusable_body"})
        else:
            documents[document.id] = document

    canonical_owners: dict[str, str] = {}
    source_identity_owners: dict[tuple[str, str], str] = {}
    for document in documents.values():
        previous = canonical_owners.setdefault(document.canonical_url, document.id)
        if previous != document.id:
            raise PreparationError("duplicate canonical identity across prepared documents")
        source_identity = (document.source_id, document.source_item_id or document.canonical_url)
        previous = source_identity_owners.setdefault(source_identity, document.id)
        if previous != document.id:
            raise PreparationError("duplicate publisher identity across prepared documents")

    events = event_data["events"]
    annotations = annotation_data["annotations"]
    if any(not isinstance(value, dict) for value in events + annotations):
        raise PreparationError("review entries must be TOML tables")
    annotation_by_id = _unique_by(annotations, "story_id", "annotation")
    event_by_id = _unique_by(events, "id", "event")
    if set(annotation_by_id) != set(event_by_id):
        raise PreparationError("annotations and event map must contain the same story IDs")

    assigned: list[str] = []
    stories: list[PreparedStory] = []
    rejected_ids = {row["candidate_id"] for row in rejections}
    for story_id in sorted(event_by_id):
        event = event_by_id[story_id]
        annotation = annotation_by_id[story_id]
        document_ids = event.get("documents")
        representative = event.get("representative_document")
        reason = event.get("representative_reason")
        if (
            not isinstance(document_ids, list) or not document_ids
            or any(not isinstance(value, str) or not value for value in document_ids)
            or len(set(document_ids)) != len(document_ids)
        ):
            raise PreparationError(f"story {story_id} requires unique document IDs")
        if representative not in document_ids or not isinstance(reason, str) or not reason.strip():
            raise PreparationError(f"story {story_id} requires an explicit representative document")
        mapping_kind = event.get("mapping_kind")
        mapping_reason = event.get("mapping_reason")
        if len(document_ids) > 1:
            if (
                mapping_kind != "reviewed_same_event"
                or not isinstance(mapping_reason, str)
                or not mapping_reason.strip()
            ):
                raise PreparationError(
                    f"story {story_id} requires an explicit reviewed same-event mapping"
                )
        elif mapping_kind is not None or mapping_reason is not None:
            raise PreparationError(f"story {story_id} cannot declare same-event grouping for one document")
        assigned.extend(document_ids)
        missing = set(document_ids) - set(row_ids)
        if missing:
            raise PreparationError(f"story {story_id} references unknown candidate IDs")
        if set(document_ids) & rejected_ids:
            rejections.append({"candidate_id": story_id, "reason": "story_contains_rejected_document"})
            continue
        event_documents = tuple(documents[value] for value in document_ids)
        source_identities = [
            (document.source_id, document.source_item_id or document.canonical_url)
            for document in event_documents
        ]
        if len(set(source_identities)) != len(source_identities):
            raise PreparationError(f"story {story_id} contains duplicate source identities")
        stories.append(_prepare_story(
            story_id, event_documents, representative, reason.strip(),
            mapping_kind or "single_document", mapping_reason.strip() if mapping_reason else None,
            annotation, cutoff,
        ))

    if Counter(assigned) != Counter(row_ids):
        raise PreparationError("event map must assign every frozen candidate exactly once")
    story_ids = {story.story.id for story in stories}
    for prepared in stories:
        unknown = set(prepared.story.context_for) - story_ids
        if unknown:
            raise PreparationError(f"story {prepared.story.id} has unknown context references")

    document_rows = [_document_row(documents[key]) for key in sorted(documents)]
    story_rows = [_story_row(story) for story in sorted(stories, key=lambda value: value.story.id)]
    rejection_rows = sorted(rejections, key=lambda value: (value["candidate_id"], value["reason"]))
    prepared_bytes = _json_lines(document_rows) + _json_lines(story_rows) + _json_lines(rejection_rows)
    return PreparationResult(
        snapshot_id=snapshot_id,
        documents=tuple(documents[key] for key in sorted(documents)),
        stories=tuple(sorted(stories, key=lambda value: value.story.id)),
        rejections=tuple(rejection_rows),
        needs_review_count=sum(bool(story.needs_review) for story in stories),
        prepared_sha256=hashlib.sha256(prepared_bytes).hexdigest(),
    )



def _prepare_document(
    row: dict[str, Any],
    window_start: datetime,
    cutoff: datetime,
    publication_cleaner: Callable[[str, str | None], str] | None = None,
) -> tuple[PreparedDocument | None, str | None]:
    body = row.get("body_html")
    if not isinstance(body, str):
        return None, "unusable_body"
    if hashlib.sha256(body.encode()).hexdigest() != row.get("body_sha256"):
        raise PreparationError(f"candidate body checksum mismatch: {row.get('id')}")
    publication_text = _publication_text(row, body)
    if publication_cleaner is not None:
        publication_text = publication_cleaner(publication_text, row.get("canonical_url"))
    if not _plain_text(publication_text):
        return None, "unusable_body"
    source_id = row.get("source_id")
    if source_id not in SOURCE_USAGE:
        raise PreparationError(f"unknown frozen source: {source_id}")
    if row.get("body_kind") not in SOURCE_BODY_KINDS[source_id]:
        raise PreparationError(f"candidate violates frozen text policy: {row.get('id')}")
    required_language = SOURCE_LANGUAGES.get(source_id)
    if required_language and row.get("source_language") != required_language:
        raise PreparationError(f"candidate violates source-language policy: {row.get('id')}")
    published_at = _parse_utc(row.get("published_at"), f"candidate timestamp: {row.get('id')}")
    precision = row.get("published_precision")
    interval_end_value = row.get("published_interval_end")
    membership = row.get("window_membership")
    if precision == "date":
        interval_end = _parse_utc(
            interval_end_value, f"candidate timestamp interval: {row.get('id')}"
        )
        if interval_end - published_at != timedelta(days=1):
            raise PreparationError(f"candidate date interval must span one day: {row.get('id')}")
        if interval_end <= window_start or published_at > cutoff:
            raise PreparationError(f"candidate date interval is outside the snapshot window: {row.get('id')}")
        expected_membership = (
            "date_overlap_uncertain"
            if published_at < window_start or interval_end > cutoff
            else "date_interval_inside"
        )
        if membership != expected_membership:
            raise PreparationError(f"candidate date interval membership mismatch: {row.get('id')}")
    elif interval_end_value is not None or membership is not None:
        raise PreparationError(f"exact candidate cannot carry a date interval: {row.get('id')}")
    elif published_at < window_start or published_at > cutoff:
        raise PreparationError(f"candidate timestamp is outside the snapshot window: {row.get('id')}")
    words = _word_count(publication_text)
    if words == 0:
        return None, "unusable_body"
    required = ("id", "source_name", "canonical_url", "title", "published_at",
                "published_precision", "source_language", "body_kind", "provenance")
    if any(row.get(key) is None for key in required):
        raise PreparationError(f"candidate is missing preserved metadata: {row.get('id')}")
    usage_constraints = SOURCE_USAGE[source_id]
    treatment_reasons: list[str] = []
    if "feed-teaser-only" in usage_constraints:
        treatment_reasons.append("feed_teaser_only")
    if words < MIN_STANDARD_WORDS:
        treatment_reasons.append("under_100_words")
    if words < MIN_STANDARD_WORDS:
        length_class = "too_short"
    elif words > LONG_PUBLICATION_WORDS:
        length_class = "unusually_long"
    else:
        length_class = "typical"
    return PreparedDocument(
        id=row["id"], source_id=source_id, source_name=row["source_name"],
        source_item_id=row.get("source_item_id"), canonical_url=row["canonical_url"],
        title=row["title"], author=row.get("author"), published_at=row["published_at"],
        published_raw=row.get("published_raw"), published_precision=row["published_precision"],
        published_interval_end=row.get("published_interval_end"),
        window_membership=row.get("window_membership"), source_language=row["source_language"],
        entry_language=row.get("entry_language"), categories=tuple(row.get("categories") or ()),
        body_kind=row["body_kind"], publication_text=publication_text,
        publication_text_sha256=hashlib.sha256(publication_text.encode()).hexdigest(), word_count=words,
        reading_seconds=max(1, math.ceil(words * 60 / WORDS_PER_MINUTE)),
        publication_length_class=length_class,
        standard_treatment_eligible=not treatment_reasons,
        standard_treatment_reasons=tuple(treatment_reasons),
        usage_constraints=usage_constraints, provenance=dict(row["provenance"]),
    ), None



def _publication_text(row: dict[str, Any], body: str) -> str:
    expected_counts = KALLXO_FOOTER_CORRECTIONS.get(row.get("id"))
    if expected_counts is None:
        return body
    if row.get("source_id") != "kallxo":
        raise PreparationError(f"approved KALLXO correction has wrong source: {row.get('id')}")
    match = KALLXO_SYNDICATION_FOOTER.search(body)
    if match is None:
        raise PreparationError(f"approved KALLXO syndication footer is missing: {row.get('id')}")
    if match.group("url") != row.get("canonical_url"):
        raise PreparationError(f"KALLXO syndication footer URL mismatch: {row.get('id')}")
    if _plain_text(match.group("title")) != row.get("title"):
        raise PreparationError(f"KALLXO syndication footer title mismatch: {row.get('id')}")
    publication_text = body[:match.start()].rstrip()
    before_words, after_words = expected_counts
    if _word_count(body) != before_words or _word_count(publication_text) != after_words:
        raise PreparationError(f"KALLXO syndication footer word-count mismatch: {row.get('id')}")
    return publication_text



def _prepare_story(
    story_id: str,
    documents: tuple[PreparedDocument, ...],
    representative_id: str,
    representative_reason: str,
    event_mapping_kind: str,
    event_mapping_reason: str | None,
    annotation: dict[str, Any],
    cutoff: str,
) -> PreparedStory:
    list_fields = (
        "topics", "locations", "broader_consequences", "utility_kinds", "utility_topics",
        "utility_locations", "utility_tools", "context_for", "needs_review",
    )
    for field in list_fields:
        values = annotation.get(field)
        if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
            raise PreparationError(f"story {story_id} requires a valid {field} list")
        if len(set(values)) != len(values):
            raise PreparationError(f"story {story_id} has duplicate {field} values")
    topics = annotation["topics"]
    primary_family = annotation.get("primary_family")
    if not topics or FAMILY_BY_FIRST_TOPIC.get(topics[0]) != primary_family:
        raise PreparationError(f"story {story_id} primary family does not match its first topic")
    if set(annotation["broader_consequences"]) - ALLOWED_CONSEQUENCES:
        raise PreparationError(f"story {story_id} has unknown broader consequences")
    if set(annotation["utility_kinds"]) - ALLOWED_UTILITY_KINDS:
        raise PreparationError(f"story {story_id} has unknown utility kinds")
    scope = annotation.get("scope")
    if scope not in {"local", "regional", "global"}:
        raise PreparationError(f"story {story_id} has invalid scope")
    for field in ("public_importance", "confidence", "utility_level"):
        if type(annotation.get(field)) is not int or annotation[field] not in range(4):
            raise PreparationError(f"story {story_id} has invalid {field}")
    if (
        any(document.window_membership == "date_overlap_uncertain" for document in documents)
        and "publication_time" not in annotation["needs_review"]
    ):
        raise PreparationError(f"story {story_id} must flag date-only publication time")
    evidence = annotation.get("evidence_note")
    if not isinstance(evidence, str) or not evidence.strip():
        raise PreparationError(f"story {story_id} requires an evidence note")
    representative = next(document for document in documents if document.id == representative_id)
    automatic_selection_blocks = list(representative.standard_treatment_reasons)
    if any(document.window_membership == "date_overlap_uncertain" for document in documents):
        automatic_selection_blocks.append("date_interval_crosses_window")
    source_items = tuple(_item(document, cutoff) for document in sorted(documents, key=lambda value: value.id))
    model = Story(
        id=story_id, title=representative.title, source_items=source_items,
        topics=tuple(topics), locations=tuple(annotation["locations"]), scope=scope,
        public_importance=annotation["public_importance"], confidence=annotation["confidence"],
        options=(PresentationOption("standard", representative.reading_seconds),),
        broader_consequences=tuple(annotation["broader_consequences"]),
        utility_level=annotation["utility_level"],
        utility_kinds=tuple(annotation["utility_kinds"]),
        utility_topics=tuple(annotation["utility_topics"]),
        utility_locations=tuple(annotation["utility_locations"]),
        utility_tools=tuple(annotation["utility_tools"]),
        context_for=tuple(annotation["context_for"]),
    )
    if family(model) != primary_family:
        raise PreparationError(f"story {story_id} is incompatible with editorial family policy")
    return PreparedStory(
        story=model, primary_family=primary_family,
        document_ids=tuple(document.id for document in documents),
        representative_document_id=representative_id,
        representative_reason=representative_reason,
        event_mapping_kind=event_mapping_kind,
        event_mapping_reason=event_mapping_reason,
        utility_kinds=tuple(annotation["utility_kinds"]),
        needs_review=tuple(annotation["needs_review"]),
        automatic_selection_blocks=tuple(automatic_selection_blocks),
        evidence_note=evidence.strip(),
    )



def _parse_utc(value: Any, label: str) -> datetime:
    if not isinstance(value, str):
        raise PreparationError(f"{label} must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise PreparationError(f"{label} must be an ISO timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise PreparationError(f"{label} must include a timezone")
    return parsed.astimezone(UTC)


def _item(document: PreparedDocument, cutoff: str) -> Item:
    published = _parse_utc(document.published_at, f"candidate timestamp: {document.id}")
    first_seen = _parse_utc(cutoff, "snapshot cutoff")
    return Item(
        key=document.id, source_id=document.source_id, source_name=document.source_name,
        source_priority=0, source_item_id=document.source_item_id,
        canonical_url=document.canonical_url, title=document.title, author=document.author,
        published_at=published, first_seen_at=first_seen, body_xhtml=document.publication_text,
        has_full_feed_content=document.body_kind == "content",
        estimated_reading_minutes=max(1, math.ceil(document.reading_seconds / 60)),
    )



def _unique_by(rows: list[dict[str, Any]], key: str, label: str) -> dict[str, dict[str, Any]]:
    values: dict[str, dict[str, Any]] = {}
    for row in rows:
        value = row.get(key)
        if not isinstance(value, str) or not value or value in values:
            raise PreparationError(f"reviewed {label} IDs must be unique non-empty text")
        values[value] = row
    return values



def _plain_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()



def _word_count(value: str) -> int:
    return len(re.findall(r"[^\W_]+(?:[’'-][^\W_]+)*", _plain_text(value), flags=re.UNICODE))



def _document_row(document: PreparedDocument) -> dict[str, Any]:
    row = asdict(document)
    row["categories"] = list(document.categories)
    row["standard_treatment_reasons"] = list(document.standard_treatment_reasons)
    row["usage_constraints"] = list(document.usage_constraints)
    row["kind"] = "document"
    return row



def _story_row(prepared: PreparedStory) -> dict[str, Any]:
    story = prepared.story
    return {
        "kind": "story", "id": story.id, "title": story.title,
        "document_ids": list(prepared.document_ids),
        "representative_document_id": prepared.representative_document_id,
        "representative_reason": prepared.representative_reason,
        "event_mapping_kind": prepared.event_mapping_kind,
        "event_mapping_reason": prepared.event_mapping_reason,
        "topics": list(story.topics), "primary_family": prepared.primary_family,
        "locations": list(story.locations), "scope": story.scope,
        "public_importance": story.public_importance,
        "broader_consequences": list(story.broader_consequences),
        "confidence": story.confidence, "utility_level": story.utility_level,
        "utility_kinds": list(prepared.utility_kinds),
        "utility_topics": list(story.utility_topics),
        "utility_locations": list(story.utility_locations),
        "utility_tools": list(story.utility_tools), "context_for": list(story.context_for),
        "needs_review": list(prepared.needs_review),
        "automatic_selection_blocks": list(prepared.automatic_selection_blocks),
        "selector_ready": prepared.selector_ready,
        "evidence_note": prepared.evidence_note, "reading_seconds": prepared.reading_seconds,
    }



def _json_lines(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(
        (json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
        for row in rows
    )



def write_prepared(result: PreparationResult, output_path: Path) -> None:
    if output_path.exists():
        raise PreparationError(f"prepared output already exists: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{output_path.name}.", dir=output_path.parent))
    try:
        document_bytes = _json_lines([_document_row(value) for value in result.documents])
        story_bytes = _json_lines([_story_row(value) for value in result.stories])
        rejection_bytes = _json_lines(list(result.rejections))
        (temporary / "documents.jsonl").write_bytes(document_bytes)
        (temporary / "stories.jsonl").write_bytes(story_bytes)
        (temporary / "rejections.jsonl").write_bytes(rejection_bytes)
        manifest = {
            "schema_version": SCHEMA_VERSION, "snapshot_id": result.snapshot_id,
            "document_count": len(result.documents), "story_count": len(result.stories),
            "multi_source_story_count": sum(
                len({item.source_id for item in value.story.source_items}) > 1
                for value in result.stories
            ),
            "rejection_count": len(result.rejections),
            "rejection_counts": dict(sorted(Counter(value["reason"] for value in result.rejections).items())),
            "needs_review_count": result.needs_review_count,
            "selector_ready_story_count": sum(value.selector_ready for value in result.stories),
            "standard_treatment_eligible_document_count": sum(
                value.standard_treatment_eligible for value in result.documents
            ),
            "publication_length_counts": dict(sorted(Counter(
                value.publication_length_class for value in result.documents
            ).items())),
            "words_per_minute": WORDS_PER_MINUTE,
            "prepared_sha256": result.prepared_sha256,
            "document_sha256": hashlib.sha256(document_bytes).hexdigest(),
            "story_sha256": hashlib.sha256(story_bytes).hexdigest(),
            "rejection_sha256": hashlib.sha256(rejection_bytes).hexdigest(),
        }
        (temporary / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, output_path)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise



def _summary(result: PreparationResult) -> str:
    return json.dumps({
        "snapshot_id": result.snapshot_id,
        "document_count": len(result.documents), "story_count": len(result.stories),
        "multi_source_story_count": sum(
                len({item.source_id for item in value.story.source_items}) > 1
                for value in result.stories
            ),
        "rejection_count": len(result.rejections),
        "rejection_counts": dict(sorted(Counter(value["reason"] for value in result.rejections).items())),
        "needs_review_count": result.needs_review_count,
        "selector_ready_story_count": sum(value.selector_ready for value in result.stories),
        "standard_treatment_eligible_document_count": sum(
            value.standard_treatment_eligible for value in result.documents
        ),
        "publication_length_counts": dict(sorted(Counter(
            value.publication_length_class for value in result.documents
        ).items())),
        "prepared_sha256": result.prepared_sha256,
    }, ensure_ascii=False, indent=2, sort_keys=True)



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare reviewed stories from the frozen Phase 2B snapshot")
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--annotations", type=Path, default=Path("config/phase-2b-annotations.toml"))
    parser.add_argument("--events", type=Path, default=Path("config/phase-2b-events.toml"))
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args(argv)
    try:
        print(_summary(prepare_snapshot(
            arguments.snapshot, arguments.annotations, arguments.events, arguments.output
        )))
        return 0
    except (OSError, SnapshotError, PreparationError, ValueError) as error:
        print(f"preparation failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
