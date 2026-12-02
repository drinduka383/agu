"""Command line entry point for Ka’agu builds and offline replays."""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import UTC, datetime
import hashlib
import html
import json
from pathlib import Path
import re
import sys

import httpx

from ..config import load_reader_profile
from ..epub import build_epub
from .adapter import (
    capture_selected_images,
    capture_snapshot,
    image_cache_diagnostic,
    stories_needing_images,
)
from .composition import (
    block_selection_basis,
    compose_corpus,
    contextual_selection,
    incomplete_blocks,
    lead_blocks,
    reader_visible_story_content,
    render_story_xhtml,
    rendered_story_cost,
    rendered_story_word_count,
    representative_sources,
    story_presentation_type,
)
from .supplemental import DEFAULT_CONFIG as DEFAULT_SUPPLEMENTAL_CONFIG
from .supplemental import PROVIDERS as SUPPLEMENTAL_PROVIDERS
from .supplemental import capture_supplemental_snapshot, load_combined_snapshot
from ..models import PublicationConfig
from .publication_history import history_warning, read_history, register_publication


def _read_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return value


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(path)


def _publication(profile, output: Path, language: str) -> PublicationConfig:
    return PublicationConfig(
        title="Ka’agu", language=language, timezone="UTC", hours=24,
        max_items=100, output_dir=output.parent.resolve(),
        database=output.parent / ".kaagu-unused.sqlite3", concurrency=1,
        connect_timeout_seconds=5, read_timeout_seconds=30, max_response_bytes=10_000_000,
        title_page_title="ka'agu",
    )


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _collection_health(acquisition: dict[str, object]) -> dict[str, object]:
    stats = acquisition.get("providers", {})
    configured = acquisition.get("configured_providers")
    configured_providers = (
        [provider for provider in configured if provider in SUPPLEMENTAL_PROVIDERS]
        if isinstance(configured, list) else list(SUPPLEMENTAL_PROVIDERS)
    )
    if not isinstance(stats, dict) or not stats:
        return {
            "mode": "kagi_only",
            "status": "degraded",
            "kagi": "captured",
            "providers": {},
            "missing_providers": configured_providers,
            "warnings": ["supplemental provider capture is missing; this is a Kagi-only run"],
        }
    providers = {}
    missing = []
    warnings = []
    for provider in configured_providers:
        counts = stats.get(provider)
        if not isinstance(counts, dict):
            missing.append(provider)
            warnings.append(f"{provider} capture diagnostics are missing")
            continue
        failures = int(counts.get("failed_requests", 0) or 0)
        records = int(counts.get("raw_records", 0) or 0)
        status = "failed" if failures else "empty" if records == 0 else "ok"
        if status == "failed":
            warnings.append(f"{provider} had {failures} failed request(s)")
        elif status == "empty":
            warnings.append(f"{provider} returned no records")
        providers[provider] = {
            "status": status,
            "requests": int(counts.get("requests", 0) or 0),
            "raw_records": records,
            "records_after_provider_dedupe": int(counts.get("records_after_provider_dedupe", 0) or 0),
            "failed_requests": failures,
            "request_errors": list(counts.get("request_errors", [])),
        }
    degraded = bool(missing or any(value["status"] == "failed" for value in providers.values()))
    status = ("degraded" if degraded else "complete_with_empty_providers"
              if any(value["status"] == "empty" for value in providers.values()) else "complete")
    return {
        "mode": "combined",
        "status": status,
        "kagi": "captured",
        "providers": providers,
        "missing_providers": missing,
        "warnings": warnings,
    }


def _replay_timestamp(corpus, acquisition: dict[str, object]) -> tuple[datetime, str]:
    candidates = [
        ("supplemental_capture", _parse_time(acquisition.get("captured_at"))),
        ("kagi_capture", _parse_time(acquisition.get("kagi_captured_at"))),
    ]
    available = [(name, value) for name, value in candidates if value is not None]
    if available:
        name, value = max(available, key=lambda row: row[1])
        return value, name
    return corpus.created_at, "kagi_batch_timestamp_fallback"


def _freshness(corpus, acquisition: dict[str, object], generated_at: datetime,
               date_basis: str, *, live: bool) -> dict[str, object]:
    return {
        "edition_date": generated_at.date().isoformat(),
        "generation_mode": "live_build" if live else "offline_replay",
        "generated_at": generated_at.astimezone(UTC).isoformat() if live else None,
        "edition_metadata_timestamp": generated_at.astimezone(UTC).isoformat(),
        "publication_timezone": "UTC",
        "edition_date_basis": date_basis,
        "kagi_batch_id": acquisition.get("kagi_batch_id", corpus.batch_id),
        "kagi_batch_created_at": acquisition.get("kagi_batch_created_at", corpus.created_at.isoformat()),
        "kagi_captured_at": acquisition.get("kagi_captured_at"),
        "supplemental_captured_at": acquisition.get("captured_at"),
    }


def _render(
    snapshot_path: Path, profile_path: Path, output: Path, *,
    history_input: Path | None, history_output: Path | None, write_history: bool,
    capture_images: bool = False, only_story_ids: set[str] | None = None,
) -> dict:
    profile = load_reader_profile(profile_path)
    corpus, acquisition = load_combined_snapshot(snapshot_path)
    if only_story_ids is not None:
        corpus = replace(corpus, stories=tuple(s for s in corpus.stories if s.id in only_story_ids))
    saved_history = snapshot_path / "history-input.json"
    history = read_history(history_input or saved_history)
    if write_history and history_output and read_history(history_output) != history:
        raise ValueError("history changed since capture; refusing publication")
    replay_time, replay_basis = _replay_timestamp(corpus, acquisition)
    composition_time = datetime.now(UTC) if write_history else replay_time
    seen_pending: set[tuple[str, ...]] = set()
    max_passes = max(2, len(corpus.stories) + 2)
    for _ in range(max_passes):
        # Replay uses the latest recorded capture time; live builds freeze one UTC build clock.
        result = compose_corpus(corpus, profile, profile_path.stem, history, now=composition_time)
        if not capture_images:
            break
        selected = [item.story for item in result.plan]
        pending = stories_needing_images(snapshot_path, selected)
        pending_key = tuple(story.id for story in pending)
        if not pending or pending_key in seen_pending:
            break
        seen_pending.add(pending_key)
        capture_selected_images(snapshot_path, pending)
        corpus, acquisition = load_combined_snapshot(snapshot_path)
        if only_story_ids is not None:
            corpus = replace(corpus, stories=tuple(s for s in corpus.stories if s.id in only_story_ids))
    language = (profile.languages[0] if profile.languages else "en")
    publication = _publication(profile, output, language)
    build_epub(result.edition, publication, output)
    freshness = _freshness(
        corpus, acquisition, result.edition.generated_at,
        "build_time_utc" if write_history else replay_basis,
        live=write_history,
    )
    collection_health = _collection_health(acquisition)

    def plain(value: str) -> str:
        return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value)).split())

    story_reports = []
    decision_by_id = {row["story_id"]: row for row in result.decisions}
    bundle_by_component = {
        component_id: row for row in result.decisions if row.get("is_editorial_bundle")
        for component_id in row["component_story_ids"]
    }
    for plan_item, item in zip(result.plan, result.edition.items, strict=True):
        story = plan_item.story
        decision = bundle_by_component.get(story.id, decision_by_id[story.id])
        policy_support, selection_reason = contextual_selection(story)
        factual_repetition_suppressed: list[dict[str, str]] = []
        summary_blocks, support_blocks = reader_visible_story_content(
            story, suppressed=factual_repetition_suppressed,
        )
        summaries = list(summary_blocks)
        support = list(support_blocks)
        original_summaries = [block for block in story.content_blocks if block.kind == "summary"]
        incomplete = incomplete_blocks(story)
        body = render_story_xhtml(story)
        sources_match = re.search(r'<p class="sources">(.*?)</p>', body)
        visible_blocks = (*summaries, *support)
        reps = representative_sources(story, visible_blocks)
        shown_image = item.image
        visible_words = rendered_story_word_count(story)
        removed_words = sum(len(re.findall(r"\b[\w'-]+\b", row["text"]))
                            for row in factual_repetition_suppressed)
        story_reports.append({
            "title": story.title,
            "navigation_title": item.navigation_title or story.title,
            "story_id": story.id,
            "editorial_bundle_id": decision.get("editorial_bundle_id"),
            "constituent_story_ids": list(story.constituent_story_ids) or [story.id],
            "constituent_story_titles": decision.get("component_story_titles", [story.title]),
            "provider": decision["provider"],
            "providers": decision["providers"],
            "provider_rank": decision["provider_rank"],
            "record_type": decision["record_type"],
            "provider_metadata": decision["provider_metadata"],
            "provider_records": decision["provider_records"],
            "provider_url": decision["provider_url"],
            "source_url": item.canonical_url,
            "read_original_url": item.canonical_url,
            "publication_date_display": item.publication_date_display,
            "category": plan_item.section,
            "reading_seconds": plan_item.estimated_reading_seconds,
            "visible_word_count": rendered_story_word_count(story),
            "presentation_type": story_presentation_type(story),
            "lead_word_count": len(re.findall(r"\b[\w'-]+\b", " ".join(b.text for b in summaries))),
            "lead_paragraph_count": len(summaries),
            "profile_relevance": decision["profile_relevance"],
            "summary_retained": [block.text for block in summaries],
            "summary_sections": [
                {"heading": block.heading, "text": block.text} for block in summaries
            ],
            "summary_source_block_count": len(original_summaries),
            "summary_source_blocks_not_rendered_verbatim": [
                block.text for block in original_summaries
                if " ".join(block.text.split()) not in " ".join(
                    value.text for value in summaries
                )
            ],
            "supporting_blocks_selected": [
                {"kind": block.kind, "heading": block.heading,
                 "display_date": block.display_date, "iso_date": block.iso_date,
                 "text": block.text, "selection_basis": block_selection_basis(block)}
                for block in support
            ],
            "supporting_blocks_omitted": [
                {"kind": block.kind, "heading": block.heading, "text": block.text}
                for block in story.content_blocks
                if block.kind != "summary" and block not in support
            ],
            "supporting_blocks_considered": [
                {"kind": block.kind, "heading": block.heading,
                 "display_date": block.display_date, "text": block.text}
                for block in policy_support
            ],
            "factual_novelty": {
                "suppressed_repeated_claims": factual_repetition_suppressed,
                "suppressed_claim_count": len(factual_repetition_suppressed),
                "visible_words_after": visible_words,
                "visible_words_before_dedup_estimate": visible_words + removed_words,
            },
            "editorial_information_value": decision["editorial_information_value"],
            "selection_reason": selection_reason,
            "upstream_blocks_with_dangling_endings": [
                {"kind": block.kind, "heading": block.heading, "text": block.text}
                for block in incomplete
            ],
            "reader_visible_ends_are_complete": not any(
                re.search(r"(?:—|–|-|:|;|…|\.{2,})\s*$", block.text)
                for block in (*summaries, *support)
            ),
            "visible_headings": [html.unescape(value) for value in
                                 re.findall(r"<h3\b[^>]*>(.*?)</h3>", body)],
            "inline_citation_glyphs_removed": "↗" not in body,
            "image": {
                "displayed": bool(shown_image and shown_image.data),
                "candidate_available": bool(story.image_candidates),
                "candidate_provenance": [image.provenance_type for image in story.image_candidates],
                "caption": shown_image.caption if shown_image and shown_image.data else "",
                "credit": shown_image.credit if shown_image and shown_image.data else "",
                "source_url": shown_image.source_url if shown_image and shown_image.data else None,
                "provenance_type": shown_image.provenance_type if shown_image and shown_image.data else None,
                "source_page_url": shown_image.source_page_url if shown_image and shown_image.data else None,
                "cache": image_cache_diagnostic(snapshot_path, story),
            },
            "representative_sources": [
                {"name": item.source_name, "url": item.canonical_url, "reason": reason}
                for item, reason in reps
            ],
            "source_line": plain(sources_match.group(1)) if sources_match else None,
            "internal_source_count": len(story.source_items),
            "internal_block_count": len(story.content_blocks),
        })

    snapshot_manifest = snapshot_path / "manifest.json"
    raw_manifest = json.loads(snapshot_manifest.read_text(encoding="utf-8"))
    decisions = list(result.decisions)
    eligible_statuses = {"selected", "over_maximum", "after_target", "eligible", "bundled_component"}
    base_decisions = [row for row in decisions if not row.get("is_editorial_bundle")]
    profile_passed = [row for row in base_decisions if row["profile_gate_passed"]]

    def candidate_report(row: dict) -> dict:
        return {
            "rank": row["personalized_rank"],
            "personalized_rank": row["personalized_rank"],
            "provider": row["provider"],
            "providers": row["providers"],
            "provider_rank": row["provider_rank"],
            "provider_url": row["provider_url"],
            "record_type": row["record_type"],
            "provider_metadata": row["provider_metadata"],
            "provider_records": row["provider_records"],
            "is_editorial_bundle": row.get("is_editorial_bundle", False),
            "editorial_bundle_id": row.get("editorial_bundle_id"),
            "component_story_ids": row.get("component_story_ids", []),
            "component_story_titles": row.get("component_story_titles", []),
            "component_status": row.get("component_status", []),
            "bundle_evidence": row.get("bundle_evidence"),
            "original_kagi_rank": row["original_kagi_rank"],
            "title": row["title"], "categories": row["categories"],
            "reading_seconds": row["reading_seconds"], "status": row["status"],
            "selected": row["selected"],
            "matched_profile_interests": row["matched_profile_interests"],
            "matched_specific_interests": row["matched_specific_interests"],
            "matched_broad_interests": row["matched_broad_interests"],
            "relevant_evidence_terms": row["relevant_evidence_terms"],
            "profile_fit_score": row["profile_fit_score"],
            "editorial_information_value": row["editorial_information_value"],
            "marginal_contribution": row.get("marginal_contribution"),
            "substitution_evidence": row.get("substitution_evidence"),
            "specific_interest_score": row["specific_interest_score"],
            "broad_interest_score": row["broad_interest_score"],
            "local_fit_score": row["local_fit_score"],
            "local_relevance": row["local_relevance"],
            "topical_gate_passed": row["topical_gate_passed"],
            "continuity": row["continuity"],
            "continuity_reason": row["continuity_reason"],
            "filter": row.get("filter"),
            "exclusion_override": row.get("exclusion_override"),
            "kagi_rank_prior": row["kagi_rank_prior"],
            "personalized_order_score": row["personalized_order_score"],
            "profile_fit_matches": row["profile_relevance"]["matched_interests"],
            "relevance": row["profile_relevance"]["relevance"],
            "specificity": row["specificity"],
            "profile_gate_passed": row["profile_gate_passed"],
            "reason": row.get("selection_reason"),
            "ordering_reason": row["final_order_reason"],
        }

    preserved_corpus, _ = load_combined_snapshot(snapshot_path)
    preserved_stories = preserved_corpus.stories
    image_manifest = snapshot_path / "image-cache" / "manifest.json"
    provider_acquisition = {}
    for provider, counts in acquisition.get("providers", {}).items():
        provider_rows = [row for row in base_decisions if provider in row["providers"]]
        passed = [row for row in provider_rows if row["profile_gate_passed"]]
        strongest = sorted(provider_rows, key=lambda row: (
            not row["profile_gate_passed"], -row["profile_fit_score"], row["personalized_rank"]
        ))[:5]
        noise = [row for row in provider_rows if not row["profile_gate_passed"]][:5]
        provider_acquisition[provider] = {
            **counts,
            "responses": [
                {key: response.get(key) for key in
                 ("kind", "query_id", "status", "raw_record_count", "error")}
                for response in acquisition.get("requests", [])
                if response.get("provider") == provider
            ],
            "records_passing_profile_gate": len(passed),
            "strongest_candidates": [
                {"title": row["title"], "profile_fit_score": row["profile_fit_score"],
                 "status": row["status"], "reason": row["selection_reason"]}
                for row in strongest
            ],
            "obvious_noise_observed": [
                {"title": row["title"], "reason": row["profile_relevance"]["reason"]}
                for row in noise
            ],
        }

    report = {
        "snapshot_path": str(snapshot_path.resolve()),
        "snapshot_manifest_sha256": hashlib.sha256(snapshot_manifest.read_bytes()).hexdigest(),
        "raw_response_count": len(raw_manifest.get("responses", [])),
        "image_cache_manifest": str(image_manifest.resolve()) if image_manifest.exists() else None,
        "image_cache_manifest_sha256": hashlib.sha256(image_manifest.read_bytes()).hexdigest()
        if image_manifest.exists() else None,
        "epub_path": str(output.resolve()),
        "batch_id": corpus.batch_id,
        "profile": profile_path.stem,
        "target_seconds": profile.target_reading_minutes * 60,
        "maximum_seconds": result.maximum_seconds,
        "used_seconds": result.used_seconds,
        "used_time": f"{result.used_seconds // 60}m {result.used_seconds % 60}s",
        "freshness": freshness,
        "collection_health": collection_health,
        "total_stories_considered": len(corpus.stories),
        "eligible_stories_considered": sum(row["status"] in eligible_statuses for row in base_decisions),
        "profile_gate_passed_count": len(profile_passed),
        "provider_story_counts": {
            provider: sum(provider in row["providers"] for row in base_decisions)
            for provider in dict.fromkeys(provider for row in base_decisions for provider in row["providers"])
        },
        "provider_acquisition": provider_acquisition,
        "probable_cross_provider_duplicates": acquisition.get("probable_cross_provider_duplicates", []),
        "ranked_candidate_order": [candidate_report(row) for row in decisions],
        "top_25_personalized_candidates": [candidate_report(row) for row in decisions[:25]],
        "ranked_eligible_candidates": [candidate_report(row) for row in decisions
                                       if row["profile_gate_passed"]
                                       and not row.get("editorial_bundle_component")],
        "strongest_profile_rejections": [
            {"rank": row["personalized_rank"], "original_kagi_rank": row["original_kagi_rank"],
             "title": row["title"], "categories": row["categories"],
             "profile_fit_score": row["profile_fit_score"],
             "matched_profile_interests": row["matched_profile_interests"],
             "relevant_evidence_terms": row["relevant_evidence_terms"],
             "specificity": row["specificity"], "decision_status": row["status"],
             "profile_fit_matches": row["profile_relevance"]["matched_interests"],
             "reason": row["profile_relevance"]["reason"]}
            for row in sorted((row for row in base_decisions if not row["profile_gate_passed"]),
                              key=lambda row: (-row["profile_relevance"]["score"],
                                               row["personalized_rank"]))[:10]
        ],
        "strong_candidates_not_selected": [
            {"rank": row.get("personalized_rank"),
             "original_kagi_rank": row.get("original_kagi_rank"),
             "title": row["title"], "categories": row.get("categories", []),
             "reading_seconds": row["reading_seconds"],
             "profile_fit_score": row["profile_fit_score"],
             "editorial_information_value": row["editorial_information_value"],
            "marginal_contribution": row.get("marginal_contribution"),
            "substitution_evidence": row.get("substitution_evidence"),
             "matched_profile_interests": row["matched_profile_interests"],
             "profile_fit_matches": row["profile_relevance"]["matched_interests"],
             "reason": row.get("selection_reason")}
            for row in sorted((row for row in decisions if row["status"] != "selected"
                               and not row.get("editorial_bundle_component")),
                              key=lambda row: row.get("personalized_rank", 0))[:5]
        ],
        "selected_stories": story_reports,
        "preserved_snapshot_content": {
            "stories": len(preserved_stories),
            "content_blocks": sum(len(story.content_blocks) for story in preserved_stories),
            "source_items": sum(len(story.source_items) for story in preserved_stories),
            "image_candidates": sum(len(story.image_candidates) for story in preserved_stories),
        },
    }
    presentation_path = output.parent / "presentation.json"
    _write_json(presentation_path, report)
    diagnostics_path = output.parent / "diagnostics.json"
    diagnostics = {
        "batch_id": corpus.batch_id,
        "snapshot_path": str(snapshot_path.resolve()),
        "edition_id": result.edition.id,
        "profile": profile_path.stem,
        "freshness": freshness,
        "collection_health": collection_health,
        "target_seconds": profile.target_reading_minutes * 60,
        "maximum_seconds": result.maximum_seconds,
        "used_seconds": result.used_seconds,
        "selected": [
            {"title": item.story.title, "story_id": item.story.id, "section": item.section,
             "seconds": item.estimated_reading_seconds,
             "editorial_bundle_id": bundle_by_component[item.story.id]["editorial_bundle_id"]
             if item.story.id in bundle_by_component else None,
             "constituent_story_ids": list(item.story.constituent_story_ids) or [item.story.id]}
            for item in result.plan
        ],
        "ranked_candidate_order": report["ranked_candidate_order"],
        "strong_candidates_not_selected": report["strong_candidates_not_selected"],
        "images": [story["image"] for story in story_reports],
        "decisions": list(result.decisions),
    }
    _write_json(diagnostics_path, diagnostics)
    if write_history and history_output:
        register_publication(output, history_output, result.edition.publication_date.isoformat(),
                             expected_history=history)
    return {
        "edition_titles": [item.title for item in result.edition.items],
        "sections": list(dict.fromkeys(item.section or item.source_name for item in result.edition.items)),
        "reading_seconds": result.used_seconds,
        "target_seconds": profile.target_reading_minutes * 60,
        "maximum_seconds": result.maximum_seconds,
        "snapshot_path": str(snapshot_path.resolve()),
        "epub_path": str(output.resolve()),
        "diagnostics_path": str(diagnostics_path.resolve()),
        "presentation_path": str(presentation_path.resolve()),
        "freshness": freshness,
        "collection_health": collection_health,
        "history_path": str(history_output.resolve()) if write_history and history_output else None,
    }


def _default_snapshot_path(output: Path) -> Path:
    return output.parent / "snapshot"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a finite Kagi-powered agu EPUB")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="fetch one current Kagi batch and build an EPUB")
    build.add_argument("--profile", type=Path, required=True)
    build.add_argument("--category", action="append", required=True,
                       help="Kagi categoryId from the public category index; repeat as needed")
    build.add_argument("--output", type=Path, required=True)
    build.add_argument("--snapshot", type=Path)
    build.add_argument("--history", type=Path)
    build.add_argument("--language", default="en")
    build.add_argument("--supplemental", action="store_true",
                       help="also capture configured arXiv, PubMed, ERIC, MIT Robotics, and PLOS sources")
    build.add_argument("--supplemental-config", type=Path,
                       help="explicit bounded supplemental query configuration")

    replay = commands.add_parser("replay", help="rebuild offline from a checksummed Kagi snapshot")
    replay.add_argument("--snapshot", type=Path, required=True)
    replay.add_argument("--profile", type=Path, required=True)
    replay.add_argument("--output", type=Path, required=True)
    replay.add_argument("--history-input", type=Path)

    registration = commands.add_parser("register-publication",
                                       help="explicitly record an actually delivered edition (offline)")
    registration.add_argument("--edition", type=Path, required=True)
    registration.add_argument("--history", type=Path, required=True)
    registration.add_argument("--date", required=True, help="preserved issue date, YYYY-MM-DD")
    registration.add_argument("--reference-lock", type=Path)
    registration.add_argument("--dry-run", action="store_true")
    registration.add_argument("--prior-history", type=Path,
                              help="preserve validated legacy state when initializing missing canonical history")

    args = parser.parse_args(argv)
    try:
        if args.command == "register-publication":
            result = register_publication(
                args.edition, args.history, args.date,
                reference_lock=args.reference_lock, dry_run=args.dry_run, prior_history=args.prior_history,
            )
        elif args.command == "build":
            history_input_path = args.history or args.output.parent / "history.json"
            history_output_path = history_input_path
            warning = history_warning(history_input_path, args.output)
            if warning:
                print(warning, file=sys.stderr)
            history = read_history(history_input_path)
            snapshot_path = args.snapshot or _default_snapshot_path(args.output)
            capture_snapshot(tuple(args.category), snapshot_path, history=history, language=args.language)
            if args.supplemental:
                capture_supplemental_snapshot(
                    snapshot_path,
                    config_path=args.supplemental_config or DEFAULT_SUPPLEMENTAL_CONFIG,
                )
            result = _render(
                snapshot_path, args.profile, args.output,
                history_input=snapshot_path / "history-input.json",
                history_output=history_output_path, write_history=True, capture_images=True,
            )
        else:
            result = _render(
                args.snapshot, args.profile, args.output,
                history_input=args.history_input, history_output=None, write_history=False,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError) as error:
        print(f"kaagu: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
