"""Offline fixture runner and development-only Phase 2A.1 reports."""
import argparse
from dataclasses import replace
from datetime import UTC, datetime
from html import escape
from pathlib import Path
import tomllib
from xml.etree import ElementTree

from .config import load_reader_profile
from .editorial import EditorialResult, family, marginal_actions, rejection_reason, select_edition
from .feeds import item_key
from .models import Item, PresentationOption, ReaderProfile, Story


def load_candidates(path: Path) -> tuple[datetime, tuple[Story, ...]]:
    with path.open("rb") as file:
        data = tomllib.load(file)
    now = data["now"]
    candidates = []
    for row in data["stories"]:
        published = row["published_at"]
        options = tuple(PresentationOption(depth, seconds) for depth, seconds in row["options"].items())
        if (not isinstance(row["sources"], list) or not row["sources"]
                or any(not isinstance(source, str) or not source.strip() for source in row["sources"])):
            raise ValueError("fixture stories require non-empty source IDs")
        for source in row["sources"]:
            url = f"https://{source}.example/{row['id']}"
            item = Item(
                key=item_key(source, row["id"], url, row["title"], published),
                source_id=source, source_name=source, source_priority=0,
                source_item_id=row["id"], canonical_url=url, title=row["title"],
                author=None, published_at=published, first_seen_at=now,
                body_xhtml=f"<p>{escape(row['synopsis'])}</p>",
            )
            candidates.append(Story(
                id=row["id"], title=row["title"], source_items=(item,),
                topics=tuple(row["topics"]), locations=tuple(row["locations"]),
                scope=row["scope"], public_importance=row["public_importance"],
                confidence=row["confidence"], options=options,
                broader_consequences=tuple(row.get("broader_consequences", ())),
                utility_level=row.get("utility_level", 0),
                utility_kinds=tuple(row.get("utility_kinds", ())),
                utility_topics=tuple(row.get("utility_topics", ())),
                utility_locations=tuple(row.get("utility_locations", ())),
                utility_tools=tuple(row.get("utility_tools", ())),
                context_for=tuple(row.get("context_for", ())),
            ))
    return now, tuple(candidates)


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _row(values) -> str:
    return "| " + " | ".join(map(_cell, values)) + " |"


def _time(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def render_report(result: EditorialResult, *, audit: bool = True) -> str:
    profile = result.profile
    selected = {item.story.id: item for item in result.items}
    last_action = {action.story_id: action for action in result.trace}
    reports = sum(len(row.story.source_items) for row in result.ranking)
    lines = [
        "# Phase 2A.2 editorial debug report", "",
        "Development only. These scenarios, publishers, and URLs are fictional, not current news. "
        "Utility, consequence labels, and duration estimates are human-authored test inputs, "
        "not inferred facts or generated summaries.", "",
        f"Clock: {result.now.astimezone(UTC).isoformat()}. Reader location: {_cell(profile.location)}.",
        f"Budget: {profile.target_reading_minutes}:00. Used: {_time(result.used_seconds)}. "
        f"Absolute ceiling: {_time(result.ceiling_seconds)}.",
        f"{reports} source reports → {len(result.ranking)} stories → {len(result.items)} edition items.", "",
        "Interests (1/2/3): " + ", ".join(f"{_cell(key)}={value}" for key, value in sorted(profile.interests.items())),
        "Preferred sources: " + (", ".join(map(_cell, sorted(profile.preferred_sources))) or "none"),
        "Nearby-region labels: " + (", ".join(map(_cell, sorted(profile.nearby_regions))) or "none"),
        "Declared tools: " + (", ".join(map(_cell, sorted(profile.tools))) or "none"), "",
        "## Admission and standalone ranking", "",
        "Admission precedes ranking; freshness and favorites cannot buy admission. "
        "Global scope alone is not evidence of broader consequences. Context-only admission "
        "is conditional on its related story being selected. Standalone rank is not reading order.", "",
        "Topic relevance = interest level × matched-topic specificity. Base = 4×importance + "
        "2×topic relevance + 3×utility + 2×geography + freshness + favorite + confidence. "
        "See PHASE_2A_2.md for calibrated admission and marginal assembly policy.", "",
        "| Rank | Story | Importance | Matched interest | Level | Specificity | Topic relevance | Reader utility | Geography | Favorite | Freshness | Confidence | Base | Public priority | Admission / reason |",
        "|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for rank, row in enumerate(result.ranking, 1):
        s = row.signals
        lines.append(_row((rank, row.story.id, s.public_importance, s.matched_interest or "none",
                           s.personal_interest, s.specificity, s.topic_relevance, s.reader_utility,
                           s.geography, s.preferred_source, s.freshness, s.confidence, s.score,
                           "yes" if row.public_interest_priority else "no",
                           row.admission + (": " + row.exclusion if row.exclusion else ""))))
    lines += ["", "## Marginal decisions", "",
              "Selected rows show their last successful addition/depth upgrade at that moment. "
              "Rejected rows show the hypothetical least-cost entry against the final edition, "
              "even when inadmissible; a hypothetical margin cannot override admission. "
              "Gross + saturation + diversity + context − time cost = marginal value. "
              "Time cost is a budget-scaled score-unit penalty, not additional reading seconds.", "",
              "| Story | Family | Evaluated depth | Extra seconds | Gross | Saturation | Diversity | Context | Time cost | Marginal value | Outcome / reason |",
              "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for row in result.ranking:
        chosen = selected.get(row.story.id)
        action = last_action[row.story.id] if chosen else min(
            marginal_actions(row, selected, result.profile.target_reading_minutes * 60), key=lambda action: action.extra_seconds)
        reason = (f"SELECTED {chosen.presentation_depth}; " + (
            "substantive public priority; later depth competes normally" if row.public_interest_priority
            else "useful marginal contribution within budget/tolerance")
            if chosen else "REJECTED: " + rejection_reason(row, result))
        lines.append(_row((row.story.id, family(row.story), action.depth, action.extra_seconds,
                           action.gross_value, action.saturation_adjustment, action.diversity_adjustment,
                           action.context_adjustment, action.time_cost, action.value, reason)))
    lines += ["", "## Selected reading order", "",
              "| Order | Story | Section | Depth | Reading time | Cumulative time |",
              "|---:|---|---|---|---:|---:|"]
    used = 0
    for order, item in enumerate(result.items, 1):
        used += item.estimated_reading_seconds
        lines.append(_row((order, item.story.title, item.section, item.presentation_depth,
                           _time(item.estimated_reading_seconds), _time(used))))
    if not result.items:
        lines += ["", "No worthwhile feasible additions; the budget is left unused."]
    lines += ["", "## Assembly trace", "",
              "New stories start at their least-cost supplied responsible treatment. "
              "Upgrades then compete with additions. No evictions, exact-fill objective, or category quotas.", "",
              "| Step | Story | Action | Depth | Extra seconds | Marginal value | Used |",
              "|---:|---|---|---|---:|---:|---:|"]
    seen = set()
    used = 0
    for step, action in enumerate(result.trace, 1):
        used += action.extra_seconds
        lines.append(_row((step, action.story_id, "deepen" if action.story_id in seen else "add",
                           action.depth, action.extra_seconds, action.value, _time(used))))
        seen.add(action.story_id)
    if audit:
        lines += ["", "## Source and annotation audit", "",
                  "Equal explicit event IDs merge reports; there is no semantic clustering. "
                  "Duplicate reports neither multiply votes/confidence nor reset event age. "
                  "The first topic defines the composition family.", ""]
        for row in sorted(result.ranking, key=lambda row: row.story.id):
            story = row.story
            lines += [
                f"- `{_cell(story.id)}`: sources=" + ", ".join(_cell(item.source_id) for item in story.source_items)
                + f"; topics={_cell(', '.join(story.topics))}; locations={_cell(', '.join(story.locations) or 'none')}; "
                + f"scope={story.scope}; event time={story.published_at.isoformat()}; "
                + f"redundant reports suppressed={len(story.source_items) - 1}.",
                "  Scenario: " + _cell("".join(ElementTree.fromstring(story.source_items[0].body_xhtml).itertext())),
                "  Broader consequences: " + _cell(", ".join(story.broader_consequences) or "none")
                + f". Utility level: {story.utility_level}; kinds={_cell(story.utility_kinds)}; applicable topics={_cell(story.utility_topics)}, "
                + f"locations={_cell(story.utility_locations)}, tools={_cell(story.utility_tools)}; "
                + f"context for={_cell(story.context_for)}.",
                "  Available treatments (seconds): " + ", ".join(
                    f"{option.depth}={option.reading_seconds}" for option in sorted(story.options, key=lambda option: option.reading_seconds)),
                "",
            ]
    lines += ["", "The live publication pipeline and EPUB contain none of this profile, scoring, or debug report."]
    return "\n".join(lines) + "\n"


def render_comparison(candidates: tuple[Story, ...], profiles: tuple[tuple[str, ReaderProfile], ...], now: datetime) -> str:
    runs = [(label, tuple(select_edition(candidates, replace(profile, target_reading_minutes=minutes), now=now)
                         for minutes in (8, 12, 20))) for label, profile in profiles]
    lines = ["# Phase 2A.2 budget and synthetic-profile comparison", "",
             "Same fictional 22-report pool and clock in every run; only the profile/budget changes. "
             "Source prose and supplied treatment costs remain unchanged. "
             "Admission/ranking and the marginal trace for every run follow the compact comparisons.", ""]
    for label, results in runs:
        lines += [f"## {_cell(label)} — {_cell(results[0].profile.location)}", "",
                  "| Target | Used | Underfill | Overrun | Stories |", "|---:|---:|---:|---:|---:|"]
        for result in results:
            delta = result.used_seconds - result.profile.target_reading_minutes * 60
            lines.append(_row((f"{result.profile.target_reading_minutes}:00", _time(result.used_seconds),
                               _time(max(0, -delta)), _time(max(0, delta)), len(result.items))))
        choices = [{item.story.id: item for item in result.items} for result in results]
        lines += ["", "| Story | 8-minute edition | 12-minute edition | 20-minute edition |",
                  "|---|---|---|---|"]
        for row in sorted(results[0].ranking, key=lambda row: row.story.id):
            cells = [row.story.id]
            for chosen in choices:
                item = chosen.get(row.story.id)
                cells.append(f"{item.presentation_depth} ({_time(item.estimated_reading_seconds)})" if item else "—")
            lines.append(_row(cells))
        lines.append("")
        for left, right in zip(results, results[1:]):
            old = {item.story.id: item for item in left.items}
            new = {item.story.id: item for item in right.items}
            removed = sorted(old.keys() - new.keys())
            reduced = sorted(key for key in old.keys() & new.keys()
                             if new[key].estimated_reading_seconds < old[key].estimated_reading_seconds)
            lines.append(f"{left.profile.target_reading_minutes}→{right.profile.target_reading_minutes}: "
                         f"retained {len(old.keys() & new.keys())}/{len(old)} stories; "
                         f"removed={_cell(', '.join(removed) or 'none')}; "
                         f"depth reductions={_cell(', '.join(reduced) or 'none')}.")
        lines.append("")
    lines += ["Continuity is observed here, not enforced as a subset rule. Budget-dependent fit "
              "can change a suffix; the trace exposes that choice. Underfill is intentional when "
              "no remaining treatment clears the marginal floor.", "", "## Full per-run diagnostics", ""]
    for label, results in runs:
        for result in results:
            lines += [f"### {_cell(label)} — {result.profile.target_reading_minutes} minutes", ""]
            report = render_report(result, audit=False).splitlines()[2:]
            lines.extend("##" + line if line.startswith("## ") else line for line in report)
            lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the offline editorial-policy experiment")
    parser.add_argument("--profile", type=Path, default=Path("config/editorial-example.toml"))
    parser.add_argument("--fixture", type=Path, default=Path("tests/fixtures/editorial-candidates.toml"))
    parser.add_argument("--synthetic-profile", type=Path, action="append", help="repeat to override the two comparison profiles")
    parser.add_argument("--output", type=Path, default=Path("docs/EDITORIAL_DEBUG.md"))
    args = parser.parse_args(argv)
    try:
        profile = load_reader_profile(args.profile)
        profiles = (("Primary profile", profile), *(
            (path.stem, load_reader_profile(path)) for path in (args.synthetic_profile or [
                Path("config/editorial-developer.toml"), Path("config/editorial-regional.toml")
            ])
        ))
        now, candidates = load_candidates(args.fixture)
        result = select_edition(candidates, profile, now=now)
        report = render_report(result)
        comparison = render_comparison(candidates, profiles, now)
        comparison_path = args.output.with_name("EDITORIAL_COMPARISON.md")
        if args.output == comparison_path:
            raise ValueError("--output must not use the reserved EDITORIAL_COMPARISON.md filename")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8", newline="\n")
        comparison_path.write_text(comparison, encoding="utf-8", newline="\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"editorial experiment failed: {error}\n")
    print(f"{len(result.items)} stories, {_time(result.used_seconds)}/{profile.target_reading_minutes}:00; {args.output}")
    print(f"8/12/20-minute comparison for {len(profiles)} profiles: {comparison_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
