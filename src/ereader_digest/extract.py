from __future__ import annotations

import asyncio
import html
import logging
import re
from dataclasses import replace
from html.parser import HTMLParser

import httpx
import trafilatura

from .http_client import fetch_bytes, safe_error
from .models import FeedConfig, Item, PublicationConfig

logger = logging.getLogger(__name__)


async def extract_linked_pages(
    items: tuple[Item, ...],
    feeds: dict[str, FeedConfig],
    publication: PublicationConfig,
) -> tuple[tuple[Item, ...], int]:
    timeout = httpx.Timeout(
        connect=publication.connect_timeout_seconds,
        read=publication.read_timeout_seconds,
        write=publication.read_timeout_seconds,
        pool=publication.connect_timeout_seconds,
    )
    semaphore = asyncio.Semaphore(publication.concurrency)
    async with httpx.AsyncClient(
        timeout=timeout,
        limits=httpx.Limits(max_connections=publication.concurrency),
        follow_redirects=True,
        headers={"User-Agent": "ereader-digest/0.1 (+local personal reader)"},
    ) as client:
        results = await asyncio.gather(
            *(_extract_one(client, semaphore, item, feeds[item.source_id], publication) for item in items)
        )
    return tuple(result[0] for result in results), sum(result[1] for result in results)


async def _extract_one(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    item: Item,
    feed: FeedConfig,
    publication: PublicationConfig,
) -> tuple[Item, int]:
    if not feed.extract_linked_pages or not item.canonical_url:
        return item, 0
    if item.has_full_feed_content or len(_xhtml_text(item.body_xhtml)) >= 280:
        return item, 0
    try:
        body, _, _ = await fetch_bytes(
            client, semaphore, item.canonical_url, publication.max_response_bytes
        )
        text = trafilatura.extract(
            body,
            output_format="txt",
            include_comments=False,
            include_tables=False,
            favor_precision=True,
        )
        if not text or len(text.strip()) < 80:
            raise ValueError("article extraction returned too little text")
        logger.info(
            "article_extracted", extra={"source_id": item.source_id, "item_key": item.key}
        )
        body_xhtml = text_to_xhtml(text)
        return replace(
            item,
            body_xhtml=body_xhtml,
            estimated_reading_minutes=estimate_reading_minutes(body_xhtml),
        ), 0
    except (httpx.HTTPError, ValueError, OSError) as error:
        logger.warning(
            "article_extraction_failed",
            extra={
                "source_id": item.source_id,
                "item_key": item.key,
                "error": safe_error(error),
            },
        )
        return item, 1


def clean_to_xhtml(value: str) -> str:
    if not value.strip():
        return "<p>No article text was provided by this feed.</p>"
    parser = _TextExtractor()
    parser.feed(value)
    parser.close()
    text = parser.text()
    return text_to_xhtml(text or "No readable article text was provided by this feed.")


def text_to_xhtml(value: str) -> str:
    paragraphs = [re.sub(r"\s+", " ", part).strip() for part in value.splitlines()]
    paragraphs = [part for part in paragraphs if part]
    if not paragraphs:
        paragraphs = ["No readable article text was provided by this feed."]
    return "\n".join(f"<p>{html.escape(part)}</p>" for part in paragraphs)


def estimate_reading_minutes(body_xhtml: str) -> int:
    word_count = len(re.findall(r"\b[\w'-]+\b", _xhtml_text(body_xhtml)))
    return max(1, (word_count + 219) // 220)


def _xhtml_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


class _TextExtractor(HTMLParser):
    _BREAKS = {"address", "article", "aside", "blockquote", "br", "div", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "p", "pre", "section", "tr"}
    _SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self.skip_depth += 1
        elif not self.skip_depth and tag in self._BREAKS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self.skip_depth:
            self.skip_depth -= 1
        elif not self.skip_depth and tag in self._BREAKS:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self.skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        return "".join(self.parts).strip()
