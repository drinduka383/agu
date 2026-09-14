"""Deterministic, content-aware treatment for long selected source texts.

Treatment only rearranges and selects supplied source sentences. It does not
introduce claims, rewrite source language, or alter discovery and selection.
"""
from __future__ import annotations

from dataclasses import dataclass
import html
import math
import re
import unicodedata

from .discovery import Signal


@dataclass(frozen=True, slots=True)
class TreatmentResult:
    body: str
    minutes: int
    treatment_type: str
    source_words: int
    treated_words: int
    selected_sentences: int
    selected_evidence: tuple[str, ...] = ()
    publication_ready: bool = True
    publication_reason: str | None = None


_KIND_LABELS = {
    "research preprint": "Research preprint · author abstract; not peer-review verification",
    "research result": "Research result · OpenAlex metadata and abstract",
    "research news": "Research news · publisher feed text",
    "release notes": "Release · maintainer notes",
    "official statement": "Official statement · issuing body's account",
    "analysis": "Analysis · publisher feed text",
    "essay": "Essay · publisher feed text",
    "web search": "Web search · syndicated feed text",
    "journalism": "Reporting · publisher feed text",
}

_TREATMENT_LABELS = {
    "source-text": "Source text · supplied feed material",
    "extractive-source": "Extractive treatment · supplied source material",
    "extractive-research": "Extractive treatment · research news; supplied claims and evidence",
    "extractive-technical": "Extractive treatment · technical reporting; supplied claims and specifications",
    "extractive-argument": "Extractive treatment · argument and evidence from the supplied essay",
    "extractive-event": "Extractive treatment · event details from the supplied source",
    "extractive-statement": "Extractive treatment · direct statement and attributed claims kept separate",
}

_STOP_LINES = frozenset({
    "related topics", "related terms", "related stories", "explore more", "trending topics",
    "have feedback?", "free subscriptions", "follow us", "about this site", "contact us",
    "partner content", "view all", "more creators", "share this:", "share:",
    "facebook", "twitter", "x", "x/twitter", "linkedin", "pinterest", "email",
    "skip to main content", "full story", "advertisement", "advertising", "by",
})

_NOISE_PREFIXES = (
    "skip to ", "follow:", "subscribe", "sign up", "share on ", "share this",
    "advertisement", "advertising", "keyword:", "about this site", "privacy policy",
)


_SOURCE_STOP_LINES = frozenset({
    "show timeline", "timeline", "news of the week", "sponsors", "sponsor content",
})

_SOURCE_NOISE_PREFIXES = (
    "be sure to catch", "thanks to our sponsors", "to learn how you can sponsor",
    "would you like to be a guest", "register now and help us celebrate",
    "the post ", "sponsored by",
)


_SOURCE_SUFFIX_MARKERS = frozenset({
    "com", "daily", "herald", "journal", "magazine", "media", "net", "news",
    "org", "post", "press", "review", "times", "tribune", "wire",
})

_RESEARCH_METHOD = (
    "study", "research", "researchers", "survey", "participants", "sample", "tested",
    "experiment", "simulation", "simulations", "using", "method", "framework", "model",
    "analy", "measured", "calculation", "preregistered", "recruited",
)
_RESEARCH_RESULT = (
    "found", "findings", "result", "show", "demonstrat", "suggest", "significant",
    "higher", "lower", "reduced", "orders of magnitude", "correlation", "approximately",
    "percent", "effect size", "limit", "successful", "difference",
)
_RESEARCH_LIMIT = (
    "could", "may", "might", "theoretical", "simulation", "future", "eventually",
    "however", "although", "limitation", "not", "uncertain", "as a group",
)

_TECH_OVERVIEW = (
    "platform", "company", "startup", "custom chip", "architecture", "design", "chip",
    "system", "technology",
)
_TECH_MECHANISM = (
    "using", "lets", "take over", "flow", "firmware", "verification", "training", "model",
    "architecture", "wafer", "mask", "silicon", "fpga", "asic", "intellectual property",
)
_TECH_STATE = (
    "prototype", "built", "demonstration", "first", "tested", "success", "working",
    "release", "released", "production", "implementation", "partner",
)
_TECH_SPEC = (
    "two weeks", "a0", "tsmc", "full-reticle", "chiplets", "team of", "20", "25",
    "advanced node", "frontier", "first shot",
)
_TECH_TRADEOFF = (
    "quality", "faster", "speed", "lead time", "capital", "resources", "complex",
    "simulation", "go/no-go", "productionized", "cost",
)
_ARGUMENT_SUBJECT = (
    "question", "subject", "argu", "believe", "aim", "case", "lesson", "rather than",
    "instead", "should", "what learning is for", "argument",
)
_ARGUMENT_EVIDENCE = (
    "study", "paper", "surveyed", "participants", "sample", "research", "found",
    "significant", "experiment", "measure", "approximately", "effect size", "correlation",
)
_ARGUMENT_RESULT = (
    "found", "findings", "therefore", "in short", "suggest", "demonstrat", "higher",
    "lower", "difference", "significant", "approximately", "correlation", "predict",
)
_ARGUMENT_QUALIFICATION = (
    "however", "although", "rather than", "not", "independently", "correlation", "stable",
    "as a group", "limitation",
)
_ARGUMENT_DETAIL = (
    "exhibited", "four significant differences", "adhd-related", "visual imagery",
    "internal speech", "representational manipulation", "trolley", "rollback",
)
_EVENT_WHAT = (
    "event", "festival", "concert", "workshop", "exhibition", "lecture", "conference",
    "opens", "starts", "takes place", "about", "program", "screening",
)
_EVENT_WHEN = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", " at ", " until ", "deadline",
)
_EVENT_ACCESS = (
    "free", "price", "€", "$", "registration", "register", "tickets", "admission",
    "application", "contact", "venue", "location", "address",
)


@dataclass(frozen=True, slots=True)
class _Sentence:
    text: str
    index: int


def _normalise(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\xa0", " ")).strip()


def _contains(text: str, terms: tuple[str, ...]) -> int:
    lower = text.casefold()
    return sum(term in lower for term in terms)


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text))


def _is_date(value: str) -> bool:
    return bool(re.fullmatch(
        r"(?:\d{1,2}[./]\d{1,2}[./]\d{2,4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})",
        value.casefold(),
    ))


def _is_noise(line: str) -> bool:
    lower = line.casefold()
    if lower in _STOP_LINES or _is_date(line):
        return True
    if any(lower.startswith(prefix) for prefix in _NOISE_PREFIXES):
        return True
    if re.fullmatch(r"(?:0|rss|newsletter|date:|source:|summary:|full story)", lower):
        return True
    if lower.startswith(("credit:", "source:", "date:")):
        return True
    return False


def _content_lines(signal: Signal) -> list[str]:
    raw = [_normalise(line) for line in signal.text.splitlines()]
    raw = [line for line in raw if line]
    title_text = _normalise(signal.title)
    title = title_text.casefold()
    title_index = next((i for i, line in enumerate(raw)
                        if line.casefold() == title or line.casefold().startswith(title)), None)

    # Analysis and essays often put a useful study abstract before the title.
    # Other linked-page enrichments have long navigation headers, so begin at
    # their article title while retaining any summary joined to that title.
    if title_index is not None:
        title_line = raw[title_index]
        remainder = title_line[len(title_text):].lstrip(" -:|–—")
        if signal.kind not in {"analysis", "essay"}:
            raw = raw[title_index + 1:]
            if remainder:
                raw.insert(0, remainder)
        else:
            raw = raw[:title_index] + ([remainder] if remainder else []) + raw[title_index + 1:]

    lines: list[str] = []
    skip_metadata_value = False
    in_promotion = False
    source_is_eetimes = "ee times" in signal.source.casefold()
    article_started = not source_is_eetimes
    for line in raw:
        lower = line.casefold()
        if lower in {"related topics", "related terms", "related stories", "explore more",
                     "trending topics", "have feedback?", "free subscriptions"}:
            break
        if lower in {"date:", "source:"}:
            skip_metadata_value = True
            continue
        if skip_metadata_value:
            skip_metadata_value = False
            continue
        if lower == "partner content":
            in_promotion = True
            continue
        if in_promotion:
            # EE Times places several short promotional cards between the
            # opening paragraphs and the article body.
            if len(line.split()) < 18 or not re.search(r"[.!?][\"”']*$", line):
                continue
            in_promotion = False
        if source_is_eetimes and not article_started:
            if len(line.split()) < 18 or not re.search(r"[.!?][\"”']*$", line):
                continue
            article_started = True
        if _is_noise(line):
            continue
        if lower in {"science news", "from research organizations", "summary", "full story"}:
            continue
        if lower.startswith(("related ", "top news", "latest news", "home page")):
            continue
        if line.casefold() == title:
            continue
        lines.append(line)
    return lines


def _canonical_tokens(value: str) -> tuple[str, ...]:
    value = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    return tuple(re.findall(r"[^\W_]+", value))


def _source_suffixes(signal: Signal) -> tuple[tuple[str, ...], ...]:
    candidates: list[tuple[str, ...]] = []
    values = [signal.source]
    if signal.url:
        values.append(signal.url.split("//", 1)[-1].split("/", 1)[0])
    for value in values:
        for part in re.split(r"\s*[·|/]\s*", value):
            tokens = _canonical_tokens(part)
            if tokens:
                candidates.append(tokens)

    title_parts = re.split(r"\s+(?:[-–—|·:])\s+", _normalise(signal.title))
    if len(title_parts) > 1:
        suffix = title_parts[-1]
        tokens = _canonical_tokens(suffix)
        folded = suffix.casefold()
        if (tokens and (re.search(r"(?:https?://|www\.|\.com\b|\.org\b|\.net\b|\.io\b)", folded)
                        or any(marker in tokens for marker in _SOURCE_SUFFIX_MARKERS))):
            candidates.append(tokens)

    unique: list[tuple[str, ...]] = []
    for candidate in sorted(candidates, key=len, reverse=True):
        if candidate not in unique:
            unique.append(candidate)
    return tuple(unique)


def _headline_variants(tokens: tuple[str, ...], suffixes: tuple[tuple[str, ...], ...]) -> set[tuple[str, ...]]:
    variants = {tokens}
    changed = True
    while changed:
        changed = False
        for current in tuple(variants):
            for suffix in suffixes:
                if len(current) > len(suffix) and current[-len(suffix):] == suffix:
                    shortened = current[:-len(suffix)]
                    if shortened not in variants:
                        variants.add(shortened)
                        changed = True
    return variants


def _headline_equivalent(signal: Signal, line: str) -> bool:
    suffixes = _source_suffixes(signal)
    title = _canonical_tokens(signal.title)
    body = _canonical_tokens(line)
    return bool(_headline_variants(title, suffixes) & _headline_variants(body, suffixes))


def _source_lines(signal: Signal) -> list[str]:
    """Keep article text while dropping common feed and page-promotion residue."""
    lines: list[str] = []
    for line in _content_lines(signal):
        lower = line.casefold()
        if lower in _SOURCE_STOP_LINES or lower.startswith(("show timeline", "sponsors", "the post ")):
            break
        if lower.startswith("the robot report podcast"):
            continue
        if re.fullmatch(r"\d{1,2}:\d{2}\s*[-–]\s*.+", line):
            continue
        if any(lower.startswith(prefix) for prefix in _SOURCE_NOISE_PREFIXES):
            continue
        if _is_noise(line):
            continue
        if (not re.search(r"[.!?][\"”']*$", line)
                and _word_count(line) < 12):
            continue
        lines.append(line)
    return [line for line in lines if not _headline_equivalent(signal, line)]


_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])(?:[\"”']*)\s+(?=[A-Za-z0-9“\"'])")


def _sentences(signal: Signal) -> list[_Sentence]:
    """Return source paragraphs, splitting only unusually dense plain text."""
    result: list[_Sentence] = []
    seen: list[set[str]] = []
    for line in _content_lines(signal):
        parts = (_SENTENCE_BOUNDARY.split(line)
                 if _word_count(line) > 120 else [line])
        for part in parts:
            text = _normalise(part.strip(" -•"))
            if _word_count(text) < 6:
                continue
            if not re.search(r"[.!?][\"”']*$", text):
                continue
            tokens = set(re.findall(r"[a-z0-9]+", text.casefold()))
            if not tokens:
                continue
            if any(len(tokens & other) / max(1, len(tokens | other)) >= 0.84 for other in seen):
                continue
            seen.append(tokens)
            result.append(_Sentence(text, len(result)))
    return result


def _treatment_type(signal: Signal) -> str:
    if signal.local:
        return "extractive-event"
    if signal.kind in {"research preprint", "research result", "research news"}:
        return "extractive-research"
    if signal.kind == "official statement":
        return "extractive-statement"
    if signal.kind == "release notes" or signal.topic in {
        "computer_architecture", "risc_v", "fpga", "memory_systems", "semiconductors",
        "computer_engineering", "nvidia", "arm", "intel", "apple_silicon", "3d_technology",
        "engineering", "biorobotics", "prosthetics", "biomechanics",
    }:
        return "extractive-technical"
    if signal.kind in {"analysis", "essay"}:
        return "extractive-argument"
    return "extractive-source"


def _tags(sentence: str, treatment_type: str, position: int) -> set[str]:
    lower = sentence.casefold()
    tags: set[str] = set()
    if position < 3:
        tags.add("overview")
    if treatment_type == "extractive-research":
        if _contains(sentence, _RESEARCH_METHOD):
            tags.add("method")
        if _contains(sentence, _RESEARCH_RESULT):
            tags.add("result")
        if _contains(sentence, _RESEARCH_LIMIT):
            tags.add("limitation")
        if re.search(r"\b(?:\d+(?:\.\d+)?%?|d\s*=|participants?|subjects?)\b", lower):
            tags.add("evidence")
    elif treatment_type == "extractive-technical":
        if _contains(sentence, _TECH_OVERVIEW):
            tags.add("overview")
        if _contains(sentence, _TECH_MECHANISM):
            tags.add("mechanism")
        if _contains(sentence, _TECH_STATE):
            tags.add("implementation")
        if _contains(sentence, _TECH_SPEC) or re.search(r"\b(?:\d+[A-Z]?|FPGA|ASIC|TSMC)\b", sentence):
            tags.add("specification")
        if _contains(sentence, _TECH_TRADEOFF):
            tags.add("tradeoff")
    elif treatment_type == "extractive-argument":
        if _contains(sentence, _ARGUMENT_SUBJECT):
            tags.add("subject")
        if _contains(sentence, _ARGUMENT_EVIDENCE):
            tags.add("evidence")
        if _contains(sentence, _ARGUMENT_RESULT):
            tags.add("finding")
        if _contains(sentence, _ARGUMENT_DETAIL):
            tags.add("finding_detail")
        if _contains(sentence, _ARGUMENT_QUALIFICATION):
            tags.add("qualification")
    elif treatment_type == "extractive-event":
        if _contains(sentence, _EVENT_WHAT):
            tags.add("what")
        if _contains(sentence, _EVENT_WHEN) or re.search(r"\b\d{1,2}:\d{2}\b", lower):
            tags.add("when")
        if _contains(sentence, _EVENT_ACCESS):
            tags.add("access")
    elif treatment_type == "extractive-statement":
        if _is_direct(sentence):
            tags.add("direct")
        else:
            tags.add("claim")
        if _contains(sentence, _TECH_STATE + _TECH_MECHANISM):
            tags.add("action")
    return tags


def _is_direct(sentence: str) -> bool:
    lower = sentence.casefold()
    return (sentence.lstrip().startswith(("\"", "“")) or
            _contains(sentence, (" said ", " told ", " announced ", " stated ",
                                 " according to ", " reported ")) > 0)


def _score(sentence: _Sentence, treatment_type: str, tags: set[str]) -> int:
    text = sentence.text
    score = max(0, 18 - sentence.index)
    score += 5 * len(tags)
    if re.search(r"\d", text):
        score += 3
    if _is_direct(text):
        score += 2
    if treatment_type == "extractive-research":
        score += 3 * _contains(text, _RESEARCH_METHOD + _RESEARCH_RESULT)
    elif treatment_type == "extractive-technical":
        score += 3 * _contains(text, _TECH_MECHANISM + _TECH_STATE + _TECH_SPEC)
    elif treatment_type == "extractive-argument":
        score += 3 * _contains(text, _ARGUMENT_EVIDENCE + _ARGUMENT_RESULT)
    elif treatment_type == "extractive-event":
        score += 3 * _contains(text, _EVENT_WHAT + _EVENT_WHEN + _EVENT_ACCESS)
    return score


def _limits(treatment_type: str) -> tuple[int, tuple[str, ...]]:
    if treatment_type == "extractive-research":
        return 220, ("overview", "method", "result", "limitation")
    if treatment_type == "extractive-technical":
        return 340, ("overview", "mechanism", "implementation", "specification", "tradeoff")
    if treatment_type == "extractive-argument":
        return 360, ("subject", "evidence", "finding_detail", "qualification")
    if treatment_type == "extractive-event":
        return 260, ("what", "when", "access")
    if treatment_type == "extractive-statement":
        return 300, ("direct", "action", "claim")
    return 260, ("overview",)


def _similar(left: str, right: str) -> bool:
    a = set(re.findall(r"[a-z0-9]+", left.casefold()))
    b = set(re.findall(r"[a-z0-9]+", right.casefold()))
    return bool(a and b and len(a & b) / max(1, len(a | b)) >= 0.72)


def _select(sentences: list[_Sentence], treatment_type: str) -> list[_Sentence]:
    limit, required_tags = _limits(treatment_type)
    tagged = [(sentence, _tags(sentence.text, treatment_type, sentence.index))
              for sentence in sentences]
    chosen: list[_Sentence] = []
    chosen_tags: set[str] = set()
    words = 0

    def add(candidate: _Sentence) -> bool:
        nonlocal words
        if candidate in chosen or any(_similar(candidate.text, item.text) for item in chosen):
            return False
        candidate_words = _word_count(candidate.text)
        if chosen and words + candidate_words > limit:
            return False
        chosen.append(candidate)
        words += candidate_words
        return True

    for required in required_tags:
        options = [(sentence, tags) for sentence, tags in tagged
                   if required in tags and sentence not in chosen]
        options.sort(key=lambda pair: (-_score(pair[0], treatment_type, pair[1]), pair[0].index))
        if options:
            add(options[0][0])
            chosen_tags.add(required)

    remaining = sorted(tagged, key=lambda pair: (-_score(pair[0], treatment_type, pair[1]), pair[0].index))
    for sentence, _tags_for_sentence in remaining:
        if words >= limit:
            break
        add(sentence)

    if not chosen and sentences:
        chosen.append(sentences[0])
    return sorted(chosen, key=lambda sentence: sentence.index)


def _render(result_type: str, signal: Signal, evidence: list[str], new_facts: list[str]) -> tuple[str, int]:
    label = _TREATMENT_LABELS[result_type]
    paragraphs = [f"<p><em>{html.escape(label)}</em></p>"]
    if new_facts:
        paragraphs.append("<p><strong>Update</strong></p>")
        paragraphs.extend(f"<p>{html.escape(sentence)}</p>" for sentence in new_facts)
        paragraphs.append("<p><strong>Source context</strong></p>")

    if result_type == "extractive-statement":
        direct = [sentence for sentence in evidence if _is_direct(sentence)]
        claims = [sentence for sentence in evidence if sentence not in direct]
        if direct:
            paragraphs.append("<p><strong>Directly stated or done</strong></p>")
            paragraphs.extend(f"<p>{html.escape(sentence)}</p>" for sentence in direct)
        if claims:
            paragraphs.append("<p><strong>Attributed claims and context</strong></p>")
            paragraphs.extend(f"<p>{html.escape(sentence)}</p>" for sentence in claims)
    else:
        paragraphs.extend(f"<p>{html.escape(sentence)}</p>" for sentence in evidence)
    paragraphs.append(f'<p>Source: <a href="{html.escape(signal.url, quote=True)}">{html.escape(signal.source)}</a></p>')
    body = "\n".join(paragraphs)
    words = _word_count(signal.title + " " + re.sub(r"<[^>]+>", " ", html.unescape(body))
                        + " " + signal.source + " " + (signal.published or ""))
    return body, max(1, math.ceil(words / 200))


def _verbatim(signal: Signal, new_facts: list[str], source_lines: list[str] | None = None) -> tuple[str, int]:
    kind_label = _KIND_LABELS.get(signal.kind, signal.kind.title())
    paragraphs = [f"<p><em>{html.escape(kind_label)}</em></p>"]
    if new_facts:
        paragraphs.append("<p><strong>Update</strong></p>")
        paragraphs.extend(f"<p>{html.escape(sentence)}</p>" for sentence in new_facts)
        paragraphs.append("<p><strong>Source context</strong></p>")
    paragraphs.extend(f"<p>{html.escape(part)}</p>"
                      for part in (source_lines if source_lines is not None else _source_lines(signal)))
    paragraphs.append(f'<p>Source: <a href="{html.escape(signal.url, quote=True)}">{html.escape(signal.source)}</a></p>')
    body = "\n".join(paragraphs)
    words = _word_count(signal.title + " " + re.sub(r"<[^>]+>", " ", html.unescape(body))
                        + " " + signal.source + " " + (signal.published or ""))
    return body, max(1, math.ceil(words / 200))


def treat_signal(signal: Signal, new_facts: list[str] | None = None) -> TreatmentResult:
    """Treat supplied source material without inventing or silently rewriting it."""
    updates = tuple(new_facts or ())
    source_words = _word_count(signal.text)
    if source_words <= 1400:
        source_lines = _source_lines(signal)
        body, minutes = _verbatim(signal, list(updates), source_lines)
        publication_ready = bool(source_lines)
        reason = (None if publication_ready
                  else "source text contains no substantive article content")
        return TreatmentResult(body, minutes, "source-text", source_words,
                               _word_count(body), 0, (), publication_ready, reason)

    treatment_type = _treatment_type(signal)
    selected = _select(_sentences(signal), treatment_type)
    evidence = tuple(sentence.text for sentence in selected)
    body, minutes = _render(treatment_type, signal, list(evidence), list(updates))
    publication_ready = bool(evidence)
    reason = None if publication_ready else "treatment produced no substantive source evidence"
    return TreatmentResult(body, minutes, treatment_type, source_words,
                           _word_count(body), len(evidence), evidence,
                           publication_ready, reason)
