from __future__ import annotations

import asyncio
from dataclasses import replace
from io import BytesIO
import logging
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from lxml import html
from PIL import Image, ImageOps, UnidentifiedImageError

from .http_client import fetch_bytes, safe_error
from .models import ArticleImage, FeedConfig, Item, PublicationConfig

logger = logging.getLogger(__name__)
MAX_DOWNLOAD_BYTES = 2_000_000
MAX_PIXELS = 8_000_000
MAX_DIMENSION = 1200
MAX_PACKAGED_BYTES = 512_000
_DECORATION = re.compile(r"(?:^|[-_\s/])(?:logo|avatar|icon|sprite|banner|advertisement|advert|promo|tracking|pixel|thumbnail)(?:[-_\s/.]|$)", re.I)


def _image_url(value: str, article_url: str, feed_url: str) -> str | None:
    try:
        url = urlsplit(urljoin(article_url, value))
        publisher = (urlsplit(feed_url).hostname or "").removeprefix("www.")
        host = url.hostname or ""
        if (url.scheme != "https" or not publisher or url.username or url.password
                or url.port not in {None, 443} or re.search(r"[\x00-\x20\x7f]", value)
                or not (host == publisher or host.endswith("." + publisher))):
            return None
        return urlunsplit(url._replace(fragment=""))
    except ValueError:
        return None


def select_image(value: str | bytes, article_url: str | None, feed_url: str) -> ArticleImage | None:
    if not value or not article_url:
        return None
    try:
        tree = html.document_fromstring(value, parser=html.HTMLParser(remove_comments=True))
    except (ValueError, html.etree.ParserError):
        return None
    scopes = tree.xpath("//article | //main")
    scope = scopes[0] if scopes else tree
    # ponytail: explicit lead figures only; add other markup from reviewed source fixtures.
    paragraphs_seen = 0
    for figure in scope.iter("p", "figure"):
        if figure.tag == "p":
            paragraphs_seen += len(figure.text_content().split()) >= 20
            continue
        if paragraphs_seen > 3:
            break
        images = figure.findall(".//img")
        if len(images) != 1:
            continue
        image = images[0]
        containers = (image, *image.iterancestors())
        if any(n.tag in {"nav", "aside", "footer", "header", "form"}
               or "hidden" in n.attrib or n.get("aria-hidden") == "true"
               or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", n.get("style", ""), re.I)
               or n.get("role") in {"navigation", "button"}
               or _DECORATION.search(n.get("class", "") + " " + n.get("id", "")) for n in containers):
            continue
        source = image.get("src", "")
        alt = " ".join(image.get("alt", "").split())
        caption_node = figure.find("figcaption")
        if caption_node is None and figure.getnext() is not None and figure.getnext().tag == "figcaption":
            caption_node = figure.getnext()
        caption = ""
        if caption_node is not None:
            for unwanted in caption_node.xpath(".//script | .//style | .//*[@hidden or @aria-hidden='true']"):
                unwanted.drop_tree()
            parts = list(caption_node) if (len(caption_node) and not (caption_node.text or "").strip()
                                           and all(n.tag in {"div", "p"} for n in caption_node)) else [caption_node]
            caption = "\n".join(" ".join(" ".join(n.itertext()).split()) for n in parts).strip()
        url = _image_url(source, article_url, feed_url)
        if not source or not url or _DECORATION.search(source + " " + alt):
            continue
        if len((caption or alt).split()) < 4:
            continue
        width, height = image.get("width", ""), image.get("height", "")
        if width.isdigit() and height.isdigit() and not _useful_size(int(width), int(height)):
            continue
        alt, caption = (re.sub(r"[\ud800-\udfff\ufffe\uffff]", "", text) for text in (alt, caption))
        return ArticleImage(url, alt or caption.splitlines()[0], caption)
    return None


def _useful_size(width: int, height: int) -> bool:
    return min(width, height) >= 240 and max(width, height) / min(width, height) <= 3.5


def prepare_image(candidate: ArticleImage, data: bytes, content_type: str) -> ArticleImage:
    expected = {"image/jpeg": "JPEG", "image/png": "PNG"}.get(content_type.split(";", 1)[0].strip().lower())
    if expected is None or len(data) > MAX_DOWNLOAD_BYTES:
        raise ValueError("unsupported image type or download size")
    with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as image:
        if (image.format != expected or image.width * image.height > MAX_PIXELS
                or not _useful_size(image.width, image.height) or getattr(image, "is_animated", False)):
            raise ValueError("image format or dimensions are unsuitable")
        image.verify()
    with Image.open(BytesIO(data), formats=(expected,)) as original:
        original.load()
        image = ImageOps.exif_transpose(original)
        image.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)
        alpha = "A" in image.getbands() or "transparency" in image.info
        image = image.convert("RGBA" if expected == "PNG" and alpha else "RGB")
        image.info.clear()
        output = BytesIO()
        image.save(output, format=expected, **({"quality": 80} if expected == "JPEG" else {"compress_level": 6}))
        if output.tell() > MAX_PACKAGED_BYTES:
            raise ValueError("resized image exceeded the package size cap")
        return replace(candidate, data=output.getvalue(), media_type="image/jpeg" if expected == "JPEG" else "image/png",
                       width=image.width, height=image.height)


async def embed_article_images(items: tuple[Item, ...], feeds: dict[str, FeedConfig], publication: PublicationConfig) -> tuple[Item, ...]:
    # Serial decode keeps peak image memory bounded on a Pi; at most one request per article.
    timeout = httpx.Timeout(publication.read_timeout_seconds, connect=publication.connect_timeout_seconds)
    seen_urls: set[str] = set()
    seen_assets: set[str] = set()
    result = []
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False,
                                headers={"User-Agent": "ereader-digest/0.1 (+local personal reader)", "Accept": "image/jpeg, image/png"}) as client:
        for item in items:
            candidate = item.image
            image = None
            if candidate and candidate.source_url not in seen_urls:
                seen_urls.add(candidate.source_url)
                try:
                    url = _image_url(candidate.source_url, item.canonical_url or "", feeds[item.source_id].url)
                    if not url:
                        raise ValueError("image URL is outside its publisher host")
                    data, headers, _ = await fetch_bytes(client, asyncio.Semaphore(1), url,
                                                        min(MAX_DOWNLOAD_BYTES, publication.max_response_bytes))
                    image = prepare_image(candidate, data, headers.get("content-type", ""))
                    if image.href in seen_assets:
                        image = None
                    else:
                        seen_assets.add(image.href)
                        logger.info("article_image_embedded", extra={"item_key": item.key, "source_id": item.source_id})
                except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError) as error:
                    logger.warning("article_image_omitted", extra={"item_key": item.key, "source_id": item.source_id,
                                                                   "error": safe_error(error)})
            result.append(replace(item, image=image))
    return tuple(result)
