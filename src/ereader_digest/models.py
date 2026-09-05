from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path


@dataclass(frozen=True, slots=True)
class FeedConfig:
    id: str
    name: str
    url: str
    priority: int = 0
    extract_linked_pages: bool = False


@dataclass(frozen=True, slots=True)
class PublicationConfig:
    title: str
    language: str
    timezone: str
    hours: int
    max_items: int
    output_dir: Path
    database: Path
    concurrency: int
    connect_timeout_seconds: float
    read_timeout_seconds: float
    max_response_bytes: int


@dataclass(frozen=True, slots=True)
class Config:
    publication: PublicationConfig
    feeds: tuple[FeedConfig, ...]


@dataclass(frozen=True, slots=True)
class Item:
    key: str
    source_id: str
    source_name: str
    source_priority: int
    source_item_id: str | None
    canonical_url: str | None
    title: str
    author: str | None
    published_at: datetime | None
    first_seen_at: datetime
    body_xhtml: str
    has_full_feed_content: bool = False
    estimated_reading_minutes: int = 1


@dataclass(frozen=True, slots=True)
class Edition:
    id: str
    profile_name: str
    generated_at: datetime
    publication_date: date
    target_reading_minutes: int | None
    items: tuple[Item, ...]

    @property
    def estimated_reading_minutes(self) -> int:
        return sum(item.estimated_reading_minutes for item in self.items)


@dataclass(frozen=True, slots=True)
class RunResult:
    output_path: Path
    selected_count: int
    feed_successes: int
    feed_failures: int
    article_failures: int


class PipelineError(RuntimeError):
    """A run could not produce a usable issue."""
