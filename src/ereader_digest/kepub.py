"""Pure-Python EPUB 3 -> Kobo KePub transformation for accurate per-screen pagination.

Canonical editions stored on disk remain clean, standards-compliant EPUB 3.3 files.
When serving over Kobo Sync, ``epub_to_kepub_bytes`` injects Kobo's standard structural
wrappers (``div#book-columns > div#book-inner``) and sentence-level ``span.koboSpan``
markers so Kobo Nickel's ACCESS WebKit engine calculates real per-screen page counts,
chapter progress, highlights, and bookmarks without requiring external binaries.
"""
from __future__ import annotations

from io import BytesIO
from pathlib import PurePosixPath
import re
import zipfile

from lxml import etree

_XHTML_NS = "http://www.w3.org/1999/xhtml"
_OPF_NS = "http://www.idpf.org/2007/opf"
_CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

_SKIP_TAGS = frozenset({
    "script", "style", "pre", "code", "kbd", "samp", "svg", "math", "title", "head",
})
_BLOCK_TAGS = frozenset({
    "p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "figcaption",
    "td", "th", "dt", "dd",
})
# Split after sentence-ending punctuation plus trailing whitespace, keeping spaces inside
# the preceding span so adjacent spans never lose inter-sentence spacing.
_SENTENCE_CHUNK = re.compile(r'.+?(?:[.!?。！？]["\'”’»)\]]*\s+|$)', re.S)


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def _split_segments(text: str) -> list[str]:
    if not text or not text.strip():
        return []
    parts = [match.group(0) for match in _SENTENCE_CHUNK.finditer(text) if match.group(0)]
    if not parts:
        return [text]
    # Merge any trailing whitespace-only fragment onto the preceding segment so
    # whitespace is preserved verbatim without creating empty spans.
    merged: list[str] = []
    for part in parts:
        if not part.strip() and merged:
            merged[-1] += part
        else:
            merged.append(part)
    return merged


def _make_kobo_span(ns: str | None, para_idx: int, seg_idx: int, text: str | None = None) -> etree._Element:
    tag = f"{{{ns}}}span" if ns else "span"
    span = etree.Element(tag, {"class": "koboSpan", "id": f"kobo.{para_idx}.{seg_idx}"})
    if text is not None:
        span.text = text
    return span


def transform_xhtml_to_kepub(raw_xhtml: bytes) -> bytes:
    """Inject Kobo book-columns/book-inner wrappers and koboSpan markers into one XHTML doc."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
    root = etree.fromstring(raw_xhtml, parser=parser)
    ns = _XHTML_NS if root.tag.startswith(f"{{{_XHTML_NS}}}") else None
    body_tag = f"{{{ns}}}body" if ns else "body"
    body = root.find(body_tag)
    if body is None:
        return raw_xhtml

    # Skip fixed/SVG cover pages and already-converted KePub documents.
    svg_tag = "{http://www.w3.org/2000/svg}svg"
    if body.find(f".//{svg_tag}") is not None or body.find(".//svg") is not None:
        return raw_xhtml
    if body.xpath(".//*[@id='book-columns']"):
        return raw_xhtml

    div_tag = f"{{{ns}}}div" if ns else "div"
    book_columns = etree.Element(div_tag, {"id": "book-columns"})
    book_inner = etree.SubElement(book_columns, div_tag, {"id": "book-inner"})

    existing_children = list(body)
    body_text = body.text
    body.text = None
    if body_text and body_text.strip():
        book_inner.text = body_text
    for child in existing_children:
        body.remove(child)
        book_inner.append(child)
    body.append(book_columns)

    para_counter = [0]
    seg_counter = [0]

    def _next_span_id() -> tuple[int, int]:
        if para_counter[0] == 0:
            para_counter[0] = 1
        seg_counter[0] += 1
        return para_counter[0], seg_counter[0]

    def _wrap_text(text: str) -> list[etree._Element]:
        spans: list[etree._Element] = []
        for segment in _split_segments(text):
            p_idx, s_idx = _next_span_id()
            spans.append(_make_kobo_span(ns, p_idx, s_idx, segment))
        return spans

    def _walk(element: etree._Element) -> None:
        local = _local_name(element.tag)
        if local in _SKIP_TAGS:
            return
        if local == "span" and "koboSpan" in (element.get("class") or "").split():
            return

        if local in _BLOCK_TAGS:
            para_counter[0] += 1
            seg_counter[0] = 0

        children = list(element)
        leading_text = element.text
        insert_pos = 0
        if leading_text and leading_text.strip():
            element.text = None
            for span in _wrap_text(leading_text):
                element.insert(insert_pos, span)
                insert_pos += 1

        for child in children:
            child_local = _local_name(child.tag)
            child_tail = child.tail

            if child_local == "img":
                child.tail = None
                idx = list(element).index(child)
                p_idx, s_idx = _next_span_id()
                wrapper = _make_kobo_span(ns, p_idx, s_idx)
                element.remove(child)
                wrapper.append(child)
                element.insert(idx, wrapper)
                anchor = wrapper
            else:
                _walk(child)
                anchor = child

            if child_tail and child_tail.strip():
                anchor.tail = None
                idx = list(element).index(anchor) + 1
                for span in _wrap_text(child_tail):
                    element.insert(idx, span)
                    idx += 1
            elif child_tail is not None:
                anchor.tail = child_tail

    _walk(book_inner)
    return etree.tostring(root, encoding="utf-8", xml_declaration=True)


def _reflowable_spine_paths(archive: zipfile.ZipFile) -> set[str]:
    """Identify reflowable XHTML spine documents (excluding nav and SVG cover pages)."""
    try:
        container = etree.fromstring(archive.read("META-INF/container.xml"))
    except (KeyError, etree.XMLSyntaxError):
        return set()
    rootfile = container.find(f".//{{{_CONTAINER_NS}}}rootfile")
    if rootfile is None or not rootfile.get("full-path"):
        return set()
    opf_path = PurePosixPath(rootfile.get("full-path", ""))
    try:
        opf = etree.fromstring(archive.read(opf_path.as_posix()))
    except (KeyError, etree.XMLSyntaxError):
        return set()

    manifest: dict[str, tuple[str, str, set[str]]] = {}
    for item in opf.findall(f".//{{{_OPF_NS}}}manifest/{{{_OPF_NS}}}item"):
        item_id = item.get("id") or ""
        href = item.get("href") or ""
        media_type = item.get("media-type") or ""
        props = set((item.get("properties") or "").split())
        if item_id and href:
            resolved = (opf_path.parent / href).as_posix()
            manifest[item_id] = (resolved, media_type, props)

    targets: set[str] = set()
    for itemref in opf.findall(f".//{{{_OPF_NS}}}spine/{{{_OPF_NS}}}itemref"):
        idref = itemref.get("idref") or ""
        entry = manifest.get(idref)
        if entry is None:
            continue
        resolved, media_type, props = entry
        if media_type != "application/xhtml+xml":
            continue
        if "nav" in props or "svg" in props:
            continue
        targets.add(resolved)
    return targets


def epub_to_kepub_bytes(epub_bytes: bytes) -> bytes:
    """Convert an EPUB 3 archive in memory into a Kobo KePub archive."""
    src_buf = BytesIO(epub_bytes)
    out_buf = BytesIO()
    with zipfile.ZipFile(src_buf, "r") as zin:
        targets = _reflowable_spine_paths(zin)
        with zipfile.ZipFile(out_buf, "w") as zout:
            infos = zin.infolist()
            # Ensure mimetype is always first and uncompressed per EPUB/OCF spec.
            ordered = [i for i in infos if i.filename == "mimetype"] + [
                i for i in infos if i.filename != "mimetype"
            ]
            for info in ordered:
                data = zin.read(info.filename)
                if info.filename in targets:
                    try:
                        data = transform_xhtml_to_kepub(data)
                    except etree.XMLSyntaxError:
                        pass
                new_info = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
                new_info.compress_type = (
                    zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
                )
                zout.writestr(new_info, data)
    return out_buf.getvalue()
