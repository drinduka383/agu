from __future__ import annotations

import asyncio
from collections.abc import Mapping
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
EINK_MAX_DIMENSION = 900
MAX_PACKAGED_BYTES = 180_000
_DECORATION = re.compile(
    r"(?:^|[-_\s/])(?:logo|avatar|favicon|icon|sprite|banner|advertisement|advert|promo|tracking|pixel|share|social)(?:[-_\s/.]|$)",
    re.I,
)
_SUPPORTED_TYPES = {"image/jpeg", "image/png", "image/webp"}
_IMG_HEADERS = {
    "User-Agent": "agu/0.1 (+local personal reader)",
    "Accept": "image/jpeg, image/png, image/webp",
}


def _image_url(
    value: str, article_url: str, feed_url: str, trusted_image_hosts: tuple[str, ...] = ()
) -> str | None:
    try:
        url = urlsplit(urljoin(article_url, value))
        article_host = (urlsplit(article_url).hostname or "").removeprefix("www.")
        feed_host = (urlsplit(feed_url).hostname or "").removeprefix("www.")
        host = (url.hostname or "").removeprefix("www.")
        allowed_hosts = {h for h in (article_host, feed_host) if h} | {
            c.strip().casefold().rstrip(".") for c in trusted_image_hosts if c.strip().rstrip(".")
        }
        trusted = any(host == a or host.endswith("." + a) for a in allowed_hosts)
        if (
            url.scheme != "https" or not host or url.username or url.password
            or url.port not in {None, 443} or re.search(r"[\x00-\x20\x7f]", value) or not trusted
        ):
            return None
        return urlunsplit(url._replace(fragment=""))
    except ValueError:
        return None


def _metadata_text(value: object) -> str:
    if isinstance(value, Mapping):
        return _metadata_text(value.get("content") or value.get("value") or value.get("title") or "")
    if isinstance(value, (list, tuple)):
        return "\n".join(filter(None, (_metadata_text(part) for part in value)))
    return " ".join(str(value or "").split())


def _metadata_size(value: Mapping[str, object]) -> tuple[int, int] | None:
    w, h = str(value.get("width", "")), str(value.get("height", ""))
    return (int(w), int(h)) if w.isdigit() and h.isdigit() else None


def select_feed_image(
    entry: Mapping[str, object], article_url: str | None, feed_url: str,
    trusted_image_hosts: tuple[str, ...] = (),
) -> ArticleImage | None:
    """Select the first explicit usable feed image in a stable priority order."""
    if not article_url:
        return None
    title = _metadata_text(entry.get("media_title") or entry.get("image_title"))
    description = _metadata_text(entry.get("media_description") or entry.get("image_description"))
    credit = _metadata_text(entry.get("media_credit") or entry.get("image_credit"))
    caption = description or title
    if credit and credit.casefold() not in caption.casefold():
        caption = f"{caption}\nCredit: {credit}".strip()
    alt = title or (description.splitlines()[0] if description else "")

    for field in ("media_content", "media_thumbnail", "enclosures", "image"):
        raw_values = entry.get(field, ())
        values = raw_values if isinstance(raw_values, (list, tuple)) else (raw_values,)
        for value in values:
            if not isinstance(value, Mapping):
                continue
            source = str(value.get("url") or value.get("href") or "")
            media_type = str(value.get("type") or "").split(";", 1)[0].strip().lower()
            medium = str(value.get("medium") or "").strip().lower()
            size = _metadata_size(value)
            url = _image_url(source, article_url, feed_url, trusted_image_hosts) if source else None
            if (
                not url or (media_type and media_type not in _SUPPORTED_TYPES)
                or (medium and medium != "image") or _DECORATION.search(source + " " + alt)
                or (size and not _useful_size(*size))
            ):
                continue
            return ArticleImage(url, alt, caption)
    return None


def _page_metadata_image(
    tree: html.HtmlElement, article_url: str, feed_url: str,
    trusted_image_hosts: tuple[str, ...] = (),
) -> ArticleImage | None:
    values: dict[str, str] = {}
    for node in tree.xpath("//meta[@content]"):
        key = (node.get("property") or node.get("name") or "").strip().casefold()
        content = " ".join(node.get("content", "").split())
        if key and content:
            values.setdefault(key, content)
    for key, alt_key, w_key, h_key in (
        ("og:image", "og:image:alt", "og:image:width", "og:image:height"),
        ("twitter:image", "twitter:image:alt", "twitter:image:width", "twitter:image:height"),
        ("twitter:image:src", "twitter:image:alt", "twitter:image:width", "twitter:image:height"),
    ):
        source = values.get(key, "")
        alt = values.get(alt_key, "")
        url = _image_url(source, article_url, feed_url, trusted_image_hosts) if source else None
        w, h = values.get(w_key, ""), values.get(h_key, "")
        if not url or _DECORATION.search(source + " " + alt) or (w.isdigit() and h.isdigit() and not _useful_size(int(w), int(h))):
            continue
        return ArticleImage(url, alt, alt)
    return None


def select_image(
    value: str | bytes, article_url: str | None, feed_url: str,
    trusted_image_hosts: tuple[str, ...] = (),
) -> ArticleImage | None:
    if not value or not article_url:
        return None
    try:
        tree = html.document_fromstring(value, parser=html.HTMLParser(remove_comments=True))
    except (ValueError, html.etree.ParserError):
        return None
    metadata_image = _page_metadata_image(tree, article_url, feed_url, trusted_image_hosts)
    if metadata_image:
        return metadata_image
    scopes = tree.xpath("//article | //main")
    scope = scopes[0] if scopes else tree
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
        if any(
            n.tag in {"nav", "aside", "footer", "header", "form"}
            or "hidden" in n.attrib or n.get("aria-hidden") == "true"
            or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", n.get("style", ""), re.I)
            or n.get("role") in {"navigation", "button"}
            or _DECORATION.search(n.get("class", "") + " " + n.get("id", ""))
            for n in (image, *image.iterancestors())
        ):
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
            parts = list(caption_node) if (
                len(caption_node) and not (caption_node.text or "").strip()
                and all(n.tag in {"div", "p"} for n in caption_node)
            ) else [caption_node]
            caption = "\n".join(" ".join(" ".join(n.itertext()).split()) for n in parts).strip()
        url = _image_url(source, article_url, feed_url, trusted_image_hosts)
        if not source or not url or _DECORATION.search(source + " " + alt) or len((caption or alt).split()) < 4:
            continue
        w, h = image.get("width", ""), image.get("height", "")
        if w.isdigit() and h.isdigit() and not _useful_size(int(w), int(h)):
            continue
        alt, caption = (re.sub(r"[\ud800-\udfff\ufffe\uffff]", "", t) for t in (alt, caption))
        return ArticleImage(url, alt or caption.splitlines()[0], caption)
    return None


def _useful_size(width: int, height: int) -> bool:
    return min(width, height) >= 240 and max(width, height) / min(width, height) <= 3.5


def _encode_jpeg_bounded(image: Image.Image) -> BytesIO:
    output = BytesIO()
    for quality in (72, 60, 50):
        output = BytesIO()
        image.save(output, format="JPEG", quality=quality, optimize=True)
        if output.tell() <= MAX_PACKAGED_BYTES:
            break
    return output


def _flatten_alpha_to_rgb(image: Image.Image) -> Image.Image:
    rgba = image.convert("RGBA")
    bg = Image.new("RGB", rgba.size, (255, 255, 255))
    bg.paste(rgba, mask=rgba.getchannel("A"))
    return bg


def _encode_work(image: Image.Image, expected: str, *, grayscale: bool) -> tuple[BytesIO, str]:
    alpha = "A" in image.getbands() or "transparency" in image.info
    if grayscale:
        work = (_flatten_alpha_to_rgb(image) if alpha else image).convert("L")
        work.info.clear()
        return _encode_jpeg_bounded(work), "image/jpeg"
    if expected == "PNG":
        work = image.convert("RGBA" if alpha else "RGB")
        work.info.clear()
        out = BytesIO()
        work.save(out, format="PNG", compress_level=6)
        if out.tell() <= MAX_PACKAGED_BYTES or alpha:
            return out, "image/png"
        return _encode_jpeg_bounded(work), "image/jpeg"
    if expected == "WEBP" and alpha:
        rgba = image.convert("RGBA")
        rgba.info.clear()
        out = BytesIO()
        rgba.save(out, format="PNG", compress_level=6)
        if out.tell() <= MAX_PACKAGED_BYTES:
            return out, "image/png"
        flat = _flatten_alpha_to_rgb(rgba)
        flat.info.clear()
        return _encode_jpeg_bounded(flat), "image/jpeg"
    work = image.convert("RGB")
    work.info.clear()
    return _encode_jpeg_bounded(work), "image/jpeg"


def optimize_embedded_image(
    image: ArticleImage,
    *,
    grayscale: bool = False,
    max_dimension: int = EINK_MAX_DIMENSION,
) -> ArticleImage:
    """Re-encode an already embedded image for compact e-ink storage without re-fetching."""
    if not image.data:
        return image
    try:
        with Image.open(BytesIO(image.data)) as original:
            original.load()
            work = ImageOps.exif_transpose(original)
            if max(work.size) > max_dimension:
                work.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
            alpha = "A" in work.getbands() or "transparency" in work.info
            if not grayscale and alpha:
                return image
            out, media_type = _encode_work(work, "JPEG", grayscale=grayscale)
            if out.tell() > MAX_PACKAGED_BYTES or (not grayscale and out.tell() >= len(image.data)):
                return image
            return replace(image, data=out.getvalue(), media_type=media_type, width=work.width, height=work.height)
    except (OSError, ValueError, UnidentifiedImageError):
        return image


def prepare_image(
    candidate: ArticleImage,
    data: bytes,
    content_type: str,
    *,
    max_dimension: int = MAX_DIMENSION,
    grayscale: bool = False,
    allow_downscale_retry: bool = False,
) -> ArticleImage:
    expected = {
        "image/jpeg": "JPEG",
        "image/png": "PNG",
        "image/webp": "WEBP",
    }.get(content_type.split(";", 1)[0].strip().lower())
    if expected is None or len(data) > MAX_DOWNLOAD_BYTES:
        raise ValueError("unsupported image type or download size")
    with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as img:
        if (
            img.format != expected or img.width * img.height > MAX_PIXELS
            or not _useful_size(img.width, img.height) or getattr(img, "is_animated", False)
        ):
            raise ValueError("image format or dimensions are unsuitable")
        img.verify()
    with Image.open(BytesIO(data), formats=(expected,)) as original:
        original.load()
        base = ImageOps.exif_transpose(original)
        scales = (1.0, 0.85, 0.7, 0.6) if allow_downscale_retry else (1.0,)
        for scale in scales:
            work = base.copy()
            cap = max(240, round(max_dimension * scale))
            work.thumbnail((cap, cap), Image.Resampling.LANCZOS)
            out, media_type = _encode_work(work, expected, grayscale=grayscale)
            if out.tell() <= MAX_PACKAGED_BYTES:
                return replace(candidate, data=out.getvalue(), media_type=media_type, width=work.width, height=work.height)
    raise ValueError("resized image exceeded the package size cap")


async def _fetch_prepared_image(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    candidate: ArticleImage,
    item: Item,
    feed: FeedConfig,
    publication: PublicationConfig,
    seen_assets: set[str],
) -> ArticleImage | None:
    url = _image_url(candidate.source_url, item.canonical_url or "", feed.url, feed.trusted_image_hosts)
    if not url:
        raise ValueError("image URL is outside its publisher host")
    data, headers, _ = await fetch_bytes(client, semaphore, url, min(MAX_DOWNLOAD_BYTES, publication.max_response_bytes))
    image = prepare_image(
        candidate,
        data,
        headers.get("content-type", ""),
        max_dimension=EINK_MAX_DIMENSION if publication.grayscale_images else MAX_DIMENSION,
        grayscale=publication.grayscale_images,
    )
    if image.href in seen_assets:
        return None
    seen_assets.add(image.href)
    return image


async def embed_article_images(
    items: tuple[Item, ...], feeds: dict[str, FeedConfig], publication: PublicationConfig
) -> tuple[Item, ...]:
    timeout = httpx.Timeout(publication.read_timeout_seconds, connect=publication.connect_timeout_seconds)
    seen_urls: set[str] = set()
    seen_assets: set[str] = set()
    sem = asyncio.Semaphore(1)
    result = []
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=_IMG_HEADERS) as client:
        for item in items:
            candidate = item.image
            image = None
            if candidate and candidate.source_url not in seen_urls:
                seen_urls.add(candidate.source_url)
                try:
                    image = await _fetch_prepared_image(client, sem, candidate, item, feeds[item.source_id], publication, seen_assets)
                    if image is not None:
                        logger.info("article_image_embedded", extra={"item_key": item.key, "source_id": item.source_id})
                except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError) as error:
                    logger.warning("article_image_omitted", extra={"item_key": item.key, "source_id": item.source_id, "error": safe_error(error)})
            result.append(replace(item, image=image))
    return tuple(result)


async def embed_selected_feed_images(
    items: tuple[Item, ...],
    feeds: dict[str, FeedConfig],
    publication: PublicationConfig,
    *,
    existing_hrefs: set[str] | None = None,
) -> dict[str, ArticleImage]:
    """Fetch og:image / lead photos only for selected direct-feed items missing an image."""
    timeout = httpx.Timeout(publication.read_timeout_seconds, connect=publication.connect_timeout_seconds)
    seen_urls: set[str] = set()
    seen_assets: set[str] = set(existing_hrefs or ())
    embedded: dict[str, ArticleImage] = {}
    sem = asyncio.Semaphore(1)
    async with (
        httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": _IMG_HEADERS["User-Agent"]}) as page_client,
        httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers=_IMG_HEADERS) as img_client,
    ):
        for item in items:
            if (item.image and item.image.data) or not item.canonical_url:
                continue
            feed = feeds.get(item.source_id)
            if feed is None:
                continue
            try:
                page_bytes, _, _ = await fetch_bytes(page_client, sem, item.canonical_url, publication.max_response_bytes)
                candidate = select_image(page_bytes, item.canonical_url, feed.url, feed.trusted_image_hosts)
                if not candidate or candidate.source_url in seen_urls:
                    continue
                seen_urls.add(candidate.source_url)
                image = await _fetch_prepared_image(img_client, sem, candidate, item, feed, publication, seen_assets)
                if image is not None:
                    embedded[item.key] = image
                    logger.info("selected_article_image_embedded", extra={"item_key": item.key, "source_id": item.source_id})
            except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError) as error:
                logger.warning("selected_article_image_omitted", extra={"item_key": item.key, "source_id": item.source_id, "error": safe_error(error)})
    return embedded
