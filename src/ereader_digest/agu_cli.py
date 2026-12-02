"""Unified command-line interface for agu: build, replay, status, init, and Kobo sync."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime, time
import json
from pathlib import Path
import sys

from .feeds_manage import append_feeds_to_config, parse_opml, slugify_feed_id
from .kobo_sync import main as kobo_main
from .logging import configure_logging
from .models import FeedConfig
from .reading_time import normalize_language_tag
from .setup_tools import generate_pi_deploy, run_doctor
from .state import AguState
from .unified import build_edition, load_agu_config, replay_edition

_STARTER_CONFIG = """# agu unified configuration — edit your feeds, languages, and optional providers.
# Build an edition:   agu build --config agu.toml
# Replay offline:     agu replay output/<date>/snapshot --config agu.toml
# Sync to Kobo:       agu kobo init --state-dir var/kobo && agu kobo serve --state-dir var/kobo

[edition]
title = "agu"
timezone = "Europe/Belgrade"
language = "en"
languages = ["en", "sq", "zh"]
minimum_minutes = 8
target_minutes = 11
maximum_minutes = 14
lookback_hours = 36
output_dir = "output"
state_db = "var/agu.sqlite3"
fetch_images = true
strict_licensed_text = false
max_per_feed = 3
max_per_section = 6

[profile]
# Reuse an existing profile file, OR delete `path` and define interests inline below.
# path = "config/alpha-prishtina.toml"
city = "Prishtina"
country_region = "Kosovo"
nearby_regions = ["Kosovo", "Balkans"]
exclusions = ["influencers", "crime"]
world_news_appetite = 1

[profile.broad_interests]
science = 3
technology = 2
education = 3
culture_arts = 2
health_medicine = 2

[profile.specific_interests]
robotics = 3
biorobotics = 3
prosthetics = 3
open_source = 3
engineering_education = 3

[profile.local_information]
appetite = 3
policy = "ordinary"
useful_categories = ["education", "science_research", "technology_engineering", "public_events", "civic_infrastructure"]

[providers.kagi]
# Optional Kagi News batches. Direct [[feeds]] below fill Kagi's timezone/batch blind spot
# and deduplicate automatically when Kagi catches up the next day.
enabled = false
categories = ["world", "tech", "science"]
language = "en"

[providers.research]
# Optional profile-driven research and open-source release discovery.
enabled = false
sources = ["arxiv", "openalex", "github", "pubmed", "eric", "plos"]
window_days = 14

[kobo]
# Uncomment to automatically publish each non-review build into your local agu-kobo server:
# state_dir = "var/kobo"
# Automatically archive older newspapers off Kobo after N issues:
# keep_latest = 14

# Continuous direct RSS/Atom feeds — always fresh right up to build time,
# preserved in their original language with per-article EPUB xml:lang support.
[[feeds]]
id = "prishtina-insight"
name = "Prishtina Insight"
url = "https://prishtinainsight.com/feed/"
language = "en"
section = "Local"
priority = 2
extract_linked_pages = false

[[feeds]]
id = "mit-robotics"
name = "MIT News Robotics"
url = "https://news.mit.edu/topic/mitrobotics-rss.xml"
language = "en"
section = "Robotics & Science"
topics = ["robotics", "biorobotics"]
priority = 2
extract_linked_pages = false

# Add your favorite Albanian (sq), Chinese (zh), or other original-language RSS feeds:
# [[feeds]]
# id = "koha"
# name = "KOHA"
# url = "https://www.koha.net/rss"
# language = "sq"
# section = "Local"
# priority = 2
# extract_linked_pages = true
"""

_SUBCOMMANDS = frozenset({"build", "replay", "status", "init", "import-history", "kobo", "morning"})


def _parse_as_of(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError("--as-of must be an ISO date or timezone-aware datetime") from error
    if parsed.tzinfo is None:
        if len(value.strip()) == 10:
            local_tz = datetime.now().astimezone().tzinfo or UTC
            return datetime.combine(parsed.date(), time.max, tzinfo=local_tz).astimezone(UTC)
        raise argparse.ArgumentTypeError("--as-of datetime must include a timezone")
    return parsed.astimezone(UTC)


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)

    # Preserve backward compatibility for legacy `agu morning ...` and `agu --config config/example.toml`
    if arguments and arguments[0] == "morning":
        from .kaagu.autonomous import main as autonomous_main
        return autonomous_main(arguments)
    if arguments and arguments[0] == "kobo":
        return kobo_main(arguments[1:])
    if arguments and arguments[0].startswith("-") and arguments[0] not in {"-h", "--help"}:
        from .cli import main as legacy_cli_main
        return legacy_cli_main(arguments)

    parser = argparse.ArgumentParser(
        prog="agu",
        description="agu: finite, multilingual, self-hosted morning edition for e-readers",
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="write a starter agu.toml configuration")
    p_init.add_argument("--output", type=Path, default=Path("agu.toml"))
    p_init.add_argument("--force", action="store_true", help="overwrite an existing file")

    p_build = sub.add_parser("build", help="fetch configured sources and build today's EPUB edition")
    p_build.add_argument("--config", type=Path, default=Path("agu.toml"))
    p_build.add_argument("--as-of", type=_parse_as_of, default=None)
    p_build.add_argument("--output", type=Path, default=None)
    p_build.add_argument("--snapshot", type=Path, default=None)
    p_build.add_argument("--review", action="store_true", help="build without updating SQLite continuity or Kobo")
    p_build.add_argument("--publish-kobo", type=Path, default=None, help="publish EPUB into an agu-kobo state dir")
    p_build.add_argument("--no-kobo", action="store_true", help="skip [kobo] auto-publish even if configured")
    p_build.add_argument("--log-level", default="WARNING", choices=("DEBUG", "INFO", "WARNING", "ERROR"))

    p_replay = sub.add_parser("replay", help="deterministically rebuild an EPUB offline from a snapshot")
    p_replay.add_argument("snapshot", type=Path, help="path to a captured snapshot directory")
    p_replay.add_argument("--config", type=Path, default=Path("agu.toml"))
    p_replay.add_argument("--output", type=Path, default=None)

    p_status = sub.add_parser("status", help="inspect recent editions, continuity state, and feed health")
    p_status.add_argument("--config", type=Path, default=Path("agu.toml"))
    p_status.add_argument("--limit", type=int, default=10)

    p_import = sub.add_parser("import-history", help="import legacy history.json records into SQLite state")
    p_import.add_argument("history_json", type=Path)
    p_import.add_argument("--config", type=Path, default=Path("agu.toml"))

    p_feeds = sub.add_parser("feeds", help="manage direct RSS/Atom feeds (list, add, import OPML)")
    feeds_sub = p_feeds.add_subparsers(dest="feeds_command", required=True)
    pf_list = feeds_sub.add_parser("list", help="list configured direct feeds")
    pf_list.add_argument("--config", type=Path, default=Path("agu.toml"))

    pf_add = feeds_sub.add_parser("add", help="add one direct RSS/Atom feed to agu.toml")
    pf_add.add_argument("url")
    pf_add.add_argument("--name", required=True)
    pf_add.add_argument("--id", dest="feed_id", default=None)
    pf_add.add_argument("--language", default=None)
    pf_add.add_argument("--section", default=None)
    pf_add.add_argument("--priority", type=int, default=1)
    pf_add.add_argument("--extract", action="store_true", help="opt into linked-page extraction for teaser feeds")
    pf_add.add_argument("--config", type=Path, default=Path("agu.toml"))

    pf_opml = feeds_sub.add_parser("import", help="import RSS/Atom feeds from an OPML file")
    pf_opml.add_argument("opml", type=Path)
    pf_opml.add_argument("--config", type=Path, default=Path("agu.toml"))
    pf_opml.add_argument("--language", default=None, help="default language tag for imported feeds")
    pf_opml.add_argument("--section", default=None, help="override section for all imported feeds")
    pf_opml.add_argument("--extract", action="store_true", help="enable linked-page extraction on imported feeds")
    pf_opml.add_argument("--dry-run", action="store_true", help="preview imported feeds without editing config")

    p_doctor = sub.add_parser("doctor", help="run offline health checks on Python, config, SQLite, and Kobo store")
    p_doctor.add_argument("--config", type=Path, default=Path("agu.toml"))

    p_setup = sub.add_parser("setup-pi", help="generate Raspberry Pi / Linux systemd units and Caddy snippet")
    p_setup.add_argument("--out", type=Path, required=True, help="output directory for generated deployment files")
    p_setup.add_argument("--config", type=str, required=True, help="path to agu.toml on the Pi")
    p_setup.add_argument("--kobo-store", type=str, required=True, help="path to Kobo sync store dir on the Pi")
    p_setup.add_argument("--public-url", required=True, help="trusted HTTPS origin, e.g. https://pi.tailnet.ts.net")
    p_setup.add_argument("--agu-bin", default="%h/agu/.venv/bin/agu", help="path to agu executable on the Pi")
    p_setup.add_argument("--morning-time", default="06:30", help="daily morning build time in 24h HH:MM")
    p_setup.add_argument("--port", type=int, default=8787, help="loopback HTTP port for agu kobo serve")

    sub.add_parser("kobo", help="native self-hosted Kobo Sync server (pass `agu kobo --help`)")

    args = parser.parse_args(arguments)
    if not args.command:
        parser.print_help()
        return 0

    try:
        if args.command == "init":
            target: Path = args.output
            if target.exists() and not args.force:
                raise FileExistsError(f"{target} already exists (pass --force to overwrite)")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(_STARTER_CONFIG, encoding="utf-8", newline="\n")
            print(json.dumps({"written": str(target.resolve())}, indent=2))
            return 0

        if args.command == "build":
            configure_logging(args.log_level)
            config = load_agu_config(args.config)
            report = build_edition(
                config,
                as_of=args.as_of,
                output_path=args.output,
                snapshot_dir=args.snapshot,
                review=args.review,
                publish_kobo=args.publish_kobo,
                no_kobo=args.no_kobo,
            )
            summary = {
                key: report[key]
                for key in (
                    "epub_path",
                    "issue_date",
                    "story_count",
                    "reading_seconds",
                    "languages",
                    "providers",
                    "fresh_since_kagi_count",
                    "state_written",
                    "kobo",
                )
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        if args.command == "replay":
            config = load_agu_config(args.config)
            report = replay_edition(config, args.snapshot, output_path=args.output)
            summary = {
                key: report[key]
                for key in (
                    "epub_path",
                    "epub_sha256",
                    "issue_date",
                    "story_count",
                    "reading_seconds",
                    "languages",
                    "providers",
                )
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        if args.command == "status":
            config = load_agu_config(args.config)
            with AguState(config.edition.state_db) as state:
                summary = state.status_summary(limit=args.limit)
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        if args.command == "import-history":
            config = load_agu_config(args.config)
            with AguState(config.edition.state_db) as state:
                imported = state.import_legacy_history(args.history_json)
            print(json.dumps({"imported": imported, "state_db": str(config.edition.state_db.resolve())}, indent=2))
            return 0

        if args.command == "feeds":
            if args.feeds_command == "list":
                config = load_agu_config(args.config)
                rows = [
                    {
                        "id": f.id,
                        "name": f.name,
                        "url": f.url,
                        "language": f.language,
                        "section": f.section,
                        "priority": f.priority,
                        "extract_linked_pages": f.extract_linked_pages,
                    }
                    for f in config.feeds
                ]
                print(json.dumps(rows, ensure_ascii=False, indent=2))
                return 0
            if args.feeds_command == "add":
                lang = normalize_language_tag(args.language) if args.language else None
                if args.language and lang is None:
                    raise ValueError(f"invalid language tag: {args.language!r}")
                feed = FeedConfig(
                    id=args.feed_id or slugify_feed_id(args.name, args.url),
                    name=args.name.strip(),
                    url=args.url.strip(),
                    priority=args.priority,
                    extract_linked_pages=args.extract,
                    language=lang,
                    section=args.section.strip() if args.section else None,
                )
                result = append_feeds_to_config(args.config, [feed])
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            if args.feeds_command == "import":
                parsed = parse_opml(
                    args.opml,
                    default_language=args.language,
                    default_section=args.section,
                    extract_linked_pages=args.extract,
                )
                result = append_feeds_to_config(args.config, parsed, dry_run=args.dry_run)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0

        if args.command == "doctor":
            report = run_doctor(args.config)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] else 1

        if args.command == "setup-pi":
            report = generate_pi_deploy(
                args.out,
                config_path=args.config,
                kobo_store=args.kobo_store,
                public_url=args.public_url,
                agu_bin=args.agu_bin,
                morning_time=args.morning_time,
                port=args.port,
            )
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0

    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"agu {args.command} failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
