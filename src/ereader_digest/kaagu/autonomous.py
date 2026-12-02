"""Automatic no-Kagi, no-LLM morning acquisition and publication path."""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, time
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from ..config import load_reader_profile
from ..discovery import (
    Budgets, Signal, capture as capture_discovery, compile_plan, normalize_snapshot,
)
from ..epub import build_epub
from ..models import Item, PresentationOption, PublicationConfig, Story, StoryContentBlock, StoryCorpus, StoryProvenance
from .adapter import canonical_source_url
from .composition import compose_corpus, rendered_story_cost, rendered_story_word_count
from .publication_history import read_history, save_history
from .supplemental import (
    DEFAULT_CONFIG as DEFAULT_SUPPLEMENTAL_CONFIG,
    PROVIDERS as SUPPLEMENTAL_PROVIDERS,
    capture_standalone_supplemental_snapshot,
    load_supplemental_snapshot,
)

SNAPSHOT_SCHEMA = 1
# The host local clock is configured to Europe/Brussels, which shares Kosovo's civil time.
LOCAL_TIMEZONE = datetime.now().astimezone().tzinfo or UTC
KNOWN_PROVIDERS = frozenset({"openalex", "arxiv", "github", "rss", *SUPPLEMENTAL_PROVIDERS})
_DOI = re.compile(r"10\.\d{4,9}/[^\s<>\"']+", re.I)


@dataclass(frozen=True, slots=True)
class SourceCorpus:
    """Normalized provider-neutral stories from one immutable acquisition snapshot."""

    batch_id: str
    created_at: datetime
    categories: tuple[tuple[str, str], ...]
    stories: tuple[Story, ...]
    snapshot_path: Path
    # Private feed/API evidence is never passed to the EPUB renderer or serialized.
    assessment_stories: tuple[Story, ...] = field(default=(), repr=False)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(_json_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _date_display(value: str | None, precision: str) -> str | None:
    if not value or precision == "unknown":
        return None
    if precision == "year":
        return value[:4]
    if precision == "month":
        try:
            return datetime.strptime(value, "%Y-%m").strftime("%B %Y")
        except ValueError:
            return None
    parsed = _timestamp(value)
    return f"{parsed.day} {parsed.strftime('%B %Y')}" if parsed else None


def _is_cc_by_4(metadata: dict[str, str]) -> bool:
    identity = metadata.get("license_identity", "").casefold()
    url = metadata.get("license_url", "").casefold()
    if "creativecommons.org/licenses/by/4.0" in url:
        return True
    return bool(re.search(r"\b(?:creative commons attribution|cc by) 4\.0\b", identity)) \
        and not re.search(r"\b(?:nc|nd|sa)\b", identity)


def source_text_is_reusable(provider: str, metadata: dict[str, str]) -> bool:
    """Return true only for explicit public metadata/record reuse permissions."""
    provider = provider.casefold()
    if provider == "arxiv":
        # arXiv API terms classify title, abstract, authors and identifiers as CC0 metadata.
        return True
    if provider == "openalex":
        # OpenAlex releases the API dataset, including its abstract metadata, under CC0.
        return True
    if provider == "plos":
        return metadata.get("license_status") == "record_metadata" and _is_cc_by_4(metadata)
    if metadata.get("license_status") == "record_metadata":
        return _is_cc_by_4(metadata)
    return False


def _signal_provider(signal: Signal) -> str:
    source = signal.source.casefold()
    if "arxiv" in source:
        return "arxiv"
    if "openalex" in source:
        return "openalex"
    if "github" in source or signal.kind == "release notes":
        return "github"
    return "rss"


def story_from_signal(signal: Signal, captured_at: datetime) -> Story:
    """Convert discovery evidence to the shared Story model without unsafe text reuse."""
    provider = _signal_provider(signal)
    url = canonical_source_url(signal.url)
    if not url or not signal.identity or not signal.title.strip():
        raise ValueError("discovery signal needs a stable identity, title and HTTP source URL")
    date_precision = signal.date_precision
    published_at = (_timestamp(signal.published)
                    if date_precision in {"day", "second"} else None)
    publication_date_display = _date_display(signal.published, date_precision)
    provider_key = hashlib.sha256(f"{provider}\n{signal.identity}".encode()).hexdigest()
    item = Item(
        key=f"{provider}:{provider_key}", source_id=provider,
        source_name=signal.publisher_name or signal.source, source_priority=0,
        source_item_id=signal.identity, canonical_url=url, title=signal.title.strip(),
        author=signal.author, published_at=published_at, first_seen_at=captured_at,
        body_xhtml="", has_full_feed_content=False, estimated_reading_minutes=1,
        section=signal.topic, publication_date_display=publication_date_display,
    )
    metadata = {
        "date_precision": date_precision,
        "publication_date_raw": signal.published or "",
        "publication_date_display": publication_date_display or "",
        "record_type": signal.kind,
        "license_identity": "CC0 1.0" if provider in {"arxiv", "openalex"} else "",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/"
        if provider in {"arxiv", "openalex"} else "",
        "license_status": "provider_metadata_terms" if provider in {"arxiv", "openalex"}
        else "not_established",
        "reuse_allowed": "true" if source_text_is_reusable(provider, {}) else "false",
    }
    if match := _DOI.search(signal.identity):
        metadata["doi"] = match.group(0).rstrip(".,;:").casefold()
    visible = (StoryContentBlock("summary", signal.text.strip()),) \
        if signal.text.strip() and source_text_is_reusable(provider, metadata) else ()
    digest = hashlib.sha256(f"{provider}\n{signal.identity}".encode()).hexdigest()
    provenance = StoryProvenance(
        source_system=provider, record_id=signal.identity, group_id=signal.topic,
        group_label=signal.topic.replace("_", " ").title(), provider_url=url,
        captured_at=captured_at, record_type=signal.kind,
        record_metadata=tuple(sorted((key, value) for key, value in metadata.items() if value)),
    )
    return Story(
        id=f"agu:{provider}:{digest}", title=signal.title.strip(), source_items=(item,),
        topics=(signal.topic,), locations=(signal.topic,) if signal.local else (),
        scope="local" if signal.local else "global", public_importance=1,
        confidence=2 if visible else 1,
        options=(PresentationOption("standard", 1),), content_blocks=visible,
        provenance=(provenance,),
    )


def _assessment_permitted(provider: str, metadata: dict[str, str]) -> bool:
    # Only the existing public discovery interfaces, never linked article enrichment.
    if metadata.get("assessment_permission") not in {None, "public_discovery_record"}:
        return False
    return provider in KNOWN_PROVIDERS


def _assessment_provenance(story: Story, *, allowed: bool) -> Story:
    return replace(story, provenance=tuple(replace(row, record_metadata=tuple(sorted({
        **dict(row.record_metadata),
        "assessment_permission": dict(row.record_metadata).get(
            "assessment_permission", "public_discovery_record" if allowed else "not_established"),
        "assessment_basis": "local assessment of supplied feed/API discovery metadata" if allowed else "",
    }.items()))) for row in story.provenance))


def _licensed_direct_story(story: Story) -> Story:
    provider = story.provenance[0].source_system if story.provenance else "unknown"
    metadata = dict(story.provenance[0].record_metadata) if story.provenance else {}
    if (_assessment_permitted(provider, metadata)
            and source_text_is_reusable(provider, metadata)):
        return story
    return replace(story, content_blocks=(), image_candidates=())


def _doi(story: Story) -> str | None:
    for provenance in story.provenance:
        for key, value in provenance.record_metadata:
            if key.casefold() == "doi" and (match := _DOI.search(value)):
                return match.group(0).rstrip(".,;:").casefold()
    for item in story.source_items:
        if item.canonical_url and "doi.org/" in item.canonical_url.casefold():
            return item.canonical_url.rsplit("/", 1)[-1].casefold()
    return None


def _merge_exact_publications(stories: tuple[Story, ...]) -> tuple[Story, ...]:
    groups: dict[tuple[str, str], list[Story]] = {}
    for story in stories:
        doi = _doi(story)
        identity = ("doi", doi) if doi else next(
            (("url", item.canonical_url) for item in story.source_items if item.canonical_url),
            ("story", story.id),
        )
        groups.setdefault(identity, []).append(story)
    result = []
    for identity, group in sorted(groups.items()):
        chosen = min(group, key=lambda story: (
            -len(story.content_blocks),
            story.provenance[0].source_system if story.provenance else "unknown",
            story.id,
        ))
        sources = tuple(sorted(
            {item.key: item for story in group for item in story.source_items}.values(),
            key=lambda item: (item.source_id, item.canonical_url or "", item.key),
        ))
        provenance = tuple(sorted(
            { (row.source_system, row.record_id): row for story in group for row in story.provenance }.values(),
            key=lambda row: (row.source_system, row.record_id or ""),
        ))
        topics = tuple(sorted({topic for story in group for topic in story.topics}))
        result.append(replace(chosen, source_items=sources, provenance=provenance, topics=topics))
    return tuple(result)


def capture_autonomous_snapshot(
    profile, destination: Path, *, end: datetime | None = None, hours: int = 168,
    supplemental_config: Path = DEFAULT_SUPPLEMENTAL_CONFIG,
    request_delay: float = 3.0,
) -> Path:
    """Capture a new no-Kagi snapshot; destinations are immutable once created."""
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(f"snapshot destination already exists: {destination}")
    staging = destination.with_name(destination.name + ".tmp")
    if staging.exists():
        raise FileExistsError(f"snapshot staging path already exists: {staging}")
    captured_at = datetime.now(UTC)
    end = end or captured_at
    if end.tzinfo is None:
        raise ValueError("snapshot end must be timezone-aware")
    enabled = set(profile.enabled_providers) or KNOWN_PROVIDERS
    unknown = enabled - KNOWN_PROVIDERS
    if unknown:
        raise ValueError("unknown enabled provider(s): " + ", ".join(sorted(unknown)))
    plan = compile_plan(profile, end, hours=hours, budgets=Budgets())
    staging.mkdir(parents=True)
    try:
        asyncio.run(capture_discovery(plan, staging / "discovery.json", enrich_pages=False))
        direct_providers = tuple(provider for provider in SUPPLEMENTAL_PROVIDERS if provider in enabled)
        if direct_providers:
            capture_standalone_supplemental_snapshot(
                staging / "supplemental", config_path=supplemental_config,
                captured_at=captured_at, request_delay=request_delay, providers=direct_providers,
            )
        discovery_path = staging / "discovery.json"
        direct_manifest = staging / "supplemental" / "manifest.json"
        manifest = {
            "schema": SNAPSHOT_SCHEMA, "kind": "agu-autonomous-corpus",
            "created_at": captured_at.isoformat(), "end": end.astimezone(UTC).isoformat(),
            "hours": hours, "configured_providers": sorted(enabled),
            "discovery_file": "discovery.json",
            "discovery_sha256": _sha256(discovery_path.read_bytes()),
            "supplemental_file": "supplemental/manifest.json" if direct_providers else None,
            "supplemental_sha256": _sha256(direct_manifest.read_bytes()) if direct_providers else None,
            "supplemental_providers": list(direct_providers),
        }
        (staging / "manifest.json").write_bytes(_json_bytes(manifest))
        staging.rename(destination)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging)
        raise
    return destination


def load_autonomous_snapshot(path: Path) -> tuple[SourceCorpus, dict[str, object]]:
    root = Path(path)
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != SNAPSHOT_SCHEMA or manifest.get("kind") != "agu-autonomous-corpus":
        raise ValueError("unsupported autonomous snapshot")
    discovery_path = root / str(manifest.get("discovery_file", ""))
    if discovery_path.parent != root or _sha256(discovery_path.read_bytes()) != manifest.get("discovery_sha256"):
        raise ValueError("autonomous discovery snapshot checksum mismatch")
    discovery = json.loads(discovery_path.read_text(encoding="utf-8"))
    signals = normalize_snapshot(discovery)
    captured_at = _timestamp(discovery.get("captured_at")) or _timestamp(manifest.get("created_at"))
    if captured_at is None:
        raise ValueError("autonomous snapshot has no valid capture timestamp")
    end = _timestamp(manifest.get("end")) or captured_at
    stories = []
    assessment_stories = []
    for signal in signals:
        if _timestamp(signal.published) and _timestamp(signal.published) > end:
            continue
        story = story_from_signal(signal, captured_at)
        provider = story.provenance[0].source_system
        allowed = not signal.enriched and _assessment_permitted(provider, {})
        story = _assessment_provenance(story, allowed=allowed)
        if not allowed:
            story = replace(story, content_blocks=(), image_candidates=())
        stories.append(story)
        if allowed and signal.text.strip() and not story.content_blocks:
            assessment_stories.append(replace(story, content_blocks=(
                StoryContentBlock("summary", signal.text.strip()),
            )))
    supplemental: dict[str, object] = {"providers": {}, "stories": []}
    if manifest.get("supplemental_file"):
        direct_manifest = root / "supplemental" / "manifest.json"
        if _sha256(direct_manifest.read_bytes()) != manifest.get("supplemental_sha256"):
            raise ValueError("autonomous supplemental manifest checksum mismatch")
        direct = load_supplemental_snapshot(direct_manifest.parent)
        for original in direct.stories:
            if original.source_items[0].published_at and original.source_items[0].published_at > end:
                continue
            provider = original.provenance[0].source_system
            allowed = _assessment_permitted(provider, dict(original.provenance[0].record_metadata))
            original = _assessment_provenance(original, allowed=allowed)
            visible = _licensed_direct_story(original)
            stories.append(visible)
            if allowed and original.content_blocks != visible.content_blocks:
                assessment_stories.append(original)
        supplemental = direct.diagnostics
    merged = _merge_exact_publications(tuple(stories))
    categories = tuple(sorted({
        (provenance.group_id or provenance.source_system,
         provenance.group_label or provenance.source_system)
        for story in merged for provenance in story.provenance
    }))
    capture_id = "sha256:" + _sha256(manifest_path.read_bytes())
    assessment_by_id = {story.id: story for story in assessment_stories}
    corpus = SourceCorpus(capture_id, captured_at, categories, merged, root,
                          tuple(assessment_by_id[story.id] for story in merged
                                if story.id in assessment_by_id and not story.content_blocks))
    request_rows = discovery.get("observations", [])
    response_counts = Counter()
    request_health = []
    for observation in request_rows:
        request = observation.get("request", {})
        provider = request.get("backend", "unknown")
        response_counts[provider] += int(observation.get("normalized_count", 0) or 0)
        request_health.append({
            "provider": provider, "source": request.get("source"), "topic": request.get("topic"),
            "status": observation.get("status"), "error": observation.get("error"),
            "response_records": observation.get("normalized_count", 0),
        })
    normalized_counts = Counter(
        provenance.source_system for story in merged for provenance in story.provenance
    )
    diagnostics = {
        "snapshot_path": str(root.resolve()), "capture_id": capture_id,
        "captured_at": captured_at.isoformat(), "end": end.isoformat(),
        "strict_no_kagi": True, "llm_inference": False,
        "configured_providers": manifest.get("configured_providers", []),
        "discovery_requests": request_health,
        "response_record_counts": dict(response_counts),
        "normalized_counts": dict(normalized_counts),
        "supplemental": supplemental,
        "candidate_count": len(merged),
    }
    return corpus, diagnostics


def run_morning(
    profile_path: Path, output: Path, history_path: Path, snapshot_path: Path, *,
    replay: bool = False, review: bool = False, end: datetime | None = None,
    supplemental_config: Path = DEFAULT_SUPPLEMENTAL_CONFIG,
) -> dict[str, object]:
    profile_path, output = Path(profile_path), Path(output)
    if output.exists():
        raise FileExistsError(f"publication already exists: {output}")
    profile = load_reader_profile(profile_path)
    history = read_history(history_path)
    if replay:
        corpus, acquisition = load_autonomous_snapshot(snapshot_path)
    else:
        capture_autonomous_snapshot(
            profile, snapshot_path, end=end, supplemental_config=supplemental_config,
        )
        corpus, acquisition = load_autonomous_snapshot(snapshot_path)
    generated_at = corpus.created_at
    issue_date = (end or generated_at).astimezone(LOCAL_TIMEZONE).date()
    result = compose_corpus(
        corpus, profile, profile_path.stem, history, now=generated_at,
        publication_date=issue_date,
    )
    # Native discovery has no reliable semantic grouping label; keep one calm sequence.
    plan = tuple(replace(item, section="Curiosities") for item in result.plan)
    edition = replace(
        result.edition,
        items=tuple(replace(item, section="Curiosities") for item in result.edition.items),
    )
    result = replace(result, edition=edition, plan=plan)
    language = profile.languages[0] if profile.languages else "en"
    title = "agu — Autonomous Curiosity Review" if review else "agu — Autonomous Morning Edition"
    publication = PublicationConfig(
        title=title,
        language=language, timezone="Europe/Belgrade", hours=168, max_items=100,
        output_dir=output.parent.resolve(), database=output.parent / ".unused.sqlite3",
        concurrency=1, connect_timeout_seconds=5, read_timeout_seconds=30,
        max_response_bytes=10_000_000, title_page_title=title,
    )
    build_epub(result.edition, publication, output)
    if not review and not replay:
        save_history(Path(history_path), {**history, **result.history}, expected=history)

    by_story = {row["story_id"]: row for row in result.decisions}
    bundle_by_component = {
        component_id: row for row in result.decisions if row.get("is_editorial_bundle")
        for component_id in row.get("component_story_ids", ())
    }
    candidates_by_provider: dict[str, dict[str, int]] = {}
    for story in corpus.stories:
        decision = bundle_by_component.get(story.id, by_story[story.id])
        for provider in decision["providers"]:
            counts = candidates_by_provider.setdefault(provider, {"normalized": 0, "profile_passed": 0, "selected": 0})
            counts["normalized"] += 1
            counts["profile_passed"] += int(bool(decision["profile_gate_passed"]))
            counts["selected"] += int(bool(decision["selected"]))
    rights_counts = Counter(
        "licensed_source_text" if story.content_blocks else "metadata_only"
        for story in corpus.stories
    )
    selection = []
    for item, plan_item in zip(edition.items, result.plan, strict=True):
        story = plan_item.story
        decision = bundle_by_component.get(story.id, by_story[story.id])
        selection.append({
            "title": story.title, "story_id": story.id,
            "providers": decision["providers"],
            "published_at": story.source_items[0].published_at.isoformat()
            if story.source_items[0].published_at else None,
            "source_url": item.canonical_url,
            "reading_seconds": plan_item.estimated_reading_seconds,
            "visible_word_count": rendered_story_word_count(story),
            "profile_fit": decision["profile_fit_score"],
            "information_value": decision["editorial_information_value"],
            "continuity": decision["continuity"],
            "selection_reason": decision["selection_reason"],
        })
    diagnostics = {
        **acquisition,
        "profile": profile_path.stem,
        "profile_sha256": _sha256(profile_path.read_bytes()),
        "edition_date": issue_date.isoformat(),
        "edition_title": publication.title,
        "epub_path": str(output.resolve()),
        "reading_seconds": result.used_seconds,
        "hard_maximum_seconds": result.maximum_seconds,
        "candidate_count": len(corpus.stories),
        "profile_gate_count": sum(bool(row["profile_gate_passed"]) for row in result.decisions),
        "candidate_counts_by_provider": candidates_by_provider,
        "content_rights_counts": dict(rights_counts),
        "selected_stories": selection,
        "decisions": list(result.decisions),
        "history_path": str(Path(history_path).resolve()),
        "history_written": bool(not review and not replay),
        "review_only": review or replay,
        "kagi_used": False,
        "llm_inference_used": False,
    }
    diagnostics_path = output.parent / "diagnostics.json"
    _atomic_json(diagnostics_path, diagnostics)
    selection_path = output.parent / "selection.json"
    _atomic_json(selection_path, {
        "edition_date": issue_date.isoformat(), "reading_seconds": result.used_seconds,
        "selected_stories": selection,
        "excluded_candidates": [
            {"title": row["title"], "providers": row["providers"],
             "reason": row["selection_reason"], "status": row["status"]}
            for row in result.decisions if not row["selected"]
        ],
    })
    run_manifest = {
        "mode": "strict_no_kagi_no_llm", "created_at": generated_at.isoformat(),
        "profile": profile_path.stem, "profile_sha256": diagnostics["profile_sha256"],
        "edition_date": issue_date.isoformat(),
        "configured_providers": acquisition.get("configured_providers", []),
        "target_reading_minutes": profile.target_reading_minutes,
        "maximum_reading_minutes": profile.maximum_reading_minutes or profile.target_reading_minutes,
        "review_only": diagnostics["review_only"],
        "snapshot_path": str(Path(snapshot_path).resolve()),
        "snapshot_sha256": _sha256((Path(snapshot_path) / "manifest.json").read_bytes()),
        "history_path": str(Path(history_path).resolve()),
        "history_written": diagnostics["history_written"],
        "epub_path": str(output.resolve()),
    }
    _atomic_json(output.parent / "run-manifest.json", run_manifest)
    return diagnostics


def _parse_end(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError("--as-of must be an ISO date or timezone-aware datetime") from error
    if isinstance(parsed, datetime):
        if parsed.tzinfo is None:
            if len(value.strip()) == 10:
                parsed = datetime.combine(parsed.date(), time.max, tzinfo=LOCAL_TIMEZONE)
            else:
                raise argparse.ArgumentTypeError("--as-of datetime must include a timezone")
        return parsed.astimezone(UTC)
    return None


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if not arguments or arguments[0] != "morning":
        from ..cli import main as legacy_main
        return legacy_main(arguments)
    parser = argparse.ArgumentParser(prog="agu morning", description="discover, select and publish without Kagi or an LLM")
    arguments = arguments[1:]
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--as-of", type=_parse_end)
    parser.add_argument("--replay", action="store_true", help="rebuild from an existing snapshot offline")
    parser.add_argument("--review", action="store_true", help="mark the issue as review; never advance history")
    try:
        args = parser.parse_args(arguments)
        today = datetime.now(LOCAL_TIMEZONE).date()
        output = args.output or Path("output/agu") / args.profile.stem / today.isoformat() / "agu.epub"
        snapshot = args.snapshot or output.parent / "snapshot"
        history = args.history or (
            output.parent / "history-input.json" if args.review or args.replay
            else Path("output/agu/profiles") / args.profile.stem / "history.json"
        )
        report = run_morning(
            args.profile, output, history, snapshot,
            replay=args.replay, review=args.review, end=args.as_of,
        )
        print(json.dumps({key: report[key] for key in (
            "epub_path", "edition_date", "reading_seconds", "candidate_count",
            "candidate_counts_by_provider", "history_path", "history_written",
        )}, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"agu morning failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
