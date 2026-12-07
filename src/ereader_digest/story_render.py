"""Clean, overfit-free structured Story rendering, math formatting, and profile relevance."""
from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
import hashlib
import html
import re
from typing import Any
from urllib.parse import urlsplit

from .discovery import Signal, TextIndex, has_term_indexed, profile_topic_matches, terms as profile_terms
from .models import (
    Item,
    PresentationOption,
    ReaderProfile,
    Story,
    StoryContentBlock,
    StoryProvenance,
)
from .reading_time import effective_word_count, estimate_reading_seconds, plain_text

_NAVIGATION_TITLE_LIMIT = 56
_NAVIGATION_TRAILING_WORDS = frozenset({
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "via", "with",
})
_LATEX_FORMATTING = {"emph": "em", "textit": "em", "textbf": "strong", "texttt": "code"}
_GREEK_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "varepsilon": "ϵ", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ",
    "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "ϕ",
    "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ",
    "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
_MATH_SYMBOLS = {
    "%": "%", "times": "×", "cdot": "·", "pm": "±", "leq": "≤",
    "geq": "≥", "neq": "≠", "approx": "≈", "infty": "∞", "to": "→",
}
_MATH_OPERATOR_SYMBOLS = frozenset({"×", "·", "±", "≤", "≥", "≠", "≈", "→"})
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s<>\"']+", re.I)
_DANGLING_CITATION_RE = re.compile(r"\s*\[[A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,}#\d+\]")
_WEIRD_SPACE_RE = re.compile(r"[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000\ufeff]+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060]+")
_AI_MECHANISM = re.compile(
    r"\b(?:agentic|algorithm|architecture|benchmark|compiler|dataset|diffusion|distillation|embodied|"
    r"fine[- ]tun(?:e|ed|ing)|gpu|inference|interpretability|latency|lora|machine learning|model training|"
    r"model weights|multimodal|neural network|npu|open[- ]weight|parameter|pretrain(?:ed|ing)?|"
    r"quantiz(?:ation|ed)|reasoning model|rlhf|robot learning|tokenizer|tpu|transformer|vram)\b",
    re.I,
)


def has_ai_mechanism(text: str, title: str = "") -> bool:
    """Require technical AI mechanism in the headline or >=2 distinct mechanisms in the body."""
    if title and _AI_MECHANISM.search(title):
        return True
    matches = {match.group(0).casefold() for match in _AI_MECHANISM.finditer(text)}
    return len(matches) >= 2
_QUANTITATIVE = re.compile(r"\b\d[\d,.]*(?:%|°[CF]?|\s*(?:ms|s|hz|khz|mhz|ghz|mm|cm|m|kg|nm|gb|tb))?\b", re.I)
_SOURCE_LABELS = {
    "prishtinainsight.com": "Prishtina Insight",
    "telegrafi.com": "Telegrafi",
    "rferl.org": "RFE/RL",
    "evropaelire.org": "Radio Evropa e Lirë",
    "kallxo.com": "KALLXO.com",
    "science.nasa.gov": "NASA",
    "phys.org": "Phys.org",
    "theverge.com": "The Verge",
}
_LATEX_SPECIAL_RE = re.compile(r"[\\$]")
_POINT_LABEL_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9 .%/-]{1,36}):\s+(.+)$", re.S)
_ABSTRACT_PROVIDERS = frozenset({"arxiv", "pubmed", "openalex", "eric", "plos"})
_WS_RE = re.compile(r"[ \t]+")
_PUNCT_BEFORE_RE = re.compile(r" +([,;:!?%])")
_DOT_BEFORE_RE = re.compile(r" +(\.)(?!\d|\.\.)")
_OPEN_BRACKET_RE = re.compile(r"([(\[{«]) +")
_CLOSE_BRACKET_RE = re.compile(r" +([)\]}»])")
_CURLY_QUOTE_RE = re.compile(r"“ +([^”]+?) *”")
_TRAILING_MATH_OP = frozenset("+-*/,;:")


@lru_cache(maxsize=512)
def _exclusion_pattern(folded: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(folded)}s?(?!\w)")


def matches_exclusion_term(term: str, content: str) -> bool:
    """Case-insensitive word-boundary exclusion for Latin scripts and substring matching for CJK."""
    folded = (term or "").strip().casefold()
    if not folded or not content:
        return False
    haystack = content.lower() if content.isascii() else content.casefold()
    if any("\u3400" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af" for ch in folded):
        return folded in haystack
    return bool(_exclusion_pattern(folded).search(haystack))


def navigation_title(title: str) -> str | None:
    """Create a faithful, word-safe TOC label for long headlines without slicing words."""
    if len(title) <= _NAVIGATION_TITLE_LIMIT:
        return None
    value = title.rstrip(".")
    first_word = value.split()[0] if value.split() else value
    if len(first_word) >= _NAVIGATION_TITLE_LIMIT:
        return f"{first_word}…"
    clipped = value[: _NAVIGATION_TITLE_LIMIT - 1].rsplit(" ", 1)[0].rstrip(" ,:;—-")
    while clipped and clipped.split()[-1].casefold() in _NAVIGATION_TRAILING_WORDS:
        clipped = clipped.rsplit(" ", 1)[0].rstrip(" ,:;—-")
    if not clipped:
        return f"{first_word}…"
    return f"{clipped}…"


def _closing_brace(value: str, start: int) -> int | None:
    depth = 0
    index = start
    while index < len(value):
        if value[index] == "\\":
            index += 2
            continue
        if value[index] == "{":
            depth += 1
        elif value[index] == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return None


def _math_atom(value: str, start: int) -> tuple[str, int] | None:
    if start >= len(value):
        return None
    if value[start] == "\\":
        command = re.match(r"\\([A-Za-z]+|.)", value[start:])
        if not command:
            return None
        symbol = _GREEK_SYMBOLS.get(command.group(1), _MATH_SYMBOLS.get(command.group(1)))
        return (html.escape(symbol), start + command.end()) if symbol else None
    if value[start] == "{":
        end = _closing_brace(value, start)
        if end is None:
            return None
        rendered = _simple_math_xhtml(value[start + 1 : end])
        return (rendered, end + 1) if rendered is not None else None
    if value[start].isalnum():
        end = start + 1
        while end < len(value) and value[end].isalnum():
            end += 1
        return html.escape(value[start:end]), end
    return None


def _simple_math_xhtml(value: str) -> str | None:
    output: list[str] = []
    index = 0
    has_base = False
    previous_value = False
    while index < len(value):
        char = value[index]
        if char.isspace():
            next_index = index + 1
            while next_index < len(value) and value[next_index].isspace():
                next_index += 1
            if (
                previous_value
                and next_index < len(value)
                and (value[next_index].isalnum() or value[next_index] in "\\([{")
            ):
                return None
            output.append(" ")
            index += 1
            continue
        if char in "_^":
            atom = _math_atom(value, index + 1)
            if atom is None or (char == "_" and not has_base):
                return None
            tag = "sub" if char == "_" else "sup"
            output.append(f"<{tag}>{atom[0]}</{tag}>")
            index = atom[1]
            has_base = True
            previous_value = True
            continue
        if char in "()[]{}.,=+-*/|":
            output.append(html.escape(char))
            index += 1
            has_base = char in ")]}."
            previous_value = char in ")]}"
            continue
        atom = _math_atom(value, index)
        if atom is None:
            return None
        output.append(atom[0])
        index = atom[1]
        has_base = True
        previous_value = atom[0] not in _MATH_OPERATOR_SYMBOLS
    return "".join(output)


def _looks_like_latex_math(expression: str) -> bool:
    stripped = expression.strip()
    if not stripped or stripped[-1] in _TRAILING_MATH_OP:
        return False
    if any(ch in stripped for ch in "\\_^="):
        return True
    # Pure numeric/currency spans like "$5-$10" or "$100$" are not LaTeX formulas.
    return any(ch.isalpha() for ch in stripped)


def _latex_inline_xhtml(value: str) -> str:
    if "\\" not in value and "$" not in value:
        return html.escape(value)
    output: list[str] = []
    index = 0
    length = len(value)
    while index < length:
        hit = _LATEX_SPECIAL_RE.search(value, index)
        if hit is None:
            output.append(html.escape(value[index:]))
            break
        pos = hit.start()
        if pos > index:
            output.append(html.escape(value[index:pos]))
        index = pos
        if value.startswith(r"\%", index):
            output.append("%")
            index += 2
            continue
        if value[index] == "\\":
            command = re.match(r"\\(emph|textit|textbf|texttt)\{", value[index:])
            if command:
                group_start = index + command.end() - 1
                group_end = _closing_brace(value, group_start)
                if group_end is not None:
                    tag = _LATEX_FORMATTING[command.group(1)]
                    body = _latex_inline_xhtml(value[group_start + 1 : group_end])
                    output.append(f"<{tag}>{body}</{tag}>")
                    index = group_end + 1
                    continue
        if value[index] == "$":
            end = value.find("$", index + 1)
            if end >= 0:
                expression = value[index + 1 : end]
                if _looks_like_latex_math(expression):
                    rendered = _simple_math_xhtml(expression)
                    if rendered is not None:
                        output.append(rendered)
                        index = end + 1
                        continue
                    if "\\" in expression or re.search(r"[_^]", expression):
                        output.append(f'<code class="math-fallback">{html.escape(value[index : end + 1])}</code>')
                        index = end + 1
                        continue
        output.append(html.escape(value[index]))
        index += 1
    return "".join(output)


def _source_label(item: Item) -> str:
    host = (urlsplit(item.canonical_url or "").hostname or "").lower().removeprefix("www.")
    if host in _SOURCE_LABELS:
        return _SOURCE_LABELS[host]
    return item.source_name or host or "Source"


def _unique_story_sources(story: Story) -> list[Item]:
    unique: list[Item] = []
    seen_hosts: set[str] = set()
    for item in story.source_items:
        if not item.canonical_url:
            continue
        host = (urlsplit(item.canonical_url).hostname or "").lower().removeprefix("www.")
        if host in seen_hosts:
            continue
        seen_hosts.add(host)
        unique.append(item)
    return unique


def story_source_label(story: Story, provider_kind: str) -> str:
    """Direct, transparent reader-facing provenance label (brief vs abstract vs direct source)."""
    provider = story.provenance[0].source_system if story.provenance else provider_kind
    unique = _unique_story_sources(story)
    lead_item = unique[0] if unique else (story.source_items[0] if story.source_items else None)
    lead = _source_label(lead_item) if lead_item is not None else provider
    if provider_kind == "kagi":
        extra = max(0, len(unique) - 1)
        if lead and lead.casefold() != "kagi":
            return f"Kagi brief · {lead} (+{extra})" if extra > 0 else f"Kagi brief · {lead}"
        return "Kagi brief"
    if provider_kind == "research" and provider.casefold() in _ABSTRACT_PROVIDERS:
        if "abstract" not in lead.casefold():
            return f"{lead} abstract"
    return lead


def _plos_attribution(story: Story) -> str:
    for prov in story.provenance:
        if prov.source_system != "plos":
            continue
        meta = dict(prov.record_metadata)
        journal = meta.get("journal_name") or "PLOS"
        doi = meta.get("doi") or ""
        license_name = meta.get("license_identity") or "CC BY 4.0"
        license_url = meta.get("license_url") or "https://creativecommons.org/licenses/by/4.0/"
        doi_part = f" · DOI: {html.escape(doi)}" if doi else ""
        return (
            f'<p class="meta">Source: {html.escape(journal)}{doi_part} · '
            f'<a href="{html.escape(license_url, quote=True)}">{html.escape(license_name)}</a></p>'
        )
    return ""


def _clean_block_string(raw: str) -> str:
    cleaned = _ZERO_WIDTH_RE.sub("", raw)
    cleaned = _WEIRD_SPACE_RE.sub(" ", cleaned)
    cleaned = _DANGLING_CITATION_RE.sub("", cleaned)
    cleaned = _WS_RE.sub(" ", cleaned)
    cleaned = _PUNCT_BEFORE_RE.sub(r"\1", cleaned)
    cleaned = _DOT_BEFORE_RE.sub(r"\1", cleaned)
    cleaned = _OPEN_BRACKET_RE.sub(r"\1", cleaned)
    cleaned = _CLOSE_BRACKET_RE.sub(r"\1", cleaned)
    cleaned = _CURLY_QUOTE_RE.sub(lambda m: f"“{m.group(1).strip()}”", cleaned)
    return cleaned.strip()


def _render_block_text(block: StoryContentBlock, sources: dict[str, Item]) -> str:
    for citation in block.citations:
        item = sources.get(citation.source_item_key)
        if item is None or not item.canonical_url:
            raise ValueError(f"citation refers to missing source Item: {citation.source_item_key}")
    return _latex_inline_xhtml(_clean_block_string(block.text))


def _render_point_xhtml(block: StoryContentBlock, sources: dict[str, Item]) -> str:
    for citation in block.citations:
        item = sources.get(citation.source_item_key)
        if item is None or not item.canonical_url:
            raise ValueError(f"citation refers to missing source Item: {citation.source_item_key}")
    cleaned = _clean_block_string(block.text)
    match = _POINT_LABEL_RE.match(cleaned)
    if match:
        label, rest = match.group(1).strip(), match.group(2).strip()
        if label.casefold() not in {"http", "https"} and len(label.split()) <= 4:
            return f"<strong>{_latex_inline_xhtml(label)}:</strong> {_latex_inline_xhtml(rest)}"
    return _latex_inline_xhtml(cleaned)


_QUICK_WORD_RE = re.compile(r"\w{3,}")


def _quick_tokens(text: str) -> frozenset[str]:
    lowered = text.lower() if text.isascii() else text.casefold()
    return frozenset(_QUICK_WORD_RE.findall(lowered))


def _overlaps_existing(tokens: frozenset[str], seen_sets: list[frozenset[str]]) -> bool:
    if len(tokens) < 4:
        return False
    for prior in seen_sets:
        if len(prior) < 4:
            continue
        if len(tokens & prior) / len(tokens) >= 0.85:
            return True
    return False


def render_story_xhtml(story: Story) -> str:
    """Render a structured Story with lead summary, deduplicated scannable points, and provenance."""
    sources = {item.key: item for item in story.source_items}
    blocks = [block for block in story.content_blocks if block.kind != "sources" and block.text.strip()]
    output: list[str] = []
    seen_token_sets: list[frozenset[str]] = []

    for block in blocks:
        if block.kind == "summary":
            rendered = _render_block_text(block, sources)
            label = f"<strong>{html.escape(block.heading)}:</strong> " if block.heading else ""
            output.append(f'<p class="summary">{label}{rendered}</p>')
            seen_token_sets.append(_quick_tokens(block.text))

    def _novel_blocks(kind: str) -> list[StoryContentBlock]:
        kept: list[StoryContentBlock] = []
        for block in blocks:
            if block.kind != kind:
                continue
            toks = _quick_tokens(block.text)
            if _overlaps_existing(toks, seen_token_sets):
                continue
            seen_token_sets.append(toks)
            kept.append(block)
        return kept

    technical = _novel_blocks("technical_detail")
    if technical:
        items_html = "".join(f"<li>{_render_point_xhtml(b, sources)}</li>" for b in technical)
        output.append(f'<section><h3 class="editorial-label">Technical details</h3><ul>{items_html}</ul></section>')

    scientific = _novel_blocks("scientific_detail")
    if scientific:
        items_html = "".join(f"<li>{_render_point_xhtml(b, sources)}</li>" for b in scientific)
        output.append(f'<section><h3 class="editorial-label">Scientific significance</h3><ul>{items_html}</ul></section>')

    talking = _novel_blocks("talking_point")
    if talking:
        items_html = "".join(f"<li>{_render_point_xhtml(b, sources)}</li>" for b in talking)
        output.append(f'<ul class="key-facts">{items_html}</ul>')

    for block in blocks:
        if block.kind == "quote":
            output.append(f"<blockquote><p>{_render_block_text(block, sources)}</p></blockquote>")

    timeline = [block for block in blocks if block.kind == "timeline"]
    if timeline:
        tl_items: list[str] = []
        for block in timeline:
            date_label = html.escape(block.display_date or "")
            date_attr = f' datetime="{html.escape(block.iso_date, quote=True)}"' if block.iso_date else ""
            when = f"<time{date_attr}>{date_label}</time> — " if date_label else ""
            tl_items.append(f"<li>{when}{_render_block_text(block, sources)}</li>")
        output.append(f'<section class="timeline"><h3 class="editorial-label">Timeline</h3><ol>{"".join(tl_items)}</ol></section>')

    perspectives = [block for block in blocks if block.kind == "perspective"]
    if perspectives:
        p_html = "".join(f"<p>{_render_point_xhtml(b, sources)}</p>" for b in perspectives)
        output.append(f'<section><h3 class="editorial-label">Perspectives</h3>{p_html}</section>')

    for block in blocks:
        if block.kind in {"background", "context"}:
            heading = block.heading or ("Background" if block.kind == "background" else "Context")
            head_html = (
                f'<h3 class="editorial-label">{html.escape(heading)}</h3>'
                if heading and heading.casefold() != "correction"
                else ""
            )
            output.append(f"<section>{head_html}<p>{_render_block_text(block, sources)}</p></section>")

    attribution = _plos_attribution(story)
    if attribution:
        output.append(attribution)

    unique_sources = _unique_story_sources(story)
    if unique_sources:
        shown = unique_sources[:3]
        links = [
            f'<a href="{html.escape(item.canonical_url or "", quote=True)}">{html.escape(_source_label(item))}</a>'
            for item in shown
        ]
        remaining = len(unique_sources) - len(shown)
        line = "Sources: " + " · ".join(links) + (f" · +{remaining} more" if remaining > 0 else "")
        output.append(f'<p class="sources">{line}</p>')
    return "".join(output)


def rendered_story_cost(story: Story, *, source_name: str | None = None) -> tuple[int, str]:
    """Compute exact CJK-aware reading seconds and XHTML for a Story."""
    body = render_story_xhtml(story)
    byline = source_name if source_name is not None else (story.source_items[0].source_name if story.source_items else "")
    image = next((img for img in story.image_candidates if img.data), None)
    credit = f"Credit {image.credit}" if image and image.credit else ""
    tail = "" if '<p class="sources">' in body else " Read original"
    full_text = f"{story.title} {byline} {plain_text(body)} {image.caption if image else ''} {credit}{tail}"
    return estimate_reading_seconds(full_text, words_per_minute=200), body


def editorial_information_value(story: Story) -> dict[str, Any]:
    """Summarize observable factual density without single-article keyword overfits."""
    blocks = [b for b in story.content_blocks if b.kind != "sources" and b.text.strip()]
    text = " ".join(b.text for b in blocks)
    words = effective_word_count(text)
    has_details = any(b.kind in {"technical_detail", "scientific_detail"} for b in blocks)
    quant_count = len(_QUANTITATIVE.findall(text))
    direct_research = any(p.source_system in {"arxiv", "pubmed", "plos", "eric", "openalex"} for p in story.provenance)

    if (has_details and (quant_count >= 1 or words >= 45)) or (direct_research and words >= 60):
        level = "substantial"
    elif has_details or quant_count >= 1 or len(blocks) >= 2 or words >= 35:
        level = "supported"
    else:
        level = "limited"
    return {
        "level": level,
        "effective_words": words,
        "has_technical_or_scientific_detail": has_details,
        "quantitative_claim_count": quant_count,
    }


def profile_relevance(story: Story, profile: ReaderProfile) -> dict[str, Any]:
    """Clean, general profile relevance scoring for Kagi and research stories."""
    text = " ".join((story.title, *(b.text for b in story.content_blocks if b.kind != "sources")))
    text_idx = TextIndex.from_text(text)
    title_idx = TextIndex.from_text(story.title)
    matched_interests: list[dict[str, Any]] = []

    for level_name, table, mult in (
        ("specific", profile.specific_interests or profile.interests, 1.0),
        ("broad", profile.broad_interests, 0.45),
    ):
        for topic, weight in table.items():
            if weight <= 0:
                continue
            vocab = profile_terms(topic)
            hit = profile_topic_matches(
                text, topic, title=story.title, text_index=text_idx, title_index=title_idx
            ) or (
                topic in story.topics and (not story.content_blocks or has_term_indexed(text_idx, vocab))
            )
            context = profile.contextual_interests.get(topic, ())
            if hit and context and not has_term_indexed(text_idx, tuple(context)):
                hit = False
            if not hit:
                continue
            if topic == "artificial_intelligence" and not has_ai_mechanism(text, story.title):
                continue
            title_hit = has_term_indexed(title_idx, vocab)
            contribution = round(weight * mult * (1.35 if title_hit else 0.9), 3)
            matched_interests.append({
                "interest": topic,
                "level": level_name,
                "weight": weight,
                "gate_qualified": True,
                "fit_contribution": contribution,
            })

    places = tuple(
        place for place in (profile.city, profile.country_region, *profile.nearby_regions) if place
    )
    local_hit = bool(
        places
        and profile.local_information.policy != "none"
        and profile.local_information.appetite > 0
        and has_term_indexed(text_idx, places)
    )
    local_score = round(0.8 * profile.local_information.appetite, 3) if local_hit else 0.0

    matched_interests.sort(key=lambda m: (-float(m["fit_contribution"]), str(m["interest"])))
    top_score = sum(
        float(m["fit_contribution"]) * (1.0 if idx == 0 else 0.5 if idx == 1 else 0.25)
        for idx, m in enumerate(matched_interests[:3])
    )
    total_score = round(top_score + local_score, 3)
    passed = bool(matched_interests or local_hit)
    if matched_interests:
        reason = "matches profile interest(s): " + ", ".join(m["interest"] for m in matched_interests[:3])
    elif local_hit:
        reason = "matches configured local area"
    else:
        reason = "no configured profile interest matched"
    return {
        "passed": passed,
        "score": total_score,
        "matched_interests": matched_interests,
        "local_relevance": {"qualifies": local_hit, "contribution": local_score},
        "reason": reason,
    }


def _is_cc_by_4(metadata: dict[str, str]) -> bool:
    identity = metadata.get("license_identity", "").casefold()
    url = metadata.get("license_url", "").casefold()
    if "creativecommons.org/licenses/by/4.0" in url:
        return True
    return bool(re.search(r"\b(?:creative commons attribution|cc by) 4\.0\b", identity)) and not re.search(
        r"\b(?:nc|nd|sa)\b", identity
    )


def source_text_is_reusable(provider: str, metadata: dict[str, str]) -> bool:
    """Return True for explicitly open-licensed provider metadata/abstracts."""
    prov = provider.casefold()
    if prov in {"arxiv", "openalex"}:
        return True
    if metadata.get("license_status") == "record_metadata":
        return _is_cc_by_4(metadata)
    return False


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _date_display(value: str | None, precision: str) -> str | None:
    if not value or precision == "unknown":
        return None
    if precision == "year":
        return value[:4]
    if precision == "month":
        try:
            return datetime.strptime(value, "%Y-%m").strftime("%B %Y")
        except ValueError:
            return None
    parsed = _parse_ts(value)
    return f"{parsed.day} {parsed.strftime('%B %Y')}" if parsed else None


def story_from_signal(signal: Signal, captured_at: datetime) -> Story:
    """Convert a discovery Signal into a canonical Story."""
    from .kaagu.adapter import canonical_source_url

    source = signal.source.casefold()
    provider = (
        "arxiv" if "arxiv" in source else
        "openalex" if "openalex" in source else
        "github" if ("github" in source or signal.kind == "release notes") else
        "rss"
    )
    url = canonical_source_url(signal.url)
    if not url or not signal.identity or not signal.title.strip():
        raise ValueError("discovery signal needs a stable identity, title, and HTTP URL")
    published_at = _parse_ts(signal.published) if signal.date_precision in {"day", "second"} else None
    display = _date_display(signal.published, signal.date_precision)
    digest = hashlib.sha256(f"{provider}\n{signal.identity}".encode("utf-8")).hexdigest()
    item = Item(
        key=f"{provider}:{digest}",
        source_id=provider,
        source_name=signal.publisher_name or signal.source,
        source_priority=0,
        source_item_id=signal.identity,
        canonical_url=url,
        title=signal.title.strip(),
        author=signal.author,
        published_at=published_at,
        first_seen_at=captured_at,
        body_xhtml="",
        has_full_feed_content=False,
        estimated_reading_minutes=1,
        section=signal.topic,
        publication_date_display=display,
        language=signal.language,
    )
    metadata = {
        "date_precision": signal.date_precision,
        "publication_date_raw": signal.published or "",
        "publication_date_display": display or "",
        "record_type": signal.kind,
        "license_identity": "CC0 1.0" if provider in {"arxiv", "openalex"} else "",
        "license_url": "https://creativecommons.org/publicdomain/zero/1.0/" if provider in {"arxiv", "openalex"} else "",
        "license_status": "provider_metadata_terms" if provider in {"arxiv", "openalex"} else "not_established",
    }
    if match := _DOI_RE.search(signal.identity):
        metadata["doi"] = match.group(0).rstrip(".,;:").casefold()
    visible = (StoryContentBlock("summary", signal.text.strip()),) if signal.text.strip() else ()
    provenance = StoryProvenance(
        source_system=provider,
        record_id=signal.identity,
        group_id=signal.topic,
        group_label=signal.topic.replace("_", " ").title(),
        provider_url=url,
        captured_at=captured_at,
        record_type=signal.kind,
        record_metadata=tuple(sorted((k, v) for k, v in metadata.items() if v)),
    )
    return Story(
        id=f"agu:{provider}:{digest}",
        title=signal.title.strip(),
        source_items=(item,),
        topics=(signal.topic,),
        locations=(signal.topic,) if signal.local else (),
        scope="local" if signal.local else "global",
        public_importance=1,
        confidence=2 if visible else 1,
        options=(PresentationOption("standard", 1),),
        content_blocks=visible,
        provenance=(provenance,),
        language=signal.language,
    )
