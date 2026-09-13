"""Private-alpha discovery → replayable editorial decisions → canonical EPUB.

No model-written prose: source abstracts, release notes and feed texts retain their
original epistemic status. Sparse input yields a sparse edition, not invented depth.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, replace
from datetime import UTC, datetime
import html
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit

from .config import load_reader_profile
from .discovery import (Signal, capture, compile_plan, fingerprint, normalize_snapshot,
                        plain, terms, write_json)
from .epub import build_epub
from .models import ArticleImage, Edition, FeedConfig, Item, PublicationConfig, ReaderProfile


UTILITY = ("exhibition", "festival", "concert", "workshop", "application", "deadline",
           "outage", "closure", "warning", "izložb", "koncert", "radionic", "obustav",
           "isključen", "vode", "struje", "promet", "poez", "knjig", "teatr")
EXCEPTION = ("evacuation", "emergency", "earthquake", "flood warning", "scholarship",
             "application deadline", "evaku", "poplav")


def lexical(text: str, topic: str) -> bool:
    text = text.casefold()
    return any(re.search(r"(?<!\w)" + re.escape(term), text) for term in terms(topic))


def facts(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]


def clusters(signals: list[Signal]) -> list[list[Signal]]:
    """Conservative union on stable source identity or exact normalized title.

    Copies are familiarity evidence, never automatic independent corroboration.
    Semantic event merging is intentionally not guessed from shared keywords.
    """
    groups: list[list[Signal]] = []
    for signal in sorted(signals, key=lambda s: (s.identity, s.source, s.topic)):
        title = re.sub(r"\W+", " ", signal.title.casefold()).strip()
        matching = [g for g in groups if any(s.identity == signal.identity or
                    re.sub(r"\W+", " ", s.title.casefold()).strip() == title for s in g)]
        if matching:
            merged = [signal]
            for group in matching:
                merged.extend(group)
                groups.remove(group)
            groups.append(merged)
        else:
            groups.append([signal])
    return groups


def treatment(signal: Signal, new_facts: list[str] | None = None) -> tuple[str, int]:
    """Whole available source text, with explicit scope; no abstract compression."""
    label = {"research preprint": "Research preprint · author abstract; not peer-review verification",
             "research result": "Research result · OpenAlex metadata and abstract",
             "research news": "Research news · publisher feed text",
             "release notes": "Release · maintainer notes",
             "official statement": "Official statement · issuing body's account",
             "analysis": "Analysis · publisher feed text",
             "essay": "Essay · publisher feed text",
             "web search": "Web search · syndicated feed text",
             "journalism": "Reporting · publisher feed text"}[signal.kind]
    paragraphs = [f"<p><em>{html.escape(label)}</em></p>"]
    if new_facts:
        paragraphs.append("<p><strong>Update</strong></p>")
        paragraphs.extend(f"<p>{html.escape(sentence)}</p>" for sentence in new_facts)
        paragraphs.append("<p><strong>Source context</strong></p>")
    paragraphs.extend(f"<p>{html.escape(part)}</p>" for part in signal.text.splitlines() if part.strip())
    paragraphs.append(f'<p>Source: <a href="{html.escape(signal.url, quote=True)}">{html.escape(signal.source)}</a></p>')
    body = "\n".join(paragraphs)
    # Canonical renderer displays title and source/date metadata, charged too.
    words = len((signal.title + " " + plain(body) + " " + signal.source + " " + (signal.published or "")).split())
    minutes = max(1, math.ceil(words / 200))
    return body, minutes


def compose(profile: ReaderProfile, snapshot: dict, history: dict, name: str) -> tuple[Edition, dict, dict]:
    end = datetime.fromisoformat(snapshot["plan"]["end"])
    start = datetime.fromisoformat(snapshot["plan"]["start"])
    signals = normalize_snapshot(snapshot)
    rows = []
    prepared = {}
    prior = history.get("stories", {})
    for group in clusters(signals):
        # Prefer direct research/release records; then the richest available text.
        signal = sorted(group, key=lambda s: (s.kind not in ("research preprint", "release notes", "official statement"),
                                              -len(s.text), s.identity))[0]
        identity = min(s.identity for s in group)
        previous = prior.get(identity)
        unique_reports = {(s.identity, s.source) for s in group}
        text = signal.title + " " + signal.text
        specific = {topic: weight for topic, weight in profile.specific_interests.items()
                    if weight and lexical(text, topic)}
        # Release repository scope is a reliable practical topic signal.
        if signal.kind == "release notes" and profile.interests.get(signal.topic, 0):
            specific[signal.topic] = profile.interests[signal.topic]
        broad = {topic: weight for topic, weight in profile.broad_interests.items()
                 if weight and lexical(text, topic)}
        local_utility = signal.local and any(word in text.casefold() for word in UTILITY)
        local_exception = signal.local and any(word in text.casefold() for word in EXCEPTION)
        exclusions = [topic for topic in profile.exclusions if lexical(text, topic)]
        new = [sentence for sentence in facts(signal.text) if sentence not in (previous or {}).get("facts", [])]
        history_status = "new" if not previous else "unchanged"
        if previous and new and len(" ".join(new).split()) >= 20:
            history_status = "textual update"
        specificity = max(specific.values(), default=0)
        relevance = max(broad.values(), default=0)
        familiarity = max(0, len(unique_reports) - 1) + (2 if previous else 0)
        credibility = 3 if signal.kind in ("research preprint", "release notes", "official statement") else 2
        # Credibility gates authenticity of provenance, never raises attention rank.
        attention = specificity * 10 + relevance * 2 + (8 if local_utility else 0)
        attention -= min(familiarity, 4)
        reasons = []
        if not signal.published:
            reasons.append("missing publication date")
        else:
            published = datetime.fromisoformat(signal.published.replace("Z", "+00:00"))
            published = (published.replace(tzinfo=UTC) if published.tzinfo is None
                         else published.astimezone(UTC))
            if not start <= published <= end:
                reasons.append("outside discovery window")
        if signal.language.split("-")[0] not in profile.languages:
            reasons.append("language outside profile")
        if exclusions:
            reasons.append("excluded: " + ", ".join(exclusions))
        if len(signal.text.split()) < 35:
            reasons.append("insufficient source text for useful treatment")
        if len(signal.text.split()) > 1400:
            reasons.append("source text exceeds bounded whole-text treatment")
        if previous and history_status == "unchanged":
            reasons.append("continuity: no material textual addition")
        if not specific and not local_utility and relevance < 3:
            reasons.append("insufficient specific attention")
        if lexical(text, "artificial_intelligence") and not any(t != "artificial_intelligence" for t in specific):
            reasons.append("generic AI without specific mechanism or application match")
        if signal.local:
            policy = profile.local_information.policy
            if policy == "none" or (policy == "exception_only" and not local_exception) or (policy == "utility_only" and not local_utility):
                reasons.append("local policy: " + policy)
        body, minutes = treatment(signal, new if previous and history_status == "textual update" else None)
        row = {"id": identity, "title": signal.title, "source": signal.source, "url": signal.url,
               "published": signal.published, "kind": signal.kind, "provenance": [asdict(s) for s in group],
               "credibility": credibility, "credibility_basis": "direct provenance" if credibility == 3 else "publisher provenance; claims unverified",
               "specific_matches": specific, "broad_matches": broad, "specificity": specificity,
               "relevance": relevance, "familiarity": familiarity, "independent_corroboration": "not established",
               "distinct_reports": len(unique_reports), "local_utility": local_utility,
               "history": history_status, "new_fact_count": len(new), "attention": attention,
               "cost_seconds": minutes * 60, "treatment": "whole available source text",
               "reasons": reasons, "selected": False}
        rows.append(row)
        prepared[identity] = (signal, body, minutes)
    rows.sort(key=lambda row: (-row["attention"], -row["specificity"], row["id"]))
    used = 0
    items = []
    next_history = {"schema": 1, "stories": dict(prior)}
    for row in rows:
        if row["reasons"]:
            continue
        if used + row["cost_seconds"] > profile.target_reading_minutes * 60:
            row["reasons"].append("attention budget")
            continue
        signal, body, minutes = prepared[row["id"]]
        section = "Research" if signal.kind == "research preprint" else "Releases" if signal.kind == "release notes" else "Local" if signal.local else "Reading"
        items.append(Item(fingerprint(row["id"]), fingerprint(signal.source)[:12], signal.source, 0,
                          signal.identity, signal.url, signal.title, None,
                          datetime.fromisoformat(signal.published.replace("Z", "+00:00")), end,
                          body, True, minutes, None, section))
        used += row["cost_seconds"]
        row["selected"] = True
        next_history["stories"][row["id"]] = {"facts": facts(signal.text), "published_in": end.isoformat(), "title": signal.title}
    # Bounded local continuity ledger; deterministic newest-first retention.
    next_history["stories"] = dict(sorted(next_history["stories"].items(),
        key=lambda pair: (pair[1]["published_in"], pair[0]), reverse=True)[:1000])
    edition_id = fingerprint({"name": name, "end": end.isoformat(), "items": [(item.key, item.body_xhtml) for item in items]})
    edition = Edition(edition_id, name, end, end.date(), profile.target_reading_minutes, tuple(items))
    report = {"schema": 1, "profile": name, "window": {"start": start.isoformat(), "end": end.isoformat()},
              "plan": snapshot["plan"], "history_input": history,
              "providers": [{key: value for key, value in o.items() if key != "body"} for o in snapshot["observations"]],
              "normalized_signals": len(signals), "clusters": len(rows), "used_seconds": used,
              "budget_seconds": profile.target_reading_minutes * 60, "selected_titles": [i.title for i in items],
              "decisions": rows, "limitations": ["Exact-identity/title clustering; semantic paraphrases may remain separate.",
              "Textual additions are update evidence, not verified material changes in the world.",
              "Research treatment preserves entire supplied abstract, not full paper or independent peer-review assessment.",
              "Feed text can lack mechanism or event details; no linked-page extraction or fabricated completion.",
              "No inferred world-event importance; generic headlines do not bypass specific attention admission."]}
    return edition, report, next_history


async def add_images(edition: Edition, report: dict, publication: PublicationConfig) -> Edition:
    """At most two publisher-host thumbnails, two 512 KB requests, 256 KB packaged."""
    from .images import embed_article_images
    candidates = []
    feeds = {}
    allowed = {}
    for row in report["decisions"]:
        if row["selected"]:
            signal = row["provenance"][0]
            url = signal.get("image_url")
            if url and urlsplit(url).scheme == "https" and urlsplit(url).hostname == urlsplit(row["url"]).hostname:
                allowed[row["url"]] = url
    for item in edition.items:
        if item.canonical_url in allowed and len(candidates) < 2:
            candidates.append(replace(item, image=ArticleImage(allowed[item.canonical_url], "", "")))
            feeds[item.source_id] = FeedConfig(item.source_id, item.source_name, item.canonical_url)
    bounded = replace(publication, max_response_bytes=512_000, read_timeout_seconds=8)
    embedded = await embed_article_images(tuple(candidates), feeds, bounded)
    accepted = {}
    total = 0
    for item in embedded:
        if item.image and total + len(item.image.data) <= 256_000:
            accepted[item.key] = item.image
            total += len(item.image.data)
    report["images"].update(attempted=len(candidates), embedded=len(accepted), packaged_bytes=total)
    return replace(edition, items=tuple(replace(item, image=accepted.get(item.key)) for item in edition.items))


async def run(profile_path: Path, output: Path, end: datetime, hours: int = 168,
              replay: Path | None = None, history_path: Path | None = None,
              images: bool = False, history_input: Path | None = None) -> dict:
    profile = load_reader_profile(profile_path)
    name = profile_path.stem
    output.mkdir(parents=True, exist_ok=True)
    plan = compile_plan(profile, end, hours)
    if replay:
        snapshot = json.loads(replay.read_text())
        # Replay must use exactly the original plan/profile/window.
        if fingerprint(snapshot["plan"]) != fingerprint(asdict(plan)):
            raise ValueError("replay plan differs from profile, window or strategy")
        write_json(output / "snapshot.json", snapshot)
    else:
        snapshot = await capture(plan, output / "snapshot.json")
    history = json.loads(history_input.read_text()) if history_input else (
        json.loads(history_path.read_text()) if history_path and history_path.exists() else {"schema": 1, "stories": {}})
    edition, report, next_history = compose(profile, snapshot, history, name)
    report["images"] = {"enabled": images, "attempted": 0, "embedded": 0, "packaged_bytes": 0,
                        "max_images": 2, "max_download_bytes_each": 512_000, "max_packaged_bytes": 256_000}
    write_json(output / "history-input.json", history)
    publication = PublicationConfig("agu", profile.languages[0], "UTC", hours, 30, output,
                                    output / "unused.sqlite", 3, 5, 15, 2_000_000)
    if images:
        edition = await add_images(edition, report, publication)
    report["epub"] = str(output / f"agu-{name}-{end.date()}.epub") if edition.items else None
    write_json(output / "diagnostics.json", report)
    lines = [f"# {name}: {end.date()}", "", f"Window: {plan.start} to {plan.end}",
             f"Reading: {report['used_seconds'] // 60}/{profile.target_reading_minutes} minutes", "", "## Selected"]
    lines.extend(f"- {item.title} ({item.estimated_reading_minutes} min)" for item in edition.items)
    lines.extend(["", "## Provider observations"])
    lines.extend(f"- {o['request']['source']} / {o['request']['topic']}: {o.get('error', str(o.get('normalized_count', 0)) + ' candidates')}" for o in snapshot["observations"])
    lines.extend(["", "## Decisions"])
    lines.extend(f"- {r['title']}: {'selected' if r['selected'] else '; '.join(r['reasons'])}; attention={r['attention']}, specificity={r['specificity']}, credibility={r['credibility']}, familiarity={r['familiarity']}, history={r['history']}, cost={r['cost_seconds']}s" for r in report["decisions"])
    lines.extend(["", "## Limits", *["- " + value for value in report["limitations"]]])
    (output / "diagnostics.md").write_text("\n".join(lines) + "\n")
    if not edition.items:
        raise ValueError(f"no admissible stories; diagnostics written to {output}")
    build_epub(edition, publication, Path(report["epub"]))
    if history_path and not replay:
        write_json(history_path, next_history)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--end", default="2026-09-12T08:00:00+00:00")
    parser.add_argument("--hours", type=int, default=168)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--history-input", type=Path, help="explicit frozen continuity input for exact replay")
    parser.add_argument("--images", action="store_true", help="opt in to bounded publisher thumbnails")
    args = parser.parse_args()
    try:
        report = asyncio.run(run(args.profile, args.output, datetime.fromisoformat(args.end), args.hours,
                                 args.replay, args.history, args.images, args.history_input))
    except (ValueError, OSError) as error:
        parser.exit(1, f"agu morning: {error}\n")
    print(json.dumps({"epub": report["epub"], "stories": report["selected_titles"],
                      "diagnostics": str(args.output / "diagnostics.json")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
