from __future__ import annotations

import asyncio
import html
import logging
import re
from dataclasses import replace
from urllib.parse import urljoin, urlsplit

import httpx
import trafilatura
from lxml import etree, html as lxml_html

from .http_client import fetch_bytes, safe_error
from .images import select_image
from .models import FeedConfig, Item, PublicationConfig
from .reading_time import estimate_reading_minutes as _estimate_reading_minutes

logger = logging.getLogger(__name__)
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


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
        headers={"User-Agent": "agu/0.1 (+local personal reader)"},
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
    existing_len = len(_xhtml_text(item.body_xhtml))
    if item.has_full_feed_content or existing_len >= 1200:
        return item, 0
    try:
        body, _, _ = await fetch_bytes(
            client, semaphore, item.canonical_url, publication.max_response_bytes
        )
        body_xhtml = article_to_xhtml(body, item.canonical_url)
        extracted_len = len(_xhtml_text(body_xhtml)) if body_xhtml else 0
        if not body_xhtml or extracted_len < 80 or (existing_len >= 120 and extracted_len <= existing_len):
            raise ValueError("article extraction returned too little text")
        logger.info(
            "article_extracted", extra={"source_id": item.source_id, "item_key": item.key}
        )
        return replace(
            item,
            body_xhtml=body_xhtml,
            estimated_reading_minutes=estimate_reading_minutes(body_xhtml),
            image=item.image or select_image(
                body, item.canonical_url, feed.url, feed.trusted_image_hosts,
            ),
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


def article_to_xhtml(value: bytes, base_url: str) -> str:
    tree = trafilatura.load_html(value)
    if tree is None:
        return ""
    # Remove media/captions before extraction can lose their association.
    _remove_unwanted(tree)
    extracted = trafilatura.extract(
        tree, url=base_url, output_format="xml", include_formatting=True,
        include_links=True, include_comments=False, include_tables=False,
        favor_precision=True,
    )
    if not extracted:
        return ""
    body = etree.fromstring(extracted.encode()).find("main")
    if body is None:
        return ""
    # XML retains inline vs block context; Trafilatura's HTML maps both to pre.
    for node in list(body.iterdescendants()):
        tag = node.tag
        if tag == "head":
            node.tag = node.get("rend", "h3")
        elif tag == "hi":
            node.tag = {"#b": "strong", "#i": "em", "#u": "u",
                        "#t": "code", "#sub": "sub", "#sup": "sup"}.get(node.get("rend"), "span")
        elif tag == "ref":
            node.tag = "a"
            node.set("href", node.get("target", ""))
        elif tag == "list":
            node.tag = "ol" if node.get("rend") == "ol" else "ul"
        elif tag == "code" and node.getparent().tag in {"main", "blockquote"}:
            node.tag = "pre"
        else:
            node.tag = {"item": "li", "quote": "blockquote", "lb": "br"}.get(tag, tag)
    return clean_to_xhtml(etree.tostring(body, encoding="unicode"), base_url)


def clean_to_xhtml(value: str, base_url: str | None = None) -> str:
    if not value.strip():
        return "<p>No article text was provided by this feed.</p>"
    # XML 1.0 cannot represent these characters, even as numeric references.
    value = _INVALID_XML.sub("", value)
    if not re.search(r"<[a-zA-Z!/]", value):
        value = text_to_xhtml(value)
    tree = lxml_html.fragment_fromstring(
        value, create_parent="div", parser=lxml_html.HTMLParser(remove_comments=True)
    )
    _remove_unwanted(tree)
    for node in tree.iter():
        if node.text:
            node.text = _INVALID_XML.sub("", node.text)
        if node.tail:
            node.tail = _INVALID_XML.sub("", node.tail)
    headings = [int(n.tag[1]) for n in tree.iter() if n.tag in _HEADINGS]
    heading_offset = 3 - min(headings) if headings else 0
    for node in list(tree.iterdescendants()):
        tag = node.tag
        href = _safe_href(node.get("href", ""), base_url) if tag == "a" else None
        ordinal = node.get("start" if tag == "ol" else "value", "")
        reversed_list = tag == "ol" and "reversed" in node.attrib
        node.attrib.clear()
        if tag not in _ALLOWED:
            node.drop_tag()
        elif tag == "a":
            if href:
                node.set("href", href)
            else:
                node.drop_tag()
        elif tag in _HEADINGS:
            node.tag = f"h{min(6, int(tag[1]) + heading_offset)}"
        elif tag in {"ol", "li"}:
            if re.fullmatch(r"-?[0-9]{1,9}", ordinal):
                node.set("start" if tag == "ol" else "value", ordinal)
            if reversed_list:
                node.set("reversed", "reversed")
    for node in tree.xpath(".//pre[not(ancestor::pre)]"):
        for br in node.iter("br"):
            br.tail = "\n" + (br.tail or "")
        text = "".join(node.itertext())
        node.text = None
        for child in list(node):
            node.remove(child)
        etree.SubElement(node, "code").text = text
    _prune_empty(tree)
    _trim_trailing_boilerplate(tree)
    _prune_empty(tree)
    for node in tree:
        if node.tag in _BLOCKS | {"ol", "ul"} and not (node.tail or "").strip():
            node.tail = "\n"
    result = (html.escape(tree.text or "") + "".join(
        etree.tostring(node, encoding="unicode", method="xml") for node in tree
    )).strip()
    return result if _xhtml_text(result) else "<p>No readable article text was provided by this feed.</p>"


def text_to_xhtml(value: str) -> str:
    paragraphs = [re.sub(r"\s+", " ", part).strip() for part in value.splitlines()]
    paragraphs = [part for part in paragraphs if part]
    if not paragraphs:
        paragraphs = ["No readable article text was provided by this feed."]
    return "\n".join(f"<p>{html.escape(part)}</p>" for part in paragraphs)


def estimate_reading_minutes(body_xhtml: str) -> int:
    return _estimate_reading_minutes(body_xhtml)


def _xhtml_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = _HEADINGS | {"p", "div", "li", "blockquote", "pre", "figure"}
_ALLOWED = _BLOCKS | {"ul", "ol", "figcaption", "br", "hr", "a", "em", "strong",
                       "b", "i", "u", "s", "sub", "sup", "code", "kbd", "samp", "span", "cite"}
_SKIP = {"script", "style", "noscript", "svg", "math", "iframe", "object", "embed",
         "template", "form", "input", "button", "select", "textarea", "nav", "head",
         "img", "picture", "video", "audio", "canvas", "source", "track"}


def _remove_unwanted(tree: lxml_html.HtmlElement) -> None:
    for node in list(tree.iterdescendants()):
        if not isinstance(node.tag, str):
            continue
        classes = set(node.get("class", "").split())
        if (node.tag in _SKIP or "hidden" in node.attrib
                or node.get("aria-hidden", "").lower() == "true"
                or node.get("role") in {"navigation", "button"}
                or classes & {"wp-caption-text", "image-caption", "figure-caption", "social-icons"}):
            node.drop_tree()
    for figure in list(tree.iter("figure")):
        content = figure.xpath(".//text()[not(ancestor::figcaption)]")
        if not "".join(content).strip():
            figure.drop_tree()
    for caption in list(tree.iter("figcaption")):
        if caption.getparent().tag != "figure":
            caption.drop_tree()


def _safe_href(value: str, base_url: str | None) -> str | None:
    if not value or re.search(r"[\x00-\x20\x7f]", value.strip()) or _INVALID_XML.search(value):
        return None
    try:
        url = urljoin(base_url or "", value.strip())
        parts = urlsplit(url)
        if parts.scheme == "mailto" and parts.path and not parts.netloc:
            return url
        if parts.scheme in {"http", "https"} and parts.hostname and not parts.username and not parts.password:
            _ = parts.port
            return url
    except ValueError:
        pass
    return None


def _prune_empty(tree: lxml_html.HtmlElement) -> None:
    for node in reversed(list(tree.iterdescendants())):
        if node.tag not in {"br", "hr"} and not node.text_content().strip() and not len(node):
            node.drop_tree()


def _trim_trailing_boilerplate(tree: lxml_html.HtmlElement) -> None:
    blocks = [n for n in tree.iterdescendants() if n.tag in _BLOCKS
              and not any(c.tag in _BLOCKS for c in n.iterdescendants())]
    def text(node: lxml_html.HtmlElement) -> str:
        return " ".join(" ".join(node.itertext()).split())

    def protected(node: lxml_html.HtmlElement) -> bool:
        return any(n.tag in {"pre", "blockquote", "figure"} for n in (node, *node.iterancestors()))

    # ponytail: English, corroborated suffixes only; expand with real failure fixtures.
    while blocks:
        last = blocks[-1]
        value = text(last)
        newsletter = (
            re.fullmatch(r"(?:subscribe to|sign up for) (?:our |the )?(?:daily |weekly )?newsletter[.!]?", value, re.I)
            or (value.lower().startswith("to receive ")
                and all(w in value.lower() for w in ("email", "subscribe", "unsubscribe"))
                and value.lower().count("in the subject line") == 2)
        )
        syndication = (re.fullmatch(r"The post .+ appeared first on .+\.", value)
                       and len(last.findall(".//a")) >= 2)
        if protected(last) or len(value) > 500 or not (newsletter or syndication):
            break
        blocks.pop().drop_tree()

    labels = {"share", "share this article", "share this story", "details", "article details",
              "last updated", "location", "related terms", "tags", "categories"}
    suffix = []
    for node in reversed(blocks):
        value = text(node).lower()
        if (len(value) > 80 or len(value.split()) > 10 or re.search(r"[.!?]", value)
                or protected(node)):
            break
        suffix.append(node)
    for node in reversed(suffix):
        tail = blocks[blocks.index(node):]
        if text(node).lower() in {"share", "share this article", "share this story", "details", "article details"} and len({text(n).lower() for n in tail} & labels) >= 3:
            for removed in tail:
                removed.drop_tree()
            blocks = blocks[:blocks.index(node)]
            break

    for index, node in enumerate(blocks):
        if protected(node) or text(node).lower() not in {"-end-", "###", "media contact", "media contacts", "press contact", "press contacts"}:
            continue
        tail = blocks[index + 1:]
        contact = " ".join(text(n) for n in tail)
        if (1 <= len(tail) <= 6 and all(
                not protected(n) and len(text(n)) <= 300
                and all(len(line.strip()) <= 100 and not re.search(r"[.!?](?:\s|$)", line.strip())
                        for line in n.itertext()) for n in tail)
                and re.search(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", contact)
                and re.search(r"\b\d{3}[-. )]+\d{3}[-. ]+\d{4}\b", contact)):
            for removed in blocks[index:]:
                removed.drop_tree()
            break
