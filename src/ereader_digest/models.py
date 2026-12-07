from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from datetime import date, datetime
from pathlib import Path
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class FeedConfig:
    id: str
    name: str
    url: str
    priority: int = 0
    extract_linked_pages: bool = False
    trusted_image_hosts: tuple[str, ...] = ()
    language: str | None = None
    section: str | None = None
    topics: tuple[str, ...] = ()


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
    title_page_title: str | None = None
    font_scale: float = 1.0
    cover_style: str | None = None
    grayscale_images: bool = False


@dataclass(frozen=True, slots=True)
class Config:
    publication: PublicationConfig
    feeds: tuple[FeedConfig, ...]


@dataclass(frozen=True, slots=True)
class ArticleImage:
    source_url: str
    alt: str
    caption: str
    data: bytes = b""
    media_type: str = ""
    width: int = 0
    height: int = 0
    credit: str = ""
    source_page_url: str | None = None
    provenance_type: Literal["story_primary", "story_secondary", "source_article"] = "source_article"

    @property
    def href(self) -> str:
        extension = {"image/jpeg": "jpg", "image/png": "png"}[self.media_type]
        return f"images/{hashlib.sha256(self.data).hexdigest()}.{extension}"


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
    image: ArticleImage | None = None
    section: str | None = None
    navigation_title: str | None = None
    publication_date_display: str | None = None
    language: str | None = None


@dataclass(frozen=True, slots=True)
class Edition:
    id: str
    profile_name: str
    generated_at: datetime
    publication_date: date
    target_reading_minutes: int | None
    items: tuple[Item, ...]
    reading_time_seconds: int | None = None

    @property
    def estimated_reading_minutes(self) -> int:
        if self.reading_time_seconds is not None:
            return (self.reading_time_seconds + 59) // 60
        return sum(item.estimated_reading_minutes for item in self.items)


LocalNewsPolicy = Literal["ordinary", "utility_only", "exception_only", "none"]


@dataclass(frozen=True, slots=True)
class LocalInformationPreferences:
    appetite: int = 0
    policy: LocalNewsPolicy = "none"
    useful_categories: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ReaderProfile:
    """Agu-owned editorial profile. Delivery configuration belongs elsewhere."""

    target_reading_minutes: int
    location: str
    interests: dict[str, int]
    preferred_sources: tuple[str, ...] = ()
    nearby_regions: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    city: str | None = None
    country_region: str | None = None
    languages: tuple[str, ...] = ()
    minimum_reading_minutes: int | None = None
    maximum_reading_minutes: int | None = None
    broad_interests: dict[str, int] = field(default_factory=dict)
    specific_interests: dict[str, int] = field(default_factory=dict)
    exclusions: tuple[str, ...] = ()
    world_news_appetite: int = 0
    local_information: LocalInformationPreferences = LocalInformationPreferences()
    contextual_interests: dict[str, tuple[str, ...]] = field(default_factory=dict)
    enabled_providers: tuple[str, ...] = ()


class StoryCorpus(Protocol):
    """Provider-neutral normalized records accepted by the editorial engine."""

    batch_id: str
    created_at: datetime
    categories: tuple[tuple[str, str], ...]
    stories: tuple[Story, ...]
    snapshot_path: Path


@dataclass(frozen=True, slots=True)
class PresentationOption:
    """A costed editorial option, not a promise that abridged prose exists."""

    depth: Literal["brief", "standard", "deep"]
    reading_seconds: int


@dataclass(frozen=True, slots=True)
class StoryCitation:
    """A source reference attached to a location in a source-neutral block."""

    source_item_key: str
    offset: int | None = None


@dataclass(frozen=True, slots=True)
class StoryContentBlock:
    """Structured story material retained through continuity and composition."""

    kind: Literal[
        "summary", "talking_point", "timeline", "perspective", "background",
        "context", "technical_detail", "scientific_detail", "quote", "sources",
    ]
    text: str
    heading: str | None = None
    display_date: str | None = None
    iso_date: str | None = None
    citations: tuple[StoryCitation, ...] = ()


@dataclass(frozen=True, slots=True)
class StoryProvenance:
    """Source-neutral origin and upstream-record metadata for a Story."""

    source_system: str
    record_id: str | None = None
    group_id: str | None = None
    group_label: str | None = None
    provider_url: str | None = None
    provider_rank: int | None = None
    captured_at: datetime | None = None
    record_type: str | None = None
    record_metadata: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Story:
    """An explicitly identified event with one or more source documents."""

    id: str
    title: str
    source_items: tuple[Item, ...]
    topics: tuple[str, ...]
    locations: tuple[str, ...]
    scope: Literal["local", "regional", "global"]
    public_importance: int
    confidence: int
    options: tuple[PresentationOption, ...]
    broader_consequences: tuple[str, ...] = ()
    utility_level: int = 0
    utility_kinds: tuple[str, ...] = ()
    utility_topics: tuple[str, ...] = ()
    utility_locations: tuple[str, ...] = ()
    utility_tools: tuple[str, ...] = ()
    context_for: tuple[str, ...] = ()
    content_blocks: tuple[StoryContentBlock, ...] = ()
    provenance: tuple[StoryProvenance, ...] = ()
    image_candidates: tuple[ArticleImage, ...] = ()
    constituent_story_ids: tuple[str, ...] = ()
    language: str | None = None

    @property
    def published_at(self) -> datetime:
        # Repeated reporting must not refresh an old event. Actual updates need
        # an explicit, reviewed update timestamp in a later source adapter.
        return min(item.published_at or item.first_seen_at for item in self.source_items)


@dataclass(frozen=True, slots=True)
class EditionItem:
    story: Story
    section: str
    presentation_depth: Literal["brief", "standard", "deep"]
    estimated_reading_seconds: int


@dataclass(frozen=True, slots=True)
class RunResult:
    output_path: Path
    selected_count: int
    feed_successes: int
    feed_failures: int
    article_failures: int


class PipelineError(RuntimeError):
    """A run could not produce a usable issue."""
