"""The default morning presentation; extraction and the EPUB renderer retain full code support."""
from dataclasses import replace
import html
import re

from lxml import etree, html as lxml_html

from .extract import estimate_reading_minutes
from .models import Item

_EMPHASIS = {"strong", "b", "em", "i"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK_CHILDREN = _HEADINGS | {"p", "div", "blockquote", "pre", "figure"}
_CODE_NOTE = "This article includes a code example in the original source."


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
    for node in reversed(list(tree.iterdescendants())):
        if node.tag not in {"br", "hr"} and not node.text_content().strip() and not len(node):
            node.drop_tree()
    while len(tree) and tree[0].tag == "br" and not (tree.text or "").strip():
        tail = tree[0].tail or ""
        tree.remove(tree[0])
        tree.text = (tree.text or "") + tail
    while len(tree) and tree[-1].tag == "br" and not (tree[-1].tail or "").strip():
        tree.remove(tree[-1])
    body = html.escape(tree.text or "") + "".join(etree.tostring(n, encoding="unicode", method="xml") for n in tree)
    caption = html.escape(item.image.caption) if item.image and item.image.data else ""
    return replace(item, body_xhtml=body, estimated_reading_minutes=estimate_reading_minutes(body + " " + caption))
