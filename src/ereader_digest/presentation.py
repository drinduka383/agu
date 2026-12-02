"""The default morning presentation; extraction and the EPUB renderer retain full code support."""
from dataclasses import replace
import html
import re

from lxml import etree, html as lxml_html

from .extract import estimate_reading_minutes
from .models import Item

_EMPHASIS = {"strong", "b", "em", "i"}
_STRONG_GROUP = {"strong", "b"}
_ITALIC_GROUP = {"em", "i"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK_CHILDREN = _HEADINGS | {"p", "div", "blockquote", "pre", "figure"}
_PROSE_BLOCKS = _HEADINGS | {"p", "li", "blockquote"}
_CODE_NOTE = "This article includes a code example in the original source."
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060]+")
_WEIRD_SPACE_RE = re.compile(r"[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000\ufeff]+")
_WORD_CHAR_RE = re.compile(r"[\w\d]", re.UNICODE)


def _clean_prose_text(value: str) -> str:
    """Fix deterministic whitespace and punctuation spacing defects without altering wording."""
    text = _ZERO_WIDTH_RE.sub("", value)
    text = _WEIRD_SPACE_RE.sub(" ", text)
    text = re.sub(r"[ \t\r\n]+", " ", text)
    text = re.sub(r" +([,;:!?%])", r"\1", text)
    text = re.sub(r" +(\.)(?!\d|\.\.)", r"\1", text)
    text = re.sub(r"([(\[{«]) +", r"\1", text)
    text = re.sub(r" +([)\]}»])", r"\1", text)
    text = re.sub(r"“ +([^”]+?) *”", lambda m: f"“{m.group(1).strip()}”", text)
    return text


def _inside_code(node: lxml_html.HtmlElement) -> bool:
    return any(anc.tag in {"pre", "code", "kbd", "samp"} for anc in (node, *node.iterancestors()))


def _normalize_prose_typography(tree: lxml_html.HtmlElement) -> None:
    """Remove HTML paste artifacts: empty spans, doubled emphasis, stray spaces, punctuation gaps."""
    # 1. Unwrap meaningless spans, redundant nested emphasis, and formatting on bare punctuation.
    for node in reversed(list(tree.iterdescendants())):
        if node.getparent() is None or _inside_code(node):
            continue
        if node.tag == "span" and not node.attrib:
            node.drop_tag()
            continue
        if node.tag in _EMPHASIS:
            group = _STRONG_GROUP if node.tag in _STRONG_GROUP else _ITALIC_GROUP
            if any(anc.tag in group for anc in node.iterancestors()):
                node.drop_tag()
                continue
            if not len(node) and not _WORD_CHAR_RE.search(node.text or ""):
                node.drop_tag()
                continue

    # 2. Move leading/trailing spaces out of inline emphasis tags (e.g. <em>word </em>next -> <em>word</em> next).
    for node in list(tree.iter(*_EMPHASIS)):
        parent = node.getparent()
        if parent is None or _inside_code(node):
            continue
        if node.text and node.text[0].isspace():
            stripped = node.text.lstrip()
            if stripped != node.text:
                node.text = stripped
                prev = node.getprevious()
                if prev is not None:
                    prev.tail = (prev.tail or "") + " "
                else:
                    parent.text = (parent.text or "") + " "
        if len(node):
            last_child = node[-1]
            if last_child.tail and last_child.tail[-1].isspace():
                last_child.tail = last_child.tail.rstrip()
                node.tail = " " + (node.tail or "")
        elif node.text and node.text[-1].isspace():
            node.text = node.text.rstrip()
            node.tail = " " + (node.tail or "")

    # 3. Normalize Unicode spaces, collapsed whitespace, and mechanical punctuation spacing in prose blocks.
    for block in tree.iter(*_PROSE_BLOCKS):
        if _inside_code(block):
            continue
        if block.text:
            block.text = _clean_prose_text(block.text)
        for child in block.iterdescendants():
            if child.tag in _PROSE_BLOCKS:
                continue
            if child.text and not _inside_code(child):
                child.text = _clean_prose_text(child.text)
            parent = child.getparent()
            if child.tail and (parent is None or not _inside_code(parent)):
                child.tail = _clean_prose_text(child.tail)

        # Collapse accidental double spaces across direct child boundaries.
        prev_ended_space = bool(block.text and block.text.endswith(" "))
        for child in block:
            if child.tag in _PROSE_BLOCKS or _inside_code(child):
                prev_ended_space = False
                continue
            if prev_ended_space and child.text and child.text.startswith(" "):
                child.text = child.text.lstrip(" ")
            child_content = child.text_content()
            if child_content.endswith(" ") and child.tail and child.tail.startswith(" "):
                child.tail = child.tail.lstrip(" ")
            prev_ended_space = bool(child.tail and child.tail.endswith(" "))

        # Trim outer whitespace on leaf prose blocks (skip container blocks holding nested blocks).
        if not any(child.tag in _PROSE_BLOCKS for child in block):
            if block.text:
                block.text = block.text.lstrip()
            if len(block):
                if block[-1].tail:
                    block[-1].tail = block[-1].tail.rstrip()
            elif block.text:
                block.text = block.text.rstrip()


def _append_inline_contents(target: lxml_html.HtmlElement, source: lxml_html.HtmlElement) -> None:
    if source.text:
        if len(target):
            target[-1].tail = (target[-1].tail or "") + source.text
        else:
            target.text = (target.text or "") + source.text
    for child in list(source):
        target.append(child)


def _flatten_lists_to_prose(tree: lxml_html.HtmlElement) -> None:
    """Convert bulleted and numbered lists into calm newspaper paragraphs."""
    for lst in reversed(list(tree.iter("ul", "ol"))):
        parent = lst.getparent()
        if parent is None:
            continue
        items = [
            child
            for child in lst
            if child.tag == "li" and (child.text_content().strip() or len(child))
        ]
        if not items:
            lst.drop_tree()
            continue

        short_phrases = (
            len(items) >= 2
            and all(
                not any(desc.tag in _BLOCK_CHILDREN for desc in li.iterdescendants())
                and len(li.text_content().split()) <= 8
                and not re.search(r"[.!?。！？][\"'”’\)\]]*$", li.text_content().strip())
                for li in items
            )
        )

        replacements: list[lxml_html.HtmlElement] = []
        if short_phrases:
            paragraph = lxml_html.Element("p")
            for index, li in enumerate(items):
                if index > 0:
                    if len(paragraph):
                        paragraph[-1].tail = (paragraph[-1].tail or "").rstrip() + "; "
                    else:
                        paragraph.text = (paragraph.text or "").rstrip() + "; "
                _append_inline_contents(paragraph, li)
            if len(paragraph):
                paragraph[-1].tail = (paragraph[-1].tail or "").rstrip() + "."
            else:
                paragraph.text = (paragraph.text or "").rstrip() + "."
            replacements.append(paragraph)
        else:
            current_p: lxml_html.HtmlElement | None = None
            current_words = 0
            for li in items:
                if any(child.tag == "p" for child in li):
                    if current_p is not None:
                        replacements.append(current_p)
                        current_p = None
                        current_words = 0
                    if (li.text or "").strip():
                        lead = lxml_html.Element("p")
                        lead.text = li.text
                        replacements.append(lead)
                    for child in list(li):
                        if child.tag == "p":
                            replacements.append(child)
                        else:
                            wrap = lxml_html.Element("p")
                            wrap.append(child)
                            replacements.append(wrap)
                else:
                    words = len(li.text_content().split())
                    if current_p is not None and current_words + words > 75 and current_words >= 30:
                        replacements.append(current_p)
                        current_p = None
                        current_words = 0
                    if current_p is None:
                        current_p = lxml_html.Element("p")
                    else:
                        if len(current_p):
                            current_p[-1].tail = (current_p[-1].tail or "").rstrip() + " "
                        else:
                            current_p.text = (current_p.text or "").rstrip() + " "
                    _append_inline_contents(current_p, li)
                    current_words += words
            if current_p is not None:
                replacements.append(current_p)

        if replacements:
            replacements[-1].tail = lst.tail
            for node in replacements:
                lst.addprevious(node)
        parent.remove(lst)


def morning_item(item: Item) -> Item:
    tree = lxml_html.fragment_fromstring(item.body_xhtml, create_parent="div")
    # Normalize whole-paragraph styling while retaining short, deliberate emphasis.
    for paragraph in tree.iter("p", "li"):
        emphasis = [n for n in paragraph.iterdescendants() if n.tag in _EMPHASIS]
        outer = [n for n in emphasis if not any(p in emphasis for p in n.iterancestors())]
        words = len(paragraph.text_content().split())
        if words >= 24 and sum(len(n.text_content().split()) for n in outer) > words * 0.6:
            for node in emphasis:
                node.drop_tag()
    for node in list(tree.iter(*_EMPHASIS)):
        if len(node.text_content().split()) >= 24 and not any(p.tag in _HEADINGS for p in node.iterancestors()):
            node.drop_tag()

    noted = False
    for code in list(tree.iter("pre")):
        if code.getparent() is None:
            continue
        figure = next((p for p in code.iterancestors() if p.tag == "figure"), None)
        only_code = figure is not None and not "".join(figure.xpath(
            ".//text()[not(ancestor::pre or ancestor::figcaption)]"
        )).strip()
        target = figure if only_code else code
        if target.getparent() is None:
            continue
        previous = target.getprevious()
        if (previous is not None and previous.tag == "p" and len(previous.text_content().split()) <= 60
                and re.match(r"(?:the following code|here is (?:a |the )?code example)\b", previous.text_content(), re.I)):
            previous.drop_tree()
        if not noted:
            note = lxml_html.Element("p", {"class": "code-note"})
            note.text = _CODE_NOTE
            target.addprevious(note)
            noted = True
        target.drop_tree()

    # Drop a redundant trailing publisher-information prompt and its bare URL.
    if len(tree) >= 2 and tree[-1].tag == tree[-2].tag == "p":
        last, previous = tree[-1], tree[-2]
        links = last.findall("a")
        prompt = re.search(r"For (?:more|additional) information\b[^.!?]*, visit:\s*$", previous.text or "", re.I)
        if (len(links) == 1 and last.text_content().strip() == links[0].get("href")
                and prompt and not len(previous)):
            previous.text = (previous.text or "")[:prompt.start()].rstrip()
            last.drop_tree()

    for link in list(tree.iter("a")):
        label = " ".join(link.text_content().split())
        parent = link.getparent()
        href = link.get("href", "")
        heading = any(p.tag in _HEADINGS for p in link.iterancestors())
        standalone = parent.tag in {"p", "div"} | _HEADINGS and parent.text_content().strip() == label
        if label.lower() in {"#", "¶", "permalink"}:
            link.drop_tree()
        elif standalone and label.lower() in {"back to top", "read more", "continue reading", "next", "previous"}:
            parent.drop_tree()
        elif not heading and ((href.startswith("mailto:") and "@" in label)
                              or (re.search(r"\b(?:form|register|registration|rsvp)\b", label, re.I)
                                  and re.search(r"\b(?:register|registration|rsvp)\b", parent.text_content(), re.I))):
            continue
        else:
            if label.lower() in {"here", "this link"}:
                link.clear(keep_tail=True)
                link.text = "in the original source"
            link.drop_tag()
    _flatten_lists_to_prose(tree)
    _normalize_prose_typography(tree)
    for node in reversed(list(tree.iterdescendants())):
        if node.tag not in {"br", "hr"} and not node.text_content().strip() and not len(node):
            node.drop_tree()
    while len(tree) and tree[0].tag == "br" and not (tree.text or "").strip():
        tail = tree[0].tail or ""
        tree.remove(tree[0])
        tree.text = (tree.text or "") + tail
    while len(tree) and tree[-1].tag == "br" and not (tree[-1].tail or "").strip():
        tree.remove(tree[-1])
    # Drop a leading heading that merely repeats the article headline verbatim (common in extracted pages).
    norm_title = " ".join(item.title.split()).casefold()
    if norm_title and len(tree):
        for lead_idx in range(min(2, len(tree))):
            node = tree[lead_idx]
            if node.tag in _HEADINGS and " ".join(node.text_content().split()).casefold() == norm_title:
                node.drop_tree()
                break
    body = html.escape(tree.text or "") + "".join(etree.tostring(n, encoding="unicode", method="xml") for n in tree)
    caption = html.escape(item.image.caption) if item.image and item.image.data else ""
    return replace(item, body_xhtml=body, estimated_reading_minutes=estimate_reading_minutes(body + " " + caption))
