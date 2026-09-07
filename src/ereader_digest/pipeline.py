from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .epub import build_epub, default_output_path
from .extract import extract_linked_pages
from .feeds import fetch_feeds
from .images import embed_article_images
from .models import Config, Edition, Item, PipelineError, RunResult
from .select import select_items
from .storage import Storage
from .presentation import morning_item

logger = logging.getLogger(__name__)


def run(
    config: Config,
    *,
    now: datetime | None = None,
    output_path: Path | None = None,
) -> RunResult:
    """Build one complete edition without depending on CLI state."""
    generated_at = (now or datetime.now(UTC)).astimezone(UTC)
    publication = config.publication
    logger.info(
        "run_started",
        extra={"feed_count": len(config.feeds), "hours": publication.hours},
    )

    with Storage(publication.database) as storage:
        results = asyncio.run(
            fetch_feeds(config.feeds, storage.source_states(), publication, generated_at)
        )
        for result in results:
            storage.save_feed_result(result, generated_at)

        successes = sum(result.error is None for result in results)
        failures = len(results) - successes
        if not successes:
            raise PipelineError("every feed failed; no issue was generated")

        items = tuple(item for result in results for item in result.items)
        items = storage.apply_first_seen(items)
        selected = select_items(items, generated_at, publication.hours, publication.max_items)
        selected, article_failures = asyncio.run(
            extract_linked_pages(selected, {feed.id: feed for feed in config.feeds}, publication)
        )
        storage.save_items(items)

        selected = asyncio.run(embed_article_images(selected, {feed.id: feed for feed in config.feeds}, publication))
        selected = tuple(morning_item(item) for item in selected)

        edition = _edition(selected, publication.title, publication.timezone, generated_at)
        destination = output_path or default_output_path(publication, generated_at)
        build_epub(edition, publication, destination)

    logger.info(
        "run_completed",
        extra={
            "output_path": str(destination),
            "selected_count": len(selected),
            "feed_failures": failures,
            "article_failures": article_failures,
        },
    )
    return RunResult(destination, len(selected), successes, failures, article_failures)


def _edition(
    items: tuple[Item, ...], profile_name: str, timezone: str, generated_at: datetime
) -> Edition:
    publication_date = generated_at.astimezone(ZoneInfo(timezone)).date()
    identity = "\0".join(
        (profile_name, publication_date.isoformat(), *(item.key for item in items))
    )
    return Edition(
        id="urn:sha256:" + hashlib.sha256(identity.encode()).hexdigest(),
        profile_name=profile_name,
        generated_at=generated_at,
        publication_date=publication_date,
        target_reading_minutes=None,
        items=items,
    )


def with_overrides(
    config: Config,
    *,
    hours: int | None = None,
    output_dir: Path | None = None,
) -> Config:
    publication = replace(
        config.publication,
        hours=hours if hours is not None else config.publication.hours,
        output_dir=output_dir.resolve() if output_dir else config.publication.output_dir,
    )
    return replace(config, publication=publication)
