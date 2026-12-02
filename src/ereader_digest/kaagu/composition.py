"""Source-neutral Ka’agu continuity, time-bounded composition and rendering."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
import hashlib
import html
import json
import math
import re
import unicodedata
from urllib.parse import urlsplit

from ..continuity import (
    material_update_claims,
    merge_update_claims,
    new_update_claims,
    stored_update_claims,
    update_fingerprint,
)
from ..discovery import has_term, profile_topic_matches, terms as profile_terms
from ..reading_time import effective_word_count, estimate_reading_seconds
from .adapter import canonical_source_url
from ..models import (
    Edition,
    EditionItem,
    Item,
    ReaderProfile,
    Story,
    StoryCorpus,
    StoryContentBlock,
    StoryCitation,
)


@dataclass(frozen=True, slots=True)
class CompositionResult:
    edition: Edition
    plan: tuple[EditionItem, ...]
    history: dict
    decisions: tuple[dict[str, object], ...]
    used_seconds: int
    maximum_seconds: int


@dataclass(frozen=True, slots=True)
class _EditionCandidate:
    story: Story
    components: tuple[Story, ...]
    cost: int
    decision: dict[str, object]
    bundle_id: str | None = None
    component_decisions: tuple[dict[str, object], ...] = ()


def _text_content(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]*>", " ", value))


_STOPWORDS = frozenset("a an and are as at be been by can could did do for from had has have he her his how in into is it its may more most of on or our said she that the their them then there these they this to was we were what when where which who will with would you".split())
_SOURCE_LABELS = {
    "9to5google.com": "9to5Google", "abc.es": "ABC", "abcnews.com": "ABC News",
    "cnet.com": "CNET", "prishtinainsight.com": "Prishtina Insight",
    "telegrafi.com": "Telegrafi", "rferl.org": "RFE/RL",
    "coingape.com": "CoinGape", "cultofmac.com": "Cult of Mac",
    "digitaltrends.com": "Digital Trends", "intomobile.com": "IntoMobile",
    "macrumors.com": "MacRumors", "nvidia.com": "NVIDIA", "pcmag.com": "PCMag",
    "phys.org": "Phys.org", "popsci.com": "Popular Science",
    "science.nasa.gov": "NASA", "testingcatalog.com": "TestingCatalog",
    "tomsguide.com": "Tom’s Guide",
    "theverge.com": "The Verge",
}
_AGGREGATORS = {"news.google.com", "google.com", "reddit.com", "x.com", "twitter.com"}
_WIRE_PATH = re.compile(r"/(?:[^/]*wire(?:story)?|apcontent|syndicat(?:ed|ion))(?:/|$)", re.I)
_TIMELINE_CUES = re.compile(r"\b(?:war|conflict|ceasefire|election|trial|investigation|protest|talks|negotiation|strike|crisis|continues|ongoing|developing|escalates|reaches category|breaks record|amid)\b", re.I)
_MILESTONE_CUES = re.compile(r"\b(?:first|began|founded|established|started|since|origin|announced|approved|signed|released|launched|filed|completed|ended)\b", re.I)
_CONTRAST_CUES = re.compile(
    r"\b(?:whereas|however|in contrast|disagrees?|criticizes?|denies|unlike|opposes?|rejects?)\b",
    re.I,
)
_BACKGROUND_CUES = re.compile(r"\b(?:first|previously|formerly|for decades|since|history|origins?|long-standing|began)\b", re.I)
_INCOMPLETE_END = re.compile(r"(?:—|–|-|:|;|…|\.{2,})\s*$")
_PROSE_CLAUSE = re.compile(
    r"\b(?:am|is|are|was|were|has|have|had|does|do|did|can|could|will|would|should|may|might|must|"
    r"says?|uses?|finds?|found|shows?|reports?|adds?|allows?|provides?|supports?|includes?|delivers?|"
    r"links?|creates?|compares?|measures?|describes?|announces?|reaches?|suggests?|indicates?|offers?|"
    r"estimates?|warns?|expects?|produces?|reduces?|improves?)\b|\b[a-z]{4,}ed\b", re.I,
)
_SPECIFICATION_VALUE = re.compile(r":\s*\d[\d,.]*(?:\s+[a-z][\w%/.-]*){0,5}$", re.I)
_TECHNICAL_DETAIL_FEATURES = (
    ("mechanism and control", re.compile(
        r"\b(?:actuator|mechanism|controller|control policy|torque|sensor|tendon|"
        r"closed.loop|feedback|signal|interface|motor|coupling|workaround|"
        r"link.shortener|shortened URLs?|screenshot service|screenshot channel|"
        r"split code|escape route)\b", re.I,
    )),
    ("architecture and implementation", re.compile(
        r"\b(?:architecture|implemented|integration|integrated|hardware|firmware|"
        r"protocol|algorithm|pipeline|simulation|sim.to.real|API|inference|sandbox|"
        r"finite.element|"
        r"network access|message board|package.management|identity|computing environment|"
        r"workspace|service account|memory)\b", re.I,
    )),
    ("experimental setup", re.compile(
        r"\b(?:experiment|experimental|trials?|participants|subjects|tested|evaluation|"
        r"protocol|gait speed|gait cycles?|simulation|sim.to.real)\b", re.I,
    )),
    ("quantitative result", re.compile(
        r"\b\d+(?:,\d{3})*(?:\.\d+)?\b",
    )),
    ("constraint or limitation", re.compile(
        r"\b(?:constraint|limitation|limited|trade.?off|latency|power budget|"
        r"energy use|error rate|failure mode|robustness|accuracy|variability)\b", re.I,
    )),
)
_BASIC_TECHNICAL_EXPLANATION = re.compile(
    r"\b(?:is|refers to|defined as)\s+(?:a|an|the)\s+"
    r"(?:[\w-]+\s+){0,2}(?:type|kind|form|wearable|device|system)\b",
    re.I,
)
_AI_MECHANISM = re.compile(
    r"\b(?:agent|algorithm|architecture|benchmark|code|dataset|GPU|inference|"
    r"machine learning|neural|parameter|reasoning|token|training|transformer|weight)\b",
    re.I,
)
_PROFILE_TOPIC_ALIASES = {
    "robotics": ("robot", "robots", "robotic"),
    "prosthetics": ("prosthesis", "prostheses"),
    "wearable_assistive_systems": ("exoskeleton", "exoskeletons"),
    "emg": ("emg", "electromyography", "electromyographic"),
    "biosignals": ("eeg", "electroencephalography", "electroencephalogram"),
    "human_machine_interfaces": ("human machine interface", "human machine interfaces", "hmi"),
    "actuators": ("actuator", "actuation"),
    "project_based_learning": ("project based learning",),
    "hands_on_learning": ("hands on learning",),
    "learner_autonomy": ("self directed learning", "autonomous learning"),
    "tactile_computing": ("tactile computing", "tangible computing"),
    "physical_computing": ("physical computing", "creative technology"),
}
_PROFILE_ALIAS_CONTEXT = {
    ("emg", "emg"): ("electromyograph", "muscle", "biosignal", "electrode", "motor unit"),
    ("biosignals", "eeg"): (
        "electroencephal", "brain", "biosignal", "biosignals", "signal", "signals",
        "electrode", "neural", "emg",
    ),
    ("human_machine_interfaces", "hmi"): (
        "interface", "operator", "human", "robot", "prosthetic", "wearable", "assistive",
    ),
    ("actuators", "actuation"): (
        "actuator", "mechanism", "motor", "robot", "joint", "force", "valve",
        "hydraulic", "pneumatic", "servo", "engineering",
    ),
    ("physical_computing", "creative technology"): (
        "interactive", "electronics", "hardware", "installation", "physical computing",
        "sensor", "sculpture", "prototype", "fabrication",
    ),
}
_PROFILE_DASH = re.compile(r"[-‐‑‒–—−]")
_ROBOT_PSYCHOLOGY_LURES = (
    "robot behavior", "robot behaviour", "robot perception", "robotic behavior",
    "robotic behaviour", "robotic perception", "behavior planning", "behaviour planning",
)
_HUMAN_PSYCHOLOGY_CONTEXT = (
    "human", "people", "participants", "children", "students", "social cognition",
    "cognitive development", "human psychology", "psychological",
)
_SUMMARY_WORDS = re.compile(r"\b[\w'-]+\b")
_FIT_EVIDENCE_QUALITY = {
    "title": 0.35,
    "summary": 0.75,
    "talking_point": 1.0,
    "timeline": 0.9,
    "perspective": 1.0,
    "background": 0.9,
    "context": 0.9,
    "technical_detail": 1.5,
    "scientific_detail": 1.6,
    "quote": 0.3,
    "sources": 0.0,
}
_SPECIFIC_FIT_MULTIPLIER = 2.0
_BROAD_FIT_MULTIPLIER = 0.6
_SPECIFIC_FIT_FACTORS = (1.0, 0.35, 0.15)
_BROAD_FIT_FACTORS = (1.0, 0.2)
# Profile category labels describe useful local subjects; they are not Kagi categories.
_LOCAL_USEFUL_TERMS = {
    "education": ("school", "teaching", "classroom", "education"),
    "university": ("university", "campus", "faculty"),
    "science_research": ("research", "scientist", "laboratory", "study"),
    "technology_engineering": ("engineering", "technology", "prototype", "software"),
    "startups": ("startup", "start-up", "founder"),
    "maker_spaces": ("makerspace", "maker space", "maker workshop"),
    "student_opportunities": ("student opportunity", "internship", "fellowship"),
    "scholarships_grants": ("scholarship", "student grant", "research grant", "grant program", "funding call"),
    "conferences_workshops": ("conference", "workshop", "seminar"),
    "public_events": ("public event", "exhibition", "festival", "concert", "lecture"),
    "design_art_culture": ("design", "museum", "gallery", "art exhibition", "culture"),
    "civic_infrastructure": ("road", "transit", "bridge", "water supply", "power grid"),
    "public_services": ("public service", "hospital", "clinic", "bus service", "water service"),
    "local_economy": ("local business", "jobs", "employment", "factory", "investment"),
}
_LOCAL_ACTION = re.compile(
    r"\b(?:open(?:s|ed|ing)?|launch(?:es|ed)?|publish(?:es|ed)?|discover(?:s|ed)?|"
    r"develop(?:s|ed)?|expand(?:s|ed)?|fund(?:s|ed|ing)?|award(?:s|ed)?|"
    r"offer(?:s|ed)?|host(?:s|ed)?|announc(?:es|ed)|clos(?:es|ed|ure)|"
    r"chang(?:e|es|ed)|cancel(?:s|led)|postpon(?:e|es|ed)|"
    r"disrupt(?:s|ed|ion)|outage|apply|application|register|deadline|attend|"
    r"participat(?:e|ion)|available|new access)\b", re.I,
)
_LOCAL_UTILITY = re.compile(
    r"\b(?:apply|application|register|deadline|attend|participat(?:e|ion)|"
    r"scholarship|grant|workshop|conference|exhibition|festival|jobs|"
    r"outage|closure|service disruption|new access)\b", re.I,
)
_LOCAL_EXCEPTION = re.compile(
    r"\b(?:evacuation|emergency|earthquake|flood warning|critical outage|"
    r"scholarship deadline|application deadline)\b", re.I,
)
_CIVIC_TITLE_CONTEXT = re.compile(
    r"\b(?:parliament|assembly|president(?:ial)?|government|constitutional|"
    r"specialist chambers|protests?|protesters?)\b", re.I,
)
_CIVIC_TITLE_ACTION = re.compile(
    r"\b(?:elects?|elected|election|approves?|approved|passes?|passed|adopts?|adopted|"
    r"amends?|amended|limits?|limited|dissolves?|dissolved|forms?|formed|collapses?|"
    r"resigns?|rules?|strikes? down|clashes?|protests?|marches?|disperses?|dispersed)\b", re.I,
)
_CIVIC_CONSEQUENCE = re.compile(
    r"\b(?:constitutional deadline|dissolution|snap elections?|institutional deadlock|"
    r"mandate|jurisdiction|maximum sentence|government formation|government collapse|"
    r"state of emergency|nationwide protests?|mass protests?|clashes? with police|tear gas|"
    r"water cannons?|thousands of (?:people|protesters))\b", re.I,
)
_CIVIC_PROTEST = re.compile(r"\b(?:protest|protester|protesters|clashes? with police)\b", re.I)
_LOW_VALUE_FACT = re.compile(r"\b(?:matters to|could benefit|may benefit|is important|what to know|key takeaway)\b", re.I)
_GENERIC_CONTEXT = {"business context", "business angle", "industry impact", "what happens next",
                    "future outlook", "did you know", "economic implications"}
_FACT_ALIASES = {
    "election": "vote", "elected": "elect", "elects": "elect", "electing": "elect",
    "voted": "vote", "voting": "vote", "votes": "vote",
    "parliamentary": "parliament", "assembly": "parliament", "lawmakers": "parliament",
    "manuscripts": "manuscript", "papers": "manuscript", "families": "group",
    "family": "group", "groups": "group", "grouped": "group", "organized": "group",
    "arranged": "group", "attempted": "test", "tested": "test", "testing": "test",
    "tests": "test", "announced": "announce", "publication": "publish", "published": "publish",
    "release": "publish", "released": "publish", "approved": "approve", "approval": "approve",
    "parental": "parent", "generated": "trigger", "triggering": "trigger",
}
_FACT_NEGATION = re.compile(
    r"\b(?:not|never|no|without|fail(?:s|ed)? to|unable to|doesn't|didn't|cannot|can't|lack(?:ed|s)? of)\b", re.I,
)
_INDEPENDENT_COMPARISON = re.compile(
    r"\b(?:independent|external|third[- ]party)\b.{0,35}\b(?:benchmark|evaluation|test|assessment)\b",
    re.I,
)
_INFORMATION_LEVEL_ORDER = {"limited": 0, "supported": 1, "substantial": 2}
_DATE_ATOM = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|\d{1,2})\b", re.I,
)


def _terms(value: str) -> set[str]:
    return {term for term in re.findall(r"[a-z0-9]+", value.casefold())
            if len(term) > 2 and term not in _STOPWORDS}


def _fact_sequence(value: str) -> tuple[str, ...]:
    result = []
    for word in re.findall(r"[a-z0-9]+", value.casefold()):
        if len(word) < 3 or word in _STOPWORDS:
            continue
        if word == "without":
            continue
        word = _FACT_ALIASES.get(word, word)
        if word.endswith("ies") and len(word) > 5:
            word = word[:-3] + "y"
        elif word.endswith("ing") and len(word) > 6:
            word = word[:-3]
            if len(word) > 2 and word[-1] == word[-2]:
                word = word[:-1]
        elif word.endswith("ed") and len(word) > 5:
            word = word[:-2]
        elif word.endswith("s") and len(word) > 4 and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        result.append(_FACT_ALIASES.get(word, word))
    return tuple(result)


def _fact_terms(value: str) -> set[str]:
    result = set(_fact_sequence(value))
    if _FACT_NEGATION.search(value):
        result.add("negative")
    return result


def _fact_phrase_anchors(value: str) -> set[tuple[str, str]]:
    words = _fact_sequence(value)
    return {pair for pair in zip(words, words[1:]) if max(map(len, pair)) >= 7}


def _fact_numbers(value: str) -> set[str]:
    return {number.replace(",", "") for number in re.findall(r"\b\d[\d,]*(?:\.\d+)?%?\b", value)}


def _same_factual_claim(left: str, right: str) -> bool:
    """Conservatively match close paraphrases that retain the same key data."""
    left_terms, right_terms = _fact_terms(left), _fact_terms(right)
    shared = left_terms & right_terms
    smaller = min(len(left_terms), len(right_terms))
    if _fact_numbers(left) != _fact_numbers(right):
        return False
    if ("negative" in left_terms) != ("negative" in right_terms):
        return False
    shared_ratio = len(shared) / max(1, smaller)
    shared_anchors = _fact_phrase_anchors(left) & _fact_phrase_anchors(right)
    # shortcut: uncertain paraphrases remain visible; use source-structured claims if available.
    if (smaller <= 7 and len(shared) >= 3 and shared_ratio >= 0.6 and shared_anchors):
        return True
    candidate_extra = len(left_terms - right_terms)
    if (len(shared) >= 5 and shared_ratio >= 0.6
            and candidate_extra <= 3 and shared_anchors):
        return True
    if len(shared) < 5 or shared_ratio < 0.68:
        return left_terms == right_terms
    if candidate_extra > max(2, math.ceil(len(left_terms) * 0.25)):
        return False
    return True


def _repeated_claim(
    candidate: str, seen: list[tuple[str, str, str | None]],
) -> str | None:
    for previous, _, _ in seen:
        if _same_factual_claim(candidate, previous):
            return previous
    numbers = _fact_numbers(candidate)
    candidate_terms = _fact_terms(candidate)
    if not numbers or len(candidate_terms) < 7:
        return None
    recent = [(text, _fact_terms(text), _fact_numbers(text))
              for text, _, _ in seen[-16:]]
    candidate_negative = "negative" in candidate_terms
    for (left, left_terms, left_numbers), (right, right_terms, right_numbers) in zip(
        recent, recent[1:],
    ):
        if any(("negative" in terms) != candidate_negative
               for terms in (left_terms, right_terms)):
            continue
        prior_numbers = left_numbers | right_numbers
        if not numbers.issubset(prior_numbers):
            continue
        prior_terms = left_terms | right_terms
        shared = candidate_terms & prior_terms
        if len(shared) >= 5 and len(shared) / len(candidate_terms) >= 0.68:
            return f"{left} / {right}"
    return None


def _is_complete(block: StoryContentBlock) -> bool:
    text = block.text.rstrip()
    return bool(text) and not _INCOMPLETE_END.search(text)


_ABBREVIATION_END = re.compile(
    r"\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|Dr|Mr|Mrs|Ms|Prof|etc|vs)\.$|"
    r"\b(?:U\.S|U\.K|e\.g|i\.e)\.$", re.I,
)


def _sentences(text: str) -> tuple[tuple[int, int], ...]:
    spans = []
    start = 0
    for index, char in enumerate(text):
        if char not in ".!?。！？" or (char == "." and index and text[index - 1].isdigit()
                                     and index + 1 < len(text) and text[index + 1].isdigit()):
            continue
        end = index + 1
        if char == "." and _ABBREVIATION_END.search(text[max(start, end - 8):end]):
            continue
        while end < len(text) and text[end] in '”’\"\')]}':
            end += 1
        if end < len(text) and not text[end].isspace():
            continue
        left = start
        while left < end and text[left].isspace():
            left += 1
        right = end
        while right > left and text[right - 1].isspace():
            right -= 1
        if left < right:
            spans.append((left, right))
        start = end
    left = start
    while left < len(text) and text[left].isspace():
        left += 1
    right = len(text.rstrip())
    if left < right and not _INCOMPLETE_END.search(text[left:right]):
        spans.append((left, right))
    return tuple(spans)


def lead_blocks(
    story: Story, *, suppressed: list[dict[str, str]] | None = None,
) -> tuple[StoryContentBlock, ...]:
    """Return complete, nonredundant summary sentences while retaining source links."""
    result = []
    seen: list[tuple[str, str]] = []
    preserve_source_abstract = any(p.source_system in {"pubmed", "arxiv", "eric", "plos"}
                                   for p in story.provenance)
    for block in story.content_blocks:
        if block.kind != "summary":
            continue
        if block.heading or preserve_source_abstract:
            if block.text.strip() and not _INCOMPLETE_END.search(block.text):
                result.append(block)
            continue
        parts = []
        citations = []
        for start, end in _sentences(block.text):
            sentence = block.text[start:end]
            words = _terms(sentence)
            if not words or _INCOMPLETE_END.search(sentence):
                continue
            previous = _repeated_claim(sentence, [(value, kind, None) for value, kind in seen])
            if previous is not None:
                if suppressed is not None:
                    suppressed.append({
                        "stage": "lead", "kind": "summary", "text": sentence,
                        "repeated_after": previous,
                    })
                continue
            seen.append((sentence, "summary"))
            offset = sum(len(part) for part in parts) + max(0, len(parts) - 1)
            leading_trim = len(sentence) - len(sentence.lstrip())
            parts.append(sentence.strip())
            for citation in block.citations:
                if citation.offset is None:
                    if not any(value.offset is None and value.source_item_key == citation.source_item_key for value in citations):
                        citations.append(citation)
                elif start <= citation.offset <= end:
                    citations.append(StoryCitation(
                        citation.source_item_key,
                        offset + max(0, citation.offset - start - leading_trim),
                    ))
        if parts:
            result.append(replace(block, text=" ".join(parts), citations=tuple(citations)))
    if len(result) <= 2 or preserve_source_abstract or any(block.heading for block in result):
        return tuple(result)
    text = result[1].text
    citations = list(result[1].citations)
    for block in result[2:]:
        offset = len(text) + 1
        text += " " + block.text
        citations.extend(StoryCitation(c.source_item_key,
                                       offset + c.offset if c.offset is not None else None)
                         for c in block.citations)
    return result[0], replace(result[1], text=text, citations=tuple(citations))


def incomplete_blocks(story: Story) -> tuple[StoryContentBlock, ...]:
    return tuple(block for block in story.content_blocks if not _is_complete(block))


def _date_atoms(value: str) -> set[str]:
    return {atom.casefold() for atom in _DATE_ATOM.findall(value)
            if not (atom.isdigit() and len(atom) == 4)}


def _novel_block(
    block: StoryContentBlock,
    seen: list[tuple[str, str, str | None]],
    suppressed: list[dict[str, str]],
) -> StoryContentBlock | None:
    spans = _sentences(block.text)
    if not spans and block.text.strip() and not _INCOMPLETE_END.search(block.text):
        spans = ((0, len(block.text.rstrip())),)
    parts: list[str] = []
    citations: list[StoryCitation] = []
    for start, end in spans:
        sentence = block.text[start:end]
        previous_text = _repeated_claim(sentence, seen)
        if previous_text is not None and block.kind == "timeline" and block.display_date:
            date_atoms = _date_atoms(block.display_date)
            prior_date_atoms = _date_atoms(previous_text)
            if date_atoms and not date_atoms.issubset(prior_date_atoms):
                previous_text = None
        if previous_text is not None:
            suppressed.append({
                "stage": "supporting", "kind": block.kind, "heading": block.heading or "",
                "text": sentence, "repeated_after": previous_text,
                "earlier_kind": next((row[1] for row in seen if row[0] in previous_text), "summary"),
            })
            continue
        seen.append((sentence, block.kind, block.display_date))
        offset = sum(len(part) for part in parts) + max(0, len(parts) - 1)
        leading_trim = len(sentence) - len(sentence.lstrip())
        parts.append(sentence.strip())
        for citation in block.citations:
            if citation.offset is None:
                if not any(value.offset is None and value.source_item_key == citation.source_item_key for value in citations):
                    citations.append(citation)
            elif start <= citation.offset <= end:
                citations.append(StoryCitation(
                    citation.source_item_key,
                    offset + max(0, citation.offset - start - leading_trim),
                ))
    return replace(block, text=" ".join(parts), citations=tuple(citations)) if parts else None


def reader_visible_story_content(
    story: Story, *, suppressed: list[dict[str, str]] | None = None,
) -> tuple[tuple[StoryContentBlock, ...], tuple[StoryContentBlock, ...]]:
    """Build the exact lead and support blocks after conservative fact deduplication."""
    suppressed = suppressed if suppressed is not None else []
    summaries = lead_blocks(story, suppressed=suppressed)
    seen = [(sentence, "summary", None)
            for block in summaries for start, end in _sentences(block.text)
            if (sentence := block.text[start:end].strip())]
    supporting, _ = _contextual_selection(story)
    visible_support = []
    for block in supporting:
        retained = _novel_block(block, seen, suppressed)
        if retained is not None:
            visible_support.append(retained)
    return summaries, tuple(visible_support)


# shortcut: English lexical evidence roles are conservative cues, not semantic proof; extend only against demonstrated false positives.
_INFORMATION_METHOD = re.compile(r"\b(?:tested|evaluated|measured|calibrated|validated|compared|analy[sz]ed|sequenced|experiments?|trials?(?![- ]and[- ]error)|simulation|benchmark|finite.element|cohort|randomi[sz]ed)\b", re.I)
_INFORMATION_FINDING = re.compile(r"\b(?:reduced|improved|achieved|found|identified|discovered|demonstrated|outperformed|failed|reaches|show(?:s|ed)?|observed|yield(?:s|ed)?|no significant|does not alter|links|suggests)\b", re.I)
_INFORMATION_OPERATION = re.compile(r"\b(?:install(?:s|ed)?|builds?|deploy(?:s|ed)?|routes?|isolat(?:es|ed)|decodes?|encrypt(?:s|ed)?|approv(?:ed|es)|calibrat(?:ed|es)|tracks?|executes?|integrat(?:ed|es)|train(?:ed|s)?|orchestrat(?:es|ed)|propagat(?:es|ed)|calls?)\b", re.I)
_INFORMATION_LIMIT = re.compile(r"\b(?:without|cannot|only|must|require(?:s|d)?|inaccurate|limitation|constraint|failure|failed|trade.off|unverified|not independently|pending|no internet|no network|restricted)\b", re.I)
_INFORMATION_FUTURE = re.compile(r"\b(?:will|could|plans? to|aims? to|promises?|revolutionary)\b", re.I)


def _information_roles(blocks: tuple[StoryContentBlock, ...]) -> dict[str, list[str]]:
    roles = {name: [] for name in ("method", "finding", "implementation", "limitation")}
    for block in blocks:
        for start, end in _sentences(block.text):
            sentence = block.text[start:end]
            if _INFORMATION_FUTURE.search(sentence):
                continue
            flags = {
                "method": bool(_INFORMATION_METHOD.search(sentence)),
                "finding": bool(_INFORMATION_FINDING.search(sentence)),
                "implementation": len(set(m.group().casefold() for m in _INFORMATION_OPERATION.finditer(sentence))) >= 2,
                "limitation": bool(_INFORMATION_LIMIT.search(sentence)),
            }
            if re.search(r"\b(?:no|without)\s+(?:trials?|experiments?|measurements?|evaluation)|\b(?:not|never)\s+(?:tested|evaluated|measured)", sentence, re.I):
                flags["method"] = False
            if re.search(r"\bno\s+(?:results?|findings?)\s+(?:were\s+)?(?:reported|provided|available)", sentence, re.I):
                flags["finding"] = False
            if re.search(r"\bwithout\s+(?:difficulty|effort|problems?)\b", sentence, re.I):
                flags["limitation"] = False
            for role, present in flags.items():
                if present and sentence not in roles[role]:
                    roles[role].append(sentence)
    return roles


def _editorial_order(decision: dict, story: Story) -> tuple:
    value = decision["editorial_information_value"]
    # Same source-neutral content yields the same fallback, regardless of provider/insertion.
    identity = value["visible_content_identity"]
    return (-decision["personalized_order_score"],
            -_INFORMATION_LEVEL_ORDER[value["level"]],
            -sum(value["evidence_dimensions"].values()), identity, story.id)


def _substitution_evidence(candidate: dict, existing: dict) -> dict:
    new = {key for key, present in candidate["evidence_dimensions"].items() if present}
    old = {key for key, present in existing["evidence_dimensions"].items() if present}
    gained, lost = sorted(new - old), sorted(old - new)
    supplied_new = {" ".join(text.casefold().split())
                    for examples in candidate.get("evidence_examples", {}).values() for text in examples}
    protected_old = [text for examples in existing.get("evidence_examples", {}).values() for text in examples]
    preserved = all(" ".join(text.casefold().split()) in supplied_new for text in protected_old)
    return {"justified": bool(gained) and not lost and preserved,
            "gained_dimensions": gained, "lost_dimensions": lost,
            "protected_evidence_preserved": preserved,
            "gained_evidence": candidate["evidence"],
            "lost_information": existing.get("visible_information", existing["evidence"]),
            "comparison_limit": "Protected affirmative evidence must be retained; incidental specifications may be traded for paired evidence. Lost visible information is reported explicitly."}


def editorial_information_value(
    story: Story, local_relevance: dict[str, object] | None = None,
) -> dict[str, object]:
    """Describe supplied evidence and repetition; this is not a topical-fit score."""
    suppressed: list[dict[str, str]] = []
    summaries, support = reader_visible_story_content(story, suppressed=suppressed)
    visible = (*summaries, *support)
    cited_keys = {citation.source_item_key for block in visible for citation in block.citations}
    display_sources = _presentation_source_items(story)
    cited_hosts = sorted({_publisher_identity(item) for item in display_sources
                          if item.key in cited_keys})
    direct_research = [
        {"provider": p.source_system, "record_type": p.record_type, "record_id": p.record_id}
        for p in story.provenance if p.source_system in {"arxiv", "pubmed"}
    ]
    retained_details = [block for block in support
                        if block.kind in {"technical_detail", "scientific_detail"}]
    scientific_details = [block for block in support if block.kind == "scientific_detail"]
    technical_features = list(dict.fromkeys(
        feature for block in retained_details if block.kind == "technical_detail"
        for feature in _technical_detail_features(block.text)
    ))
    quantitative_claims = [
        sentence for block in visible for start, end in _sentences(block.text)
        if re.search(r"\b\d[\d,.]*(?:%|°[CF]?)?\b", sentence := block.text[start:end])
    ]
    independent_comparisons = [
        sentence for block in visible for start, end in _sentences(block.text)
        if _INDEPENDENT_COMPARISON.search(sentence := block.text[start:end])
    ]
    civic = (local_relevance or {}).get("civic_significance", {})
    civic_qualified = isinstance(civic, dict) and civic.get("qualifies", False)
    civic_evidence = civic.get("consequence_evidence") if isinstance(civic, dict) else None
    evidence = []
    if direct_research:
        evidence.append("source provenance identifies an arXiv/PubMed record with supplied research text")
    if scientific_details:
        evidence.append(f"{len(scientific_details)} distinct scientific-significance item(s) remain after deduplication")
    if independent_comparisons:
        evidence.append("captured text attributes a comparative result to an independent evaluation")
    if technical_features:
        evidence.append("retained technical details: " + ", ".join(technical_features))
    if quantitative_claims:
        evidence.append(f"{len(quantitative_claims)} retained quantitative claim(s)")
    if retained_details:
        evidence.append(f"{len(retained_details)} nonredundant scientific/technical detail(s)")
    if civic_qualified:
        evidence.append("existing local-civic assessment qualifies" +
                        (f": {civic_evidence}" if civic_evidence else ""))

    # These tiers summarize observable evidence only; they never alter profile fit.
    roles = _information_roles(visible)
    dimensions = {name: bool(evidence) for name, evidence in roles.items()}
    dimensions["civic_consequence"] = bool(civic_qualified)
    for name, examples in roles.items():
        if examples:
            evidence.append(f"supplied {name}: " + examples[0])
    substantive_evidence = bool(
        (dimensions["method"] and dimensions["finding"])
        or (dimensions["implementation"] and dimensions["limitation"])
        or (scientific_details and dimensions["limitation"] and any(block.citations for block in scientific_details))
        or (independent_comparisons and dimensions["finding"]) or civic_qualified
    )
    if substantive_evidence:
        level = "substantial"
    elif retained_details or quantitative_claims or any(dimensions.values()) or len(support) > 0 or len(summaries) > 1:
        level = "supported"
    else:
        level = "limited"
    original_level = level
    if len(suppressed) >= 2 and not (scientific_details or independent_comparisons or civic_qualified):
        level = "limited"
    return {
        "level": level,
        "visible_information": [block.text for block in visible],
        "visible_content_identity": hashlib.sha256((story.title.casefold() + "\n" + "\n".join(block.text for block in visible)).encode()).hexdigest(),
        "evidence_dimensions": dimensions,
        "evidence_examples": roles,
        "evidence": evidence,
        "retained_supporting_block_count": len(support),
        "technical_features": technical_features,
        "independent_comparison_count": len(independent_comparisons),
        "retained_quantitative_claim_count": len(quantitative_claims),
        "distinct_cited_publisher_domain_count": len(cited_hosts),
        "direct_research_records": direct_research,
        "local_civic_qualifies": bool(civic_qualified),
        "suppressed_repeated_claim_count": len(suppressed),
        "repetition_downgrade": (
            f"{original_level} to {level}: {len(suppressed)} repeated claims suppressed"
            if original_level != level else None
        ),
    }


def _ranked_blocks(
    story: Story, blocks: list[StoryContentBlock], *, limit: int,
) -> tuple[StoryContentBlock, ...]:
    summaries = _terms(" ".join(block.text for block in lead_blocks(story)))
    subject = _terms(story.title + " " + " ".join(story.topics))
    ranked = []
    for index, block in enumerate(blocks):
        terms = _terms(block.text)
        novel = terms - summaries
        if len(novel) < 3 or len(novel) / max(1, len(terms)) < 0.18:
            continue
        relevance = len(terms & subject)
        numbers = len(re.findall(r"\b\d+(?:\.\d+)?(?:%|°[CF]?|[A-Za-z]{1,4})?\b", block.text))
        score = len(novel) * 2 + relevance * 5 + min(numbers, 4) * 4 + len(block.citations) * 3
        if block.kind == "technical_detail":
            features = _technical_detail_features(block.text)
            score += min(len(features), 3) * 14
            if _BASIC_TECHNICAL_EXPLANATION.search(block.text):
                score -= 24
        ranked.append((score, relevance, len(novel), -index, block))
    selected = []
    selected_terms = []
    for row in sorted(ranked, reverse=True):
        terms = _terms(row[-1].text)
        if any(
            min(len(terms), len(previous)) >= 7
            and len(terms & previous) / min(len(terms), len(previous)) >= 0.72
            for previous in selected_terms
        ):
            continue
        selected.append(row[-1])
        selected_terms.append(terms)
        if len(selected) == limit:
            break
    return tuple(selected)


def _technical_detail_features(text: str) -> tuple[str, ...]:
    return tuple(label for label, pattern in _TECHNICAL_DETAIL_FEATURES if pattern.search(text))


def block_selection_basis(block: StoryContentBlock) -> str:
    if block.kind == "technical_detail":
        features = _technical_detail_features(block.text)
        if features:
            return "preferred for " + ", ".join(features)
        return "novel technical detail not repeated in the lead"
    if block.kind == "scientific_detail":
        return "source-supplied scientific result, limitation, or interpretation"
    if block.kind == "talking_point":
        return "useful fact not already stated in the lead"
    if block.kind == "timeline":
        return "material milestone needed to explain the current development"
    if block.kind == "perspective":
        return "distinct interpretation relevant to the development"
    return "specific context needed to understand the development"


_NAVIGATION_TITLE_LIMIT = 56
_NAVIGATION_TRAILING_WORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "via", "with"}


def navigation_title(title: str) -> str | None:
    """Create a faithful, word-safe navigation label for long headlines."""
    if len(title) <= _NAVIGATION_TITLE_LIMIT:
        return None
    value = title.rstrip(".")
    review = re.match(r"^From .*?:\s*A Critical Review of\s+(.+)$", value, re.I)
    learning = re.match(r"^Learning a\s+(.+?)\s+Via\s+(.+)$", value, re.I)
    benchmark = re.match(r"^([^:]+):\s*Benchmarking\s+(.+?)\s+Across\s+.+$", value, re.I)
    neural = re.match(
        r"^Neural Interfaces for Bidirectional Sensory Restoration in Limb Prostheses",
        value, re.I,
    )
    if review:
        value = review.group(1)
        value = re.sub(r"([\w-]+) Fusion Brain-Computer Interfaces", r"\1 interfaces", value)
        value = re.sub(r"\bfor\s+(.+)$", lambda match: "for " + match.group(1).lower(), value)
    elif learning:
        subject = re.sub(r"\s+Control Policy$", "", learning.group(1), flags=re.I)
        value = f"{subject} via {learning.group(2)}"
    elif benchmark:
        value = f"{benchmark.group(1)}: {benchmark.group(2)}"
    elif neural:
        value = "Neural interfaces for sensory restoration in limb prostheses"
    if len(value) <= _NAVIGATION_TITLE_LIMIT:
        return value
    if len(value.split()[0]) >= _NAVIGATION_TITLE_LIMIT:
        return value.split()[0] + "…"
    value = value[:_NAVIGATION_TITLE_LIMIT - 1].rsplit(" ", 1)[0].rstrip(" ,:;—-")
    while value and value.split()[-1].casefold() in _NAVIGATION_TRAILING_WORDS:
        value = value.rsplit(" ", 1)[0].rstrip(" ,:;—-")
    if not value:
        return re.match(r"\S+", title).group() + "…"
    return f"{value}…"


def _timeline_blocks(story: Story) -> tuple[StoryContentBlock, ...]:
    timeline = [(index, block) for index, block in enumerate(story.content_blocks)
                if block.kind == "timeline" and _is_complete(block)]
    if len(timeline) <= 3:
        return tuple(block for _, block in timeline)
    dated = []
    for index, block in timeline:
        try:
            raw_date = block.iso_date or ""
            day = (datetime(int(raw_date), 1, 1).date() if re.fullmatch(r"\d{4}", raw_date)
                   else datetime.fromisoformat(raw_date[:10]).date())
        except ValueError:
            continue
        dated.append((day, index, block))
    if len(dated) >= 3:
        selected = sorted(dated, key=lambda row: (row[0], row[1]), reverse=True)[:3]
        milestones = [(day, index, block) for day, index, block in dated
                      if _MILESTONE_CUES.search(block.text)]
        old_context = [(day, index, block) for day, index, block in dated
                       if day < min(row[0] for row in selected) and _BACKGROUND_CUES.search(block.text)]
        if old_context and not any(_BACKGROUND_CUES.search(row[2].text) for row in selected):
            selected[-1] = min(old_context, key=lambda row: (row[0], row[1]))
        elif milestones and not any(_MILESTONE_CUES.search(row[2].text) for row in selected):
            selected[-1] = max(milestones, key=lambda row: (row[0], row[1]))
        return tuple(row[2] for row in sorted(selected, key=lambda row: row[1]))
    return tuple(block for _, block in timeline[-3:])


def _contextual_selection(story: Story) -> tuple[tuple[StoryContentBlock, ...], str | None]:
    original = [block for block in story.content_blocks if _is_complete(block)]
    summaries = list(lead_blocks(story))
    summary_text = " ".join(block.text for block in summaries)
    selected: list[StoryContentBlock] = []
    all_timeline = [block for block in original if block.kind == "timeline"]
    all_dates = {block.iso_date or block.display_date for block in all_timeline
                 if block.iso_date or block.display_date}
    developing = (
        len(all_timeline) >= 2 and len(all_dates) >= 2
        and (bool(_TIMELINE_CUES.search(story.title + " " + summary_text))
             or bool(story.constituent_story_ids))
    )
    timeline = _timeline_blocks(story) if developing else ()
    technical = [block for block in original if block.kind == "technical_detail"]
    scientific = [block for block in original if block.kind == "scientific_detail"]
    talking = [block for block in original
               if block.kind == "talking_point" and not _LOW_VALUE_FACT.search(block.text)]
    perspectives = [block for block in original if block.kind == "perspective"]
    labels = {block.text.split(":", 1)[0].strip().casefold()
              for block in perspectives if ":" in block.text}
    contrastive = [block for block in perspectives if _CONTRAST_CUES.search(block.text)]
    corrections = [block for block in original if block.kind == "context" and block.heading == "Correction"]
    background = [
        block for block in original
        if block.kind == "background" or (
            block.kind == "context" and (block.heading or "").casefold() not in _GENERIC_CONTEXT
            and block.heading != "Correction"
        )
    ]

    science_details = _ranked_blocks(story, scientific, limit=3)
    technical_details = _ranked_blocks(story, technical, limit=3)
    if science_details:
        selected.extend(science_details)
    elif technical_details:
        selected.extend(technical_details)
    elif len(labels) >= 2 and contrastive:
        primary_label = next((label for label in sorted(labels) if label in story.title.casefold()), None)
        counterpart = next((block for block in perspectives
                            if block.text.split(":", 1)[0].strip().casefold() == primary_label), None)
        selected.extend(_ranked_blocks(story, contrastive, limit=1))
        if counterpart and counterpart not in selected:
            selected.append(counterpart)
        elif not counterpart:
            remaining = [block for block in perspectives if block not in selected]
            selected.extend(_ranked_blocks(story, remaining, limit=1))
    elif developing:
        selected.extend(timeline)
    else:
        selected.extend(_ranked_blocks(story, talking, limit=2))

    if story.constituent_story_ids:
        selected.extend(block for block in timeline if block not in selected)
    if corrections:
        selected.extend(block for block in corrections if block not in selected)
    if (not selected and background and _BACKGROUND_CUES.search(story.title + " " + summary_text)):
        selected.extend(_ranked_blocks(story, background, limit=1))

    reasons = []
    if developing and timeline and all(block in selected for block in timeline):
        reasons.append(f"developing chronology retained as a {len(timeline)}-entry timeline")
    selected_details = [block for block in selected
                        if block.kind in {"technical_detail", "scientific_detail"}]
    if selected_details:
        family = "scientific" if any(block.kind == "scientific_detail" for block in selected_details) else "technical"
        reasons.append(f"selected {len(selected_details)} nonredundant {family} details")
        if family == "technical":
            reasons.append(
                "prioritized mechanism, implementation, experimental setup, quantitative results, "
                "and constraints where supplied"
            )
    if any(block.kind == "talking_point" for block in selected):
        reasons.append("added novel factual talking points")
    if contrastive and len(labels) >= 2 and any(block.kind == "perspective" for block in selected):
        reasons.append("included distinct perspectives")
    if background and len(selected) and any(block in selected for block in background):
        reasons.append("added specific background needed to explain the development")
    return tuple(selected), "; ".join(reasons) if reasons else None


def contextual_selection(story: Story) -> tuple[tuple[StoryContentBlock, ...], str | None]:
    """Return the compact optional section and the deterministic selection reason."""
    return _contextual_selection(story)


def story_presentation_type(story: Story) -> str:
    _, selected = reader_visible_story_content(story)
    kinds = {block.kind for block in selected}
    if "perspective" in kinds:
        return "contested/interpretive"
    if "scientific_detail" in kinds:
        return "scientific/academic"
    if "technical_detail" in kinds:
        return "technical"
    return "ordinary"


def _source_host(item: Item) -> str:
    return (urlsplit(item.canonical_url or "").hostname or "").casefold().removeprefix("www.")


def _publisher_identity(item: Item) -> str:
    host = _source_host(item)
    parts = host.split(".")
    if len(parts) > 2 and parts[0] in {"news", "m", "mobile"}:
        host = ".".join(parts[1:])
    return host


def _presentation_source_items(story: Story) -> tuple[Item, ...]:
    """Collapse only an exact dated wire-route duplicate for reader-facing credits."""
    items = tuple(
        item for item in story.source_items
        if item.canonical_url
        and _source_host(item) not in _AGGREGATORS
        and not any(_source_host(item).endswith("." + value) for value in _AGGREGATORS)
    )
    def title_key(item: Item) -> str:
        return re.sub(r"[^a-z0-9]+", " ", html.unescape(item.title or "").casefold()).strip()

    hidden = {
        item.key for item in items
        if _WIRE_PATH.search(urlsplit(item.canonical_url or "").path)
        and item.published_at and title_key(item)
        and any(
            other.key != item.key
            and not _WIRE_PATH.search(urlsplit(other.canonical_url or "").path)
            and _publisher_identity(other) != _publisher_identity(item)
            and other.published_at
            and other.published_at.date() == item.published_at.date()
            and title_key(other) == title_key(item)
            for other in items
        )
    }
    return tuple(item for item in items if item.key not in hidden)


def _plos_attribution(story: Story) -> str:
    provider = next((row.source_system for row in story.provenance), "")
    if provider not in {"plos", "arxiv", "openalex"}:
        return ""
    provenance = next((row for row in story.provenance if row.source_system == provider), None)
    if provenance is None:
        return ""
    metadata = dict(provenance.record_metadata)
    source = next((item for item in story.source_items if item.source_id == provider), None)
    parts = []
    if source and source.author:
        parts.append(html.escape(source.author) + ".")
    if provider != "plos" and source:
        parts.append(html.escape(source.source_name) + ".")
    if metadata.get("journal"):
        parts.append(html.escape(metadata["journal"]) + ".")
    doi = metadata.get("doi")
    if doi:
        doi_url = f"https://doi.org/{html.escape(doi, quote=True)}"
        parts.append(f'DOI: <a href="{doi_url}">{html.escape(doi)}</a>.')
    license_identity = metadata.get("license_identity", "")
    license_url = canonical_source_url(metadata.get("license_url"))
    if license_url:
        license_label = "CC BY 4.0" if "creativecommons.org/licenses/by/4.0" in license_url else (
            license_identity or license_url
        )
        license_text = f'<a href="{html.escape(license_url, quote=True)}">{html.escape(license_label)}</a>'
    else:
        license_text = html.escape(license_identity)
    if license_text:
        if metadata.get("license_status") == "publisher_default_record_exception_unchecked":
            license_text += " (publisher default; record-specific exceptions not checked)"
        parts.append("Source text license: " + license_text + ".")
    return "<p class=\"attribution\"><strong>Attribution:</strong> " + " ".join(parts) + "</p>" if parts else ""


def _primary_source_reason(story: Story, item: Item) -> str | None:
    host = _source_host(item)
    if host in _AGGREGATORS or any(host.endswith("." + value) for value in _AGGREGATORS):
        return None
    url = (item.canonical_url or "").rstrip("/")
    for provenance in story.provenance:
        if (provenance.source_system != "kagi-news" and provenance.provider_url
                and url == provenance.provider_url.rstrip("/")):
            return "canonical URL for the source provider's own record."
    return None


def _source_label(item: Item) -> str:
    host = _source_host(item)
    if host in _SOURCE_LABELS:
        return _SOURCE_LABELS[host]
    if item.source_name and any(char.isspace() for char in item.source_name):
        return item.source_name.strip()
    stem = host.split(".")[0] if host else item.source_name
    words = stem.replace("-", " ").split()
    return " ".join(word.upper() if len(word) <= 4 and word.isalpha() else word.title()
                    for word in words) or "Source"


def representative_sources(
    story: Story, visible_blocks: tuple[StoryContentBlock, ...] | None = None,
) -> tuple[tuple[Item, str], ...]:
    """Choose distinct source destinations from captured record and visible-event evidence."""
    if visible_blocks is None:
        summaries, support = reader_visible_story_content(story)
        blocks = (*summaries, *support)
    else:
        blocks = visible_blocks
    summaries = tuple(block for block in blocks if block.kind == "summary")
    support = tuple(block for block in blocks if block.kind != "summary")
    lead_citations: dict[str, int] = {}
    support_citations: dict[str, int] = {}
    for group, counts in ((summaries, lead_citations), (support, support_citations)):
        for block in group:
            for key in {citation.source_item_key for citation in block.citations}:
                counts[key] = counts.get(key, 0) + 1
    title_terms = _terms(story.title + " " + " ".join(story.locations))
    candidates = []
    for item in _presentation_source_items(story):
        host = _source_host(item)
        primary = _primary_source_reason(story, item)
        overlap = len(title_terms & _terms(item.title))
        lead_cited = lead_citations.get(item.key, 0)
        support_cited = support_citations.get(item.key, 0)
        event_date = story.published_at.date()
        date_distance = abs((item.published_at.date() - event_date).days) if item.published_at else 9999
        syndicated_route = bool(_WIRE_PATH.search(urlsplit(item.canonical_url).path))
        candidates.append((item, primary, lead_cited, support_cited, overlap,
                           date_distance, syndicated_route, _publisher_identity(item)))
    candidates.sort(key=lambda row: (
        not bool(row[1]), -bool(row[2]), -row[4], row[6], row[5], -bool(row[3]), row[7],
        row[0].title.casefold(), row[0].canonical_url or "",
    ))
    chosen: list[tuple[Item, str]] = []
    used_hosts = set()
    for item, primary, lead_cited, support_cited, overlap, date_distance, syndicated, host in candidates:
        if host in used_hosts:
            continue
        reason_parts = []
        if primary:
            reason_parts.append(primary)
        if lead_cited:
            reason_parts.append(f"cited in {lead_cited} visible lead block(s)")
        if support_cited:
            reason_parts.append(f"cited in {support_cited} visible supporting block(s)")
        if overlap:
            reason_parts.append(f"{overlap} story/location terms in article-title overlap")
        if date_distance != 9999:
            reason_parts.append(f"published {date_distance} day(s) from the story date")
        if syndicated:
            reason_parts.append("URL path indicates a possible wire/syndication route")
        reason = "; ".join(reason_parts) or "deterministic fallback among captured source URLs"
        chosen.append((item, reason))
        used_hosts.add(host)
        if len(chosen) == 2:
            break
    return tuple(chosen)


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
_MATH_SYMBOLS = {"%": "%", "times": "×", "cdot": "·", "pm": "±", "leq": "≤",
                 "geq": "≥", "neq": "≠", "approx": "≈", "infty": "∞", "to": "→"}
_MATH_OPERATOR_SYMBOLS = {"×", "·", "±", "≤", "≥", "≠", "≈", "→"}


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
        rendered = _simple_math_xhtml(value[start + 1:end])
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
            if (previous_value and next_index < len(value)
                    and (value[next_index].isalnum() or value[next_index] in "\\([{")):
                return None
            output.append(" ")
            index += 1
            continue
        if char in "_^":
            atom = _math_atom(value, index + 1)
            if atom is None or (char == "_" and not has_base):
                return None
            output.append(f"<{('sub' if char == '_' else 'sup')}>{atom[0]}</{('sub' if char == '_' else 'sup')}>")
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


def _latex_inline_xhtml(value: str) -> str:
    output: list[str] = []
    index = 0
    while index < len(value):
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
                    body = _latex_inline_xhtml(value[group_start + 1:group_end])
                    output.append(f"<{tag}>{body}</{tag}>")
                    index = group_end + 1
                    continue
        if value[index] == "$":
            end = value.find("$", index + 1)
            if end >= 0:
                expression = value[index + 1:end]
                rendered = _simple_math_xhtml(expression)
                if rendered is not None:
                    output.append(rendered)
                    index = end + 1
                    continue
                if "\\" in expression or re.search(r"[_^]", expression):
                    output.append(f'<code class="math-fallback">{html.escape(value[index:end + 1])}</code>')
                    index = end + 1
                    continue
        output.append(html.escape(value[index]))
        index += 1
    return "".join(output)


def _render_cited_text(block: StoryContentBlock, sources: dict[str, Item]) -> str:
    for citation in block.citations:
        item = sources.get(citation.source_item_key)
        if item is None or not item.canonical_url:
            raise ValueError(f"citation refers to missing source Item: {citation.source_item_key}")
    text = re.sub(r"\s+([,.;:!?])", r"\1", block.text)
    trimmed = text.rstrip()
    quote_trimmed = re.sub(r"[\"'’”»]+$", "", trimmed)
    terminal = re.search(r"[.!?。！？][\"'’”»)\]}]*$", trimmed)
    words = re.findall(r"\b[\w'-]+\b", trimmed)
    if (not terminal and not _INCOMPLETE_END.search(quote_trimmed)
            and len(words) >= 4 and _PROSE_CLAUSE.search(trimmed)
            and not (len(words) <= 10 and _SPECIFICATION_VALUE.search(trimmed))
            and not re.fullmatch(r"(?:https?://|www\.)\S+", trimmed, re.I)
            and not (trimmed.startswith("`") and trimmed.endswith("`"))):
        closing_quotes = re.search(r"[\"'’”»]+$", trimmed)
        if closing_quotes:
            trimmed = trimmed[:closing_quotes.start()] + "." + closing_quotes.group()
        else:
            trimmed += "."
        text = trimmed + text[len(text.rstrip()):]
    return _latex_inline_xhtml(text)


def render_story_xhtml(story: Story) -> str:
    source_items = tuple(story.source_items)
    sources = {item.key: item for item in source_items}
    summaries, supporting = reader_visible_story_content(story)
    summaries = list(summaries)
    supporting = list(supporting)
    visible_blocks = tuple(summaries + list(supporting))
    output: list[str] = []
    for block in summaries:
        cited = _render_cited_text(block, sources)
        label = f"<strong>{html.escape(block.heading)}:</strong> " if block.heading else ""
        output.append(f'<p class="summary">{label}{cited}</p>')

    technical = [block for block in supporting if block.kind == "technical_detail"]
    if technical:
        output.append('<section><h3 class="editorial-label">Technical details</h3><ul>')
        output.extend(f"<li>{_render_cited_text(block, sources)}</li>" for block in technical)
        output.append("</ul></section>")
    scientific = [block for block in supporting if block.kind == "scientific_detail"]
    if scientific:
        output.append('<section><h3 class="editorial-label">Scientific significance</h3><ul>')
        output.extend(f"<li>{_render_cited_text(block, sources)}</li>" for block in scientific)
        output.append("</ul></section>")

    talking = [block for block in supporting if block.kind == "talking_point"]
    if talking:
        output.append('<ul class="key-facts">')
        output.extend(f"<li>{_render_cited_text(block, sources)}</li>" for block in talking)
        output.append("</ul>")

    timeline = [block for block in supporting if block.kind == "timeline"]
    if timeline:
        output.append('<section class="timeline"><h3>Timeline</h3><ol>')
        for block in timeline:
            date = html.escape(block.display_date or "")
            date_attr = (f' datetime="{html.escape(block.iso_date, quote=True)}"'
                         if block.iso_date else "")
            when = f"<time{date_attr}>{date}</time> — " if date else ""
            output.append(f"<li>{when}{_render_cited_text(block, sources)}</li>")
        output.append("</ol></section>")
    perspectives = [block for block in supporting if block.kind == "perspective"]
    if perspectives:
        output.append('<section><h3>Perspectives</h3>')
        output.extend(f"<p>{_render_cited_text(block, sources)}</p>" for block in perspectives)
        output.append("</section>")
    contexts = [block for block in supporting if block.kind in {"background", "context"}]
    for block in contexts:
        heading = block.heading or ("Background" if block.kind == "background" else "Context")
        if heading and heading.casefold() != "correction":
            output.append(f"<h3>{html.escape(heading)}</h3>")
        output.append(f"<p>{_render_cited_text(block, sources)}</p>")
    attribution = _plos_attribution(story)
    if attribution:
        output.append(attribution)
    representatives = representative_sources(story, visible_blocks)
    if representatives:
        links = [f'<a href="{html.escape(item.canonical_url or "", quote=True)}">{html.escape(_source_label(item))}</a>'
                 for item, _ in representatives]
        remaining = len({_publisher_identity(item) for item in _presentation_source_items(story)}) - len(representatives)
        line = "Sources: " + " · ".join(links)
        if remaining > 0:
            line += f" · +{remaining} more"
        output.append(f'<p class="sources">{line}</p>')
    return "".join(output)


def rendered_story_cost(story: Story) -> tuple[int, str]:
    body = render_story_xhtml(story)
    display_date = _story_publication_date_label(story)
    representatives = representative_sources(story)
    source = representatives[0][0] if representatives else (story.source_items[0] if story.source_items else None)
    source_name = source.source_name if source else ""
    image = next((value for value in story.image_candidates if value.data), None)
    image_credit = f"Credit {image.credit}" if image and image.credit else ""
    rendered_text = " ".join(
        f"{story.title} {source_name} {display_date} ~1 min {_text_content(body)} "
        f"{image.caption if image else ''} {image_credit} Read original".split()
    )
    return estimate_reading_seconds(rendered_text, words_per_minute=200), body


def rendered_story_word_count(story: Story) -> int:
    body = render_story_xhtml(story)
    display_date = _story_publication_date_label(story)
    representatives = representative_sources(story)
    source = representatives[0][0] if representatives else (story.source_items[0] if story.source_items else None)
    source_name = source.source_name if source else ""
    image = next((value for value in story.image_candidates if value.data), None)
    credit = f"Credit {image.credit}" if image and image.credit else ""
    text = " ".join(
        f"{story.title} {source_name} {display_date} ~1 min {_text_content(body)} "
        f"{image.caption if image else ''} {credit} Read original".split()
    )
    return effective_word_count(text)


def _story_publication_date_label(story: Story) -> str:
    for provenance in story.provenance:
        label = dict(provenance.record_metadata).get("publication_date_display")
        if label:
            return label
    published = story.published_at
    if published is None:
        return ""
    months = ("January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December")
    return f"{published.day} {months[published.month - 1]} {published.year}"


def _explicit_story_publication_date_label(story: Story) -> str | None:
    for provenance in story.provenance:
        label = dict(provenance.record_metadata).get("publication_date_display")
        if label:
            return label
    return None


def _block_signature(block: StoryContentBlock) -> str:
    value = {
        "kind": block.kind,
        "heading": block.heading,
        "text": " ".join(block.text.casefold().split()),
        "display_date": " ".join((block.display_date or "").casefold().split()),
        "iso_date": block.iso_date,
        "citations": [(citation.source_item_key, citation.offset)
                      for citation in block.citations],
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _story_text(story: Story) -> str:
    return "\n".join(
        " ".join(value for value in (block.display_date, block.iso_date, block.text) if value)
        for block in story.content_blocks if block.kind != "sources"
    )


def _source_urls(story: Story) -> set[str]:
    return {url for item in story.source_items
            if (url := canonical_source_url(item.canonical_url))}


_AGENT_TERM = re.compile(r"\bagents?\b", re.I)
_SECURITY_EVENT = re.compile(
    r"\b(?:hack\w*|cyber\w*|attack\w*|unauthori[sz]\w*|breach\w*|security|intrusion\w*|rogue|leak\w*)\b",
    re.I,
)
_BUNDLE_TITLE_CUES = re.compile(
    r"\b(?:investigat\w*|review\w*|rogue|hack\w*|security|attack\w*|leak\w*)\b",
    re.I,
)


def _agent_incident_relationship(left: Story, right: Story) -> dict[str, object] | None:
    """Strong, pairwise evidence for one morning story about related agent incidents."""
    if not all(any(p.source_system == "kagi-news" for p in story.provenance)
               for story in (left, right)):
        return None
    entities = set(re.findall(r"\b[A-Z][A-Za-z0-9]{2,}\b", left.title)) & set(
        re.findall(r"\b[A-Z][A-Za-z0-9]{2,}\b", right.title)
    )
    if not entities or abs((left.published_at - right.published_at).days) > 2:
        return None
    texts = [_story_text(story) + " " + story.title for story in (left, right)]
    if not all(_AGENT_TERM.search(value) and _SECURITY_EVENT.search(value) for value in texts):
        return None
    if not all(any(block.kind == "technical_detail" for block in story.content_blocks)
               for story in (left, right)):
        return None
    left_urls, right_urls = _source_urls(left), _source_urls(right)
    shared = len(left_urls & right_urls)
    smaller = min(len(left_urls), len(right_urls))
    if shared < 3 or not smaller or shared / smaller < 0.25:
        return None
    return {
        "shared_title_entities": sorted(entities),
        "date_distance_days": abs((left.published_at - right.published_at).days),
        "shared_source_urls": shared,
        "smaller_source_count": smaller,
        "source_overlap_ratio": round(shared / smaller, 3),
        "both_have_technical_details": True,
        "relationship": "same named organization and agent-security theme, close publication dates, and overlapping reporting",
    }


def _editorial_bundle_title(stories: tuple[Story, ...]) -> str:
    return max(stories, key=lambda story: len(_BUNDLE_TITLE_CUES.findall(story.title))).title


def _editorial_bundle(
    components: tuple[Story, ...],
) -> tuple[Story, str]:
    component_ids = tuple(sorted(story.id for story in components))
    bundle_id = "kaagu:bundle:" + hashlib.sha256(
        "\n".join(component_ids).encode()
    ).hexdigest()
    lead = components[0]
    sources = {item.key: item for story in components for item in story.source_items}
    provenance = []
    seen_provenance = set()
    for story in components:
        for value in story.provenance:
            identity = (value.source_system, value.record_id, value.group_id,
                        value.group_label, value.provider_url)
            if identity not in seen_provenance:
                seen_provenance.add(identity)
                provenance.append(value)
    blocks = list(lead_blocks(lead))
    signatures = {_block_signature(block) for block in blocks}
    for story in components:
        for block in story.content_blocks:
            if block.kind == "summary":
                continue
            signature = _block_signature(block)
            if signature not in signatures:
                signatures.add(signature)
                blocks.append(block)
    display_story = replace(
        lead,
        title=_editorial_bundle_title(components),
        source_items=tuple(sources.values()),
        topics=tuple(dict.fromkeys(topic for story in components for topic in story.topics)),
        locations=tuple(dict.fromkeys(place for story in components for place in story.locations)),
        broader_consequences=tuple(dict.fromkeys(
            value for story in components for value in story.broader_consequences
        )),
        content_blocks=tuple(blocks),
        provenance=tuple(provenance),
        constituent_story_ids=tuple(story.id for story in components),
    )
    return display_story, bundle_id


def _strong_url_overlap(left: set[str], right: set[str]) -> bool:
    shared = len(left & right)
    smaller = min(len(left), len(right))
    return shared >= 2 and smaller > 0 and shared / smaller >= 0.5


def _continuity_ids(stories: tuple[Story, ...], history: dict) -> tuple[Story, ...]:
    prior = history.get("stories", {}) if isinstance(history, dict) else {}
    unused = set(prior)
    result = []
    for story in stories:
        current_urls = _source_urls(story)
        matches = []
        for story_id in unused:
            row = prior.get(story_id, {})
            previous_urls = {url for value in row.get("source_urls", [])
                             if (url := canonical_source_url(value))}
            if _strong_url_overlap(current_urls, previous_urls):
                matches.append((len(current_urls & previous_urls), story_id))
        if matches:
            matches.sort(key=lambda value: (-value[0], value[1]))
            if len(matches) == 1 or matches[0][0] > matches[1][0]:
                identity = matches[0][1]
                unused.remove(identity)
                story = replace(story, id=identity)
        result.append(story)
    return tuple(result)


def _continuity(story: Story, previous: dict | None) -> tuple[str, str, list[dict[str, object]]]:
    current_claims = material_update_claims(_story_text(story))
    if not previous:
        return "new", "No previous issued version matched this source evidence.", current_claims
    previous_claims = stored_update_claims(previous)
    new_claims = new_update_claims(current_claims, previous_claims)
    previous_blocks = set(previous.get("block_signatures", []))
    new_structured = [block for block in story.content_blocks
                      if block.kind != "sources" and _block_signature(block) not in previous_blocks]
    if new_claims or new_structured:
        return "updated", "New material claims or structured content were added.", new_claims
    return "unchanged", "No material claim or structured-content change was found.", []


def _profile_match_text(value: str, topic: str) -> str:
    text = value.casefold()
    if topic == "artificial_intelligence":
        text = re.sub(r"\bai\b", "artificial intelligence", text)
    if topic == "science":
        text = re.sub(r"\bresearchers?\b", "research", text)
        text = re.sub(r"\bscientists?\b", "scientific", text)
        text = re.sub(r"\bstudies\b|\bstudied\b|\bstudy\b", "research", text)
    return text


def _normalized_alias_text(value: str) -> str:
    return re.sub(r"\s+", " ", _PROFILE_DASH.sub(
        " ", unicodedata.normalize("NFKC", value).casefold()
    )).strip()


def _profile_alias_matches(text: str, topic: str, aliases: tuple[str, ...], title: str | None = None) -> bool:
    normalized_text = _normalized_alias_text(text)
    normalized_title = _normalized_alias_text(title) if title is not None else None
    for alias in aliases:
        normalized_alias = _normalized_alias_text(alias)
        if not has_term(normalized_text, (normalized_alias,)):
            continue
        if (normalized_title is not None and not has_term(normalized_title, (normalized_alias,))
                and topic != "robotics"):
            continue
        context = _PROFILE_ALIAS_CONTEXT.get((topic, alias))
        if context and not has_term(normalized_text, context):
            continue
        return True
    return False


def _profile_term_matches(text: str, topic: str, term: str) -> bool:
    if has_term(text, (term,)):
        return True
    return _profile_alias_matches(text, topic, (term,))


def _profile_topic_match(text: str, topic: str, title: str | None = None) -> bool:
    if (topic == "psychology" and has_term(text, _ROBOT_PSYCHOLOGY_LURES)
            and not has_term(text, _HUMAN_PSYCHOLOGY_CONTEXT)):
        return False
    if topic == "emg" and has_term(text, ("emg",)) and not has_term(
            text, _PROFILE_ALIAS_CONTEXT[("emg", "emg")]):
        return False
    if topic == "biosignals" and has_term(text, ("eeg",)) and not has_term(
            text, _PROFILE_ALIAS_CONTEXT[("biosignals", "eeg")]):
        return False
    if profile_topic_matches(text, topic, title):
        return True
    aliases = _PROFILE_TOPIC_ALIASES.get(topic, ())
    return _profile_alias_matches(text, topic, aliases, title) if aliases else False


def _profile_evidence(story: Story, topic: str, *, broad: bool = False) -> dict[str, object]:
    blocks = [("title", story.title)] + [(block.kind, block.text) for block in story.content_blocks]
    content = " ".join(value for _, value in blocks)
    source_metadata = " ".join(item.source_name + " " + item.title for item in story.source_items)
    normalized_text = _profile_match_text(content, topic)
    normalized_title = _profile_match_text(story.title, topic)
    vocabulary = tuple(dict.fromkeys((*profile_terms(topic), *_PROFILE_TOPIC_ALIASES.get(topic, ()))))
    if broad and vocabulary == (topic.replace("_", " "),) and "_" in topic:
        vocabulary = tuple(part for part in topic.split("_") if part not in {"and", "of"})
    content_match = _profile_topic_match(normalized_text, topic, normalized_title)
    if not content_match and broad and vocabulary != profile_terms(topic):
        content_match = any(_profile_term_matches(normalized_text, topic, term) for term in vocabulary)
    source_text = _profile_match_text(source_metadata, topic)
    metadata_match = bool(source_metadata) and _profile_topic_match(source_text, topic)
    if not metadata_match and broad and vocabulary != profile_terms(topic):
        metadata_match = any(_profile_term_matches(source_text, topic, term) for term in vocabulary)
    content_terms = [term for term in vocabulary if _profile_term_matches(normalized_text, topic, term)]
    ai_specific = topic == "artificial_intelligence" and bool(re.search(r"\bai\b", content, re.I)) and any(
        block.kind in {"technical_detail", "scientific_detail"} and _AI_MECHANISM.search(block.text)
        for block in story.content_blocks
    )
    metadata_supported = metadata_match and bool(content_terms) and any(
        block.kind in {"technical_detail", "scientific_detail"} for block in story.content_blocks
    )
    if not (content_match or ai_specific or metadata_supported):
        return {}

    evidence_terms = list(content_terms)
    evidence_terms.extend(term for term in vocabulary
                          if metadata_supported and _profile_term_matches(
                              _profile_match_text(source_metadata, topic), topic, term))
    if topic == "artificial_intelligence" and re.search(r"\bai\b", content, re.I):
        evidence_terms.append("AI")
    if topic == "science":
        for term in ("researcher", "scientist"):
            if has_term(content.casefold(), (term,)):
                evidence_terms.append(term)

    evidence_blocks = []
    for kind, value in blocks:
        normalized = _profile_match_text(value, topic)
        term_match = any(_profile_term_matches(normalized, topic, term) for term in vocabulary)
        mechanism_match = (
            topic == "artificial_intelligence" and ai_specific
            and kind in {"technical_detail", "scientific_detail"}
            and bool(_AI_MECHANISM.search(value))
        )
        if term_match or mechanism_match or (
            topic == "artificial_intelligence" and re.search(r"\bai\b", value, re.I)
        ):
            evidence_blocks.append({"kind": kind, "text": value})
    summary_blocks = [{"kind": kind, "text": value} for kind, value in blocks
                      if kind == "summary"]
    detailed_summary_evidence = _summary_detail_evidence({"evidence_blocks": summary_blocks})
    if detailed_summary_evidence and _profile_topic_match(normalized_title, topic):
        evidence_blocks.extend(block for block in summary_blocks if block not in evidence_blocks)
    evidence_blocks.sort(key=lambda block: _FIT_EVIDENCE_QUALITY.get(block["kind"], 0), reverse=True)
    categories = list(dict.fromkeys(
        provenance.group_label for provenance in story.provenance if provenance.group_label
    ))
    category_evidence = [category for category in categories if _profile_topic_match(
        _profile_match_text(category, topic), topic
    )]
    source_evidence = []
    for item in story.source_items:
        source_text = f"{item.source_name} {item.title}"
        if _profile_topic_match(_profile_match_text(source_text, topic), topic):
            source_evidence.append({"source": item.source_name, "title": item.title})
    return {
        "interest": topic,
        "evidence_terms": list(dict.fromkeys(evidence_terms)),
        "evidence_blocks": evidence_blocks[:6],
        "summary_detail_evidence": detailed_summary_evidence,
        "source_metadata_match": metadata_match,
        "source_metadata_evidence": source_evidence[:3],
        "category_evidence": category_evidence,
    }


def _summary_detail_evidence(match: dict[str, object]) -> list[str]:
    if "summary_detail_evidence" in match:
        return list(match["summary_detail_evidence"])
    text = " ".join(block["text"] for block in match["evidence_blocks"]
                    if block["kind"] == "summary")
    if len(_SUMMARY_WORDS.findall(text)) < 70:
        return []
    features = [label for label, pattern in _TECHNICAL_DETAIL_FEATURES if pattern.search(text)]
    return features if len(features) >= 2 else []


def _fit_evidence_quality(match: dict[str, object]) -> tuple[float, str]:
    blocks = match["evidence_blocks"]
    quality = max(
        (_FIT_EVIDENCE_QUALITY.get(block["kind"], 0) for block in blocks),
        default=0.0,
    )
    detailed_summary = _summary_detail_evidence(match)
    if detailed_summary:
        quality = max(quality, 1.5)
    kinds = {block["kind"] for block in blocks}
    if detailed_summary:
        breadth = "detailed_summary"
    elif kinds & {"title", "summary"}:
        breadth = "title_or_summary"
    elif blocks:
        breadth = "multiple_supporting_blocks" if len(blocks) > 1 else "single_supporting_block"
        quality *= 0.65 if kinds & {"technical_detail", "scientific_detail"} else 0.4
    else:
        breadth = "no_text_evidence"
    return round(quality, 3), breadth


def _place_match(text: str, place: str, *, city: bool = False) -> bool:
    def folded(value: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                       if not unicodedata.combining(c))

    name = folded(place)
    variants = {name, name.replace("sh", "s")} if city else {name}
    return any(bool(re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", folded(text)))
               for value in variants if value)


def _local_civic_significance(
    story: Story, scope: str, appetite: int, policy: str,
) -> dict[str, object]:
    title_context = _CIVIC_TITLE_CONTEXT.search(story.title)
    title_action = _CIVIC_TITLE_ACTION.search(story.title)
    material = " ".join(
        block.text for block in story.content_blocks
        if block.kind in {"summary", "technical_detail", "scientific_detail", "timeline"}
    )
    consequence = _CIVIC_CONSEQUENCE.search(material)
    protest = bool(_CIVIC_PROTEST.search(story.title))
    domains = sorted({host for item in story.source_items
                      if (host := _source_host(item)) and host not in _AGGREGATORS
                      and not any(host.endswith("." + value) for value in _AGGREGATORS)})
    qualifies = (
        appetite > 0 and policy != "none" and scope != "non_local"
        and len(domains) >= 3 and title_context and title_action and consequence
    )
    return {
        "event_type": "protest_or_public_disruption" if protest else "governance_decision",
        "qualifies": bool(qualifies),
        "scope": scope,
        "title_context_evidence": title_context.group(0) if title_context else None,
        "title_action_evidence": title_action.group(0) if title_action else None,
        "consequence_evidence": consequence.group(0) if consequence else None,
        "distinct_source_domains": len(domains),
        "source_domains": domains[:8],
        "required_source_domains": 3,
        "reason": (
            "material local civic action and consequence supported by at least three source domains"
            if qualifies else "insufficient combined evidence of local civic consequence"
        ),
    }


def _local_relevance(story: Story, profile: ReaderProfile) -> dict[str, object]:
    local = profile.local_information
    lead = story.title + " " + " ".join(block.text for block in story.content_blocks
                                        if block.kind == "summary")
    places = [("story_location", value) for value in story.locations]
    places.append(("title_summary", lead))
    # Category provenance is a fallback when the record has no place metadata.
    groups = [("category_provenance", value.group_label) for value in story.provenance
              if value.group_label and not story.locations]
    country = profile.country_region or (profile.location if not profile.city else "")
    city_hits = [(kind, value) for kind, value in places
                 if profile.city and _place_match(value, profile.city, city=True)]
    country_hits = [(kind, value) for kind, value in places + groups
                    if country and _place_match(value, country)]
    nearby_hits = [(kind, value) for kind, value in places + groups
                   if any(region.casefold() != country.casefold() and _place_match(value, region)
                          for region in profile.nearby_regions)]
    scope, hits = (
        ("city", city_hits) if city_hits else ("country", country_hits) if country_hits else
        ("nearby", nearby_hits) if nearby_hits else ("non_local", [])
    )
    texts = [("title", story.title)]
    texts.extend((block.kind, block.text) for block in story.content_blocks
                 if block.kind != "sources")
    lead_texts = [(kind, value) for kind, value in texts if kind in {"title", "summary"}]
    usefulness = []
    for category in local.useful_categories:
        vocabulary = _LOCAL_USEFUL_TERMS.get(category, (category.replace("_", " "),))
        match = next(((kind, value, term) for kind, value in lead_texts for term in vocabulary
                      if has_term(value, (term,))), None)
        if match:
            kind, value, term = match
            usefulness.append({"category": category, "kind": kind, "term": term,
                               "text": value[:220]})
    material = " ".join(value for _, value in texts)
    action = _LOCAL_ACTION.search(material)
    utility = _LOCAL_UTILITY.search(material)
    exception = _LOCAL_EXCEPTION.search(material)
    civic = _local_civic_significance(story, scope, local.appetite, local.policy)
    qualifies = (local.appetite > 0 and local.policy != "none" and scope != "non_local"
                 and (local.policy != "exception_only" or bool(exception))
                 and (local.policy != "utility_only" or bool(utility))
                 and bool(exception or (usefulness and action))) or civic["qualifies"]
    if qualifies:
        reason = ("material local civic or governance development with broad source coverage"
                  if civic["qualifies"] else
                  "exceptional local development allowed by policy" if exception and not usefulness
                  else "local development has configured usefulness and a concrete action or consequence")
    elif local.appetite == 0 or local.policy == "none":
        reason = "local information disabled by ReaderProfile"
    elif scope == "non_local":
        reason = "no configured local or nearby place evidence"
    elif local.policy == "exception_only" and not exception:
        reason = "local policy requires an exceptional development"
    elif local.policy == "utility_only" and not utility:
        reason = "local policy requires actionable reader utility"
    else:
        reason = "locality without a configured useful subject and concrete development"
    ordinary_contribution = (local.appetite * {"city": 1.0, "country": 0.8,
                                                "nearby": 0.5, "non_local": 0.0}[scope]
                             * (1.0 if utility or exception else 0.8)) if qualifies else 0.0
    civic_contribution = (local.appetite * 5.0
                          * {"city": 1.0, "country": 1.0, "nearby": 0.5,
                             "non_local": 0.0}[scope]) if civic["qualifies"] else 0.0
    civic["contribution"] = round(civic_contribution, 3)
    civic["scoring_basis"] = "local appetite × 5 × scope factor; maxed with ordinary local fit"
    contribution = round(max(ordinary_contribution, civic_contribution), 3)
    return {
        "scope": scope,
        "scope_evidence": [{"kind": kind, "text": value[:220]} for kind, value in hits[:3]],
        "appetite": local.appetite, "policy": local.policy,
        "usefulness_evidence": usefulness,
        "action_evidence": action.group(0) if action else None,
        "utility_evidence": utility.group(0) if utility else None,
        "exception_evidence": exception.group(0) if exception else None,
        "civic_significance": civic,
        "qualifies": qualifies, "contribution": contribution, "reason": reason,
    }


def profile_relevance(story: Story, profile: ReaderProfile) -> dict[str, object]:
    """Project topical and local ReaderProfile preferences onto a rich Story."""
    configured = []
    configured.extend((topic, weight, "specific")
                      for topic, weight in profile.specific_interests.items() if weight)
    configured.extend((topic, weight, "broad")
                      for topic, weight in profile.broad_interests.items() if weight)
    if not configured:
        configured.extend((topic, weight, "specific")
                          for topic, weight in profile.interests.items() if weight)
    configured_topics = {topic for topic, _, _ in configured}
    configured.extend((topic, weight, "broad") for topic, weight in profile.interests.items()
                      if weight and topic not in configured_topics)

    matches = []
    for topic, weight, level in configured:
        evidence = _profile_evidence(story, topic, broad=level == "broad")
        context = profile.contextual_interests.get(topic, ())
        context_text = " ".join((story.title, *(block.text for block in story.content_blocks)))
        if context and not any(has_term(context_text, (term,)) for term in context):
            evidence = {}
        if evidence:
            matches.append({**evidence, "weight": weight, "level": level})

    specific = [match for match in matches if match["level"] == "specific"]
    broad = [match for match in matches if match["level"] == "broad"]
    material_blocks = [block for block in story.content_blocks
                       if block.kind in {"technical_detail", "scientific_detail"}]
    non_summary_blocks = [block for block in story.content_blocks if block.kind != "summary"]

    admitted_specific = [match for match in specific if match["interest"] != "artificial_intelligence"]
    ai_match = any(match["interest"] == "artificial_intelligence" for match in specific)
    ai_substantive = ai_match and any(
        block.kind in {"technical_detail", "scientific_detail"}
        and _AI_MECHANISM.search(block.text)
        for block in story.content_blocks
    )
    supported_broad = []
    for match in broad:
        topic = match["interest"]
        if topic in {"business_economy", "politics_government", "national_affairs",
                     "world_affairs", "world"}:
            continue
        evidence_support = any(block["kind"] not in {"title", "summary"}
                               for block in match["evidence_blocks"])
        evidence_text = {block["text"] for block in match["evidence_blocks"]}
        material_support = any(block.kind in {"technical_detail", "scientific_detail"}
                               and block.text in evidence_text for block in story.content_blocks)
        if topic == "science":
            supported = material_support or (len(non_summary_blocks) >= 2 and evidence_support)
        elif topic == "technology":
            supported = any(block.kind == "technical_detail" and block.text in evidence_text
                            and _AI_MECHANISM.search(block.text)
                            for block in story.content_blocks)
        else:
            supported = material_support or evidence_support
        if supported:
            supported_broad.append(match)

    topical_passed = bool(admitted_specific or ai_substantive or supported_broad)
    local_relevance = _local_relevance(story, profile)
    passed = topical_passed or local_relevance["qualifies"]
    if admitted_specific:
        specificity = "specific"
        reason = "matches configured specific interest(s): " + ", ".join(
            match["interest"] for match in admitted_specific
        )
    elif ai_substantive:
        specificity = "structured_ai"
        reason = "AI interest is supported by technical/scientific story detail"
    elif supported_broad:
        specificity = "structured_broad"
        reason = "broad interest is supported by substantive supplied content: " + ", ".join(
            match["interest"] for match in supported_broad
        )
    elif local_relevance["qualifies"]:
        specificity = "local"
        reason = local_relevance["reason"]
    elif matches:
        specificity = "insufficient"
        reason = "text mentions only broad or unsupported interests; no meaningful specific material"
    else:
        specificity = "none"
        reason = "no configured profile interest found in title, rich story content, or source metadata"

    qualified_specific = {match["interest"] for match in admitted_specific}
    if ai_substantive:
        qualified_specific.add("artificial_intelligence")
    qualified_broad = {match["interest"] for match in supported_broad}
    scored_matches = []
    for match in matches:
        evidence_quality, evidence_breadth = _fit_evidence_quality(match)
        level = match["level"]
        gate_qualified = (
            match["interest"] in (qualified_specific if level == "specific" else qualified_broad)
        )
        multiplier = _SPECIFIC_FIT_MULTIPLIER if level == "specific" else _BROAD_FIT_MULTIPLIER
        contribution = float(match["weight"]) * evidence_quality * multiplier if gate_qualified else 0.0
        metadata_bonus = 0.15 if gate_qualified and match["source_metadata_match"] and evidence_quality else 0.0
        raw_contribution = round(contribution + metadata_bonus, 3)
        strength = (
            "strong" if evidence_quality >= 1.5 else
            "meaningful" if evidence_quality >= 0.9 else
            "weak" if evidence_quality else "none"
        )
        scored_matches.append({
            **match,
            "evidence_quality": evidence_quality,
            "evidence_breadth": evidence_breadth,
            "summary_detail_evidence": _summary_detail_evidence(match),
            "evidence_block_count": len(match["evidence_blocks"]),
            "evidence_strength": strength,
            "gate_qualified": gate_qualified,
            "metadata_bonus": metadata_bonus,
            "raw_fit_contribution": raw_contribution,
            "fit_contribution": 0.0,
            "fit_contribution_factor": 0.0,
            "fit_contribution_capped": False,
            "fit_contribution_reason": "not_gate_qualified" if not gate_qualified else "pending_normalization",
        })
    for level, factors in (("specific", _SPECIFIC_FIT_FACTORS), ("broad", _BROAD_FIT_FACTORS)):
        ranked = sorted(
            (match for match in scored_matches
             if match["level"] == level and match["gate_qualified"]),
            key=lambda match: (-match["raw_fit_contribution"], match["interest"]),
        )
        for index, match in enumerate(ranked):
            factor = factors[index] if index < len(factors) else 0.0
            retained = round(match["raw_fit_contribution"] * factor, 3)
            match["fit_contribution_factor"] = factor
            match["fit_contribution"] = retained
            match["fit_contribution_capped"] = retained < match["raw_fit_contribution"]
            match["fit_contribution_reason"] = (
                f"strongest_{level}_match" if factor == 1.0 else
                f"additional_{level}_match_diminished" if factor else
                f"additional_{level}_match_capped"
            )
    scored_matches.sort(key=lambda match: (
        -match["fit_contribution"], -match["raw_fit_contribution"], match["interest"],
    ))
    specific_score = round(sum(match["fit_contribution"] for match in scored_matches
                               if match["level"] == "specific"), 3)
    broad_score = round(sum(match["fit_contribution"] for match in scored_matches
                            if match["level"] == "broad"), 3)
    score = round(specific_score + broad_score + local_relevance["contribution"], 3)
    return {
        "matched_interests": scored_matches,
        "evidence_terms": list(dict.fromkeys(
            term for match in scored_matches for term in match["evidence_terms"]
        )),
        "relevance": "relevant" if passed else "insufficient",
        "specificity": specificity,
        "topical_passed": topical_passed,
        "passed": passed,
        "score": score,
        "profile_fit_score": score,
        "specific_interest_score": specific_score,
        "broad_interest_score": broad_score,
        "local_fit_score": local_relevance["contribution"],
        "local_relevance": local_relevance,
        "reason": reason,
    }


def _matches_exclusion_term(term: str, content: str) -> bool:
    folded = term.casefold()
    if any("\u3400" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af" for ch in folded):
        return folded in content
    return bool(re.search(rf"(?<!\w){re.escape(folded)}s?(?!\w)", content))


def _excluded(
    story: Story, profile: ReaderProfile, local_relevance: dict[str, object] | None = None,
) -> str | None:
    content = (story.title + " " + _story_text(story)).casefold()
    civic = (local_relevance or {}).get("civic_significance", {})
    return next((term for term in profile.exclusions
                 if _matches_exclusion_term(term, content)
                 and not (term.casefold() == "crime" and civic.get("qualifies"))), None)


def _profile_seconds(profile: ReaderProfile) -> tuple[int, int]:
    target = profile.target_reading_minutes * 60
    maximum_minutes = profile.maximum_reading_minutes or profile.target_reading_minutes
    maximum = maximum_minutes * 60
    if target <= 0 or maximum < target:
        raise ValueError("profile maximum reading time must be at least its positive target")
    return target, maximum


def _make_history_entry(story: Story, previous: dict | None, claims: list[dict[str, object]], at: datetime) -> dict:
    prior_claims = stored_update_claims(previous) if previous else []
    all_claims = merge_update_claims(prior_claims, claims)
    return {
        "title": story.title,
        "source_urls": sorted(_source_urls(story) | {
            url for value in (previous or {}).get("source_urls", [])
            if (url := canonical_source_url(value))
        }),
        "update_claims": all_claims,
        "update_fingerprint": update_fingerprint(all_claims),
        "block_signatures": sorted(_block_signature(block) for block in story.content_blocks
                                    if block.kind != "sources"),
        "published_in": at.isoformat(),
    }


def _bundle_decision(
    bundle_id: str, story: Story, components: tuple[Story, ...],
    component_decisions: tuple[dict[str, object], ...], cost: int,
    evidence: dict[str, object],
) -> dict[str, object]:
    active = [(component, decision) for component, decision in
              zip(components, component_decisions, strict=True)
              if decision["pre_bundle_status"] == "eligible"]
    strongest = max(active, key=lambda pair: pair[1]["personalized_order_score"])[1]
    providers = list(dict.fromkeys(
        provider for decision in component_decisions for provider in decision["providers"]
    ))
    categories = list(dict.fromkeys(
        category for decision in component_decisions for category in decision["categories"]
    ))
    provider_records = []
    seen_records = set()
    for decision in component_decisions:
        for record in decision["provider_records"]:
            key = (record.get("provider"), record.get("record_id"), record.get("url"))
            if key not in seen_records:
                seen_records.add(key)
                provider_records.append(record)
    component_status = [
        {"story_id": component.id, "title": component.title,
         "status": decision["pre_bundle_status"], "continuity": decision["continuity"],
         "continuity_reason": decision["continuity_reason"],
         "profile_fit_score": decision["profile_fit_score"]}
        for component, decision in zip(components, component_decisions, strict=True)
    ]
    fit = strongest["profile_fit_score"]
    return {
        **strongest,
        "story_id": bundle_id,
        "title": story.title,
        "rank": min(decision["rank"] for _, decision in active),
        "provider": "kagi-news" if "kagi-news" in providers else strongest["provider"],
        "providers": providers,
        "provider_rank": min((decision["provider_rank"] for _, decision in active
                               if decision["provider_rank"] is not None), default=None),
        "provider_url": None,
        "record_type": "editorial_bundle",
        "provider_metadata": {},
        "provider_records": provider_records,
        "original_kagi_rank": min((decision["original_kagi_rank"] for _, decision in active
                                    if decision["original_kagi_rank"] is not None), default=None),
        "personalized_rank": None,
        "categories": categories,
        "continuity": "new" if any(decision["continuity"] == "new"
                                    for _, decision in active) else "updated",
        "continuity_reason": "Component continuity is retained and evaluated independently.",
        "selected": False,
        "reading_seconds": cost,
        "profile_fit_score": fit,
        "specific_interest_score": strongest["specific_interest_score"],
        "broad_interest_score": strongest["broad_interest_score"],
        "local_fit_score": strongest["local_fit_score"],
        "kagi_rank_prior": strongest["kagi_rank_prior"],
        "personalized_order_score": strongest["personalized_order_score"],
        "matched_profile_interests": list(dict.fromkeys(
            interest for decision in component_decisions
            for interest in decision["matched_profile_interests"]
        )),
        "matched_specific_interests": list(dict.fromkeys(
            interest for decision in component_decisions
            for interest in decision["matched_specific_interests"]
        )),
        "matched_broad_interests": list(dict.fromkeys(
            interest for decision in component_decisions
            for interest in decision["matched_broad_interests"]
        )),
        "relevant_evidence_terms": list(dict.fromkeys(
            term for decision in component_decisions
            for term in decision["relevant_evidence_terms"]
        )),
        "profile_gate_passed": all(decision["profile_gate_passed"]
                                   for decision in component_decisions),
        "final_order_reason": (
            f"inherits strongest component profile fit {fit:.3f} plus its Kagi prior; "
            "bundle evidence does not sum component scores"
        ),
        "status": "eligible",
        "selection_reason": "two independently profile-qualified related incidents presented together",
        "editorial_bundle_id": bundle_id,
        "is_editorial_bundle": True,
        "component_story_ids": list(story.constituent_story_ids),
        "component_story_titles": [component.title for component in components],
        "component_status": component_status,
        "bundle_evidence": evidence,
    }


def _assessment_diagnostics(value: object, key: str = "") -> object:
    """Keep decisions inspectable without exporting assessment-only source wording."""
    if isinstance(value, dict):
        return {name: _assessment_diagnostics(item, name) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_assessment_diagnostics(item, key) for item in value]
    if isinstance(value, str) and key not in {
        "interest", "level", "kind", "scope", "event_type", "specificity",
        "evidence_strength", "fit_contribution_reason", "visible_content_identity",
    }:
        return {"sha256": hashlib.sha256(value.encode()).hexdigest(), "characters": len(value)}
    return value


def _soft_extension_allowed(used: int, cost: int, target: int, value: dict) -> bool:
    return used + cost <= target or value["level"] == "substantial"


def compose_corpus(
    corpus: StoryCorpus,
    profile: ReaderProfile,
    profile_name: str,
    history: dict | None = None,
    *,
    now: datetime | None = None,
    publication_date: date | None = None,
) -> CompositionResult:
    """Compose normalized stories directly; no native discovery snapshot is used."""
    history = history or {"schema": 1, "stories": {}}
    prior = history.get("stories", {})
    stories = _continuity_ids(corpus.stories, history)
    target_seconds, maximum_seconds = _profile_seconds(profile)
    category_order = {category_id: i for i, (category_id, _) in enumerate(corpus.categories)}
    source_evidence = {story.id: story for story in getattr(corpus, "assessment_stories", ())}
    assessment_stories = {
        story.id: replace(source_evidence.get(original.id, story), id=story.id)
        for original, story in zip(corpus.stories, stories, strict=True)
    }
    assessments = {story.id: profile_relevance(assessment_stories[story.id], profile) for story in stories}
    indexed = list(enumerate(stories))
    indexed.sort(key=lambda pair: (
        min((category_order.get(p.group_id or "", len(category_order))
             for p in pair[1].provenance), default=len(category_order)),
        pair[0], pair[1].id,
    ))

    candidates = []
    decisions: list[dict[str, object]] = []
    update_claims_by_id = {}
    for rank, (_, story) in enumerate(indexed, start=1):
        providers = list(dict.fromkeys(p.source_system for p in story.provenance if p.source_system))
        has_kagi = "kagi-news" in providers
        provider = "kagi-news" if has_kagi else (providers[0] if providers else "unknown")
        source_provenance = next((p for p in story.provenance if p.source_system == provider), None)
        provider_rank = rank if has_kagi else (source_provenance.provider_rank if source_provenance else None)
        original_kagi_rank = rank if has_kagi else None
        previous = prior.get(story.id)
        continuity, reason, new_claims = _continuity(story, previous)
        assessment = assessments[story.id]
        assessment_story = assessment_stories[story.id]
        assessment_only = assessment_story.content_blocks != story.content_blocks
        exclusion = _excluded(assessment_story, profile, assessment["local_relevance"])
        source_value = editorial_information_value(assessment_story, assessment["local_relevance"])
        renderable_value = (editorial_information_value(story, _local_relevance(story, profile))
                            if assessment_only else source_value)
        public_assessment = _assessment_diagnostics(assessment) if assessment_only else assessment
        public_value = _assessment_diagnostics(source_value) if assessment_only else source_value
        cost, _ = rendered_story_cost(story)
        kagi_prior = round(1.5 / math.sqrt(rank), 3) if has_kagi else 0.0
        fit_score = assessment["profile_fit_score"]
        decision = {
            "story_id": story.id, "title": story.title,
            "rank": rank,
            "provider": provider,
            "providers": providers,
            "provider_rank": provider_rank,
            "provider_url": source_provenance.provider_url if source_provenance else None,
            "record_type": (
                source_provenance.record_type if source_provenance and source_provenance.record_type
                else "kagi_news_story" if has_kagi else None
            ),
            "provider_metadata": dict(source_provenance.record_metadata) if source_provenance else {},
            "provider_records": [
                {"provider": p.source_system, "record_id": p.record_id,
                 "url": p.provider_url, "rank": rank if p.source_system == "kagi-news" else p.provider_rank,
                 "captured_at": (p.captured_at or corpus.created_at).isoformat(),
                 "record_type": p.record_type or ("kagi_news_story" if p.source_system == "kagi-news" else None),
                 "metadata": dict(p.record_metadata)}
                for p in story.provenance
            ],
            "original_kagi_rank": original_kagi_rank,
            "personalized_rank": None,
            "categories": list(dict.fromkeys(p.group_label for p in story.provenance if p.group_label)),
            "continuity": continuity, "continuity_reason": reason,
            "selected": False, "reading_seconds": cost,
            "profile_relevance": public_assessment,
            "editorial_information_value": public_value,
            "renderable_information_value": renderable_value,
            "assessment_only_evidence": assessment_only,
            "source_permissions": {
                "assessment_only_evidence_available": assessment_only,
                "permitted_content_block_count": len(story.content_blocks),
                "records": [{"provider": p.source_system, **{
                    key: value for key, value in p.record_metadata
                    if key in {"assessment_permission", "assessment_basis", "license_identity",
                               "license_url", "license_status", "reuse_allowed"}
                }} for p in story.provenance],
            },
            "publication_eligible": renderable_value["level"] != "limited",
            "publication_eligibility_reason": (
                "permitted visible content passes the existing information floor"
                if renderable_value["level"] != "limited" else
                "permitted visible content fails the existing information floor"
            ),
            "profile_fit_score": fit_score,
            "specific_interest_score": assessment["specific_interest_score"],
            "broad_interest_score": assessment["broad_interest_score"],
            "local_fit_score": assessment["local_fit_score"],
            "local_relevance": public_assessment["local_relevance"],
            "topical_gate_passed": assessment["topical_passed"],
            "kagi_rank_prior": kagi_prior,
            "personalized_order_score": round(fit_score + kagi_prior, 3),
            "matched_profile_interests": [match["interest"]
                                           for match in assessment["matched_interests"]],
            "matched_specific_interests": [match["interest"] for match in assessment["matched_interests"]
                                           if match["level"] == "specific"],
            "matched_broad_interests": [match["interest"] for match in assessment["matched_interests"]
                                        if match["level"] == "broad"],
            "relevant_evidence_terms": public_assessment["evidence_terms"],
            "specificity": assessment["specificity"],
            "profile_gate_passed": assessment["passed"],
            "final_order_reason": (
                f"profile fit {fit_score:.3f} (specific {assessment['specific_interest_score']:.3f} + "
                f"broad {assessment['broad_interest_score']:.3f} + "
                f"local {assessment['local_fit_score']:.3f}) plus "
                + (f"Kagi-rank prior {kagi_prior:.3f}" if has_kagi else "no provider-rank prior")
                + f" = {fit_score + kagi_prior:.3f}"
            ),
        }
        if exclusion:
            decision.update({"status": "filtered", "filter": exclusion,
                             "selection_reason": f"profile exclusion: {exclusion}"})
        elif not assessment["passed"]:
            decision.update({"status": "filtered", "filter": assessment["reason"],
                             "selection_reason": "reader profile relevance gate failed"})
        elif continuity == "unchanged":
            decision.update({"status": "suppressed", "selection_reason": "unchanged previously-read story"})
        else:
            decision["status"] = "eligible"
            candidates.append((story, cost, decision))
            update_claims_by_id[story.id] = new_claims
            crime_override = any(
                term.casefold() == "crime"
                and _matches_exclusion_term(term, (story.title + " " + _story_text(story)).casefold())
                for term in profile.exclusions
            ) and assessment["local_relevance"]["civic_significance"]["qualifies"]
            if crime_override:
                decision["exclusion_override"] = "crime"
        decisions.append(decision)

    story_decisions = {decision["story_id"]: decision for decision in decisions}
    stories_by_id = {story.id: story for story in stories}
    available_ids = {
        story_id for story_id, decision in story_decisions.items()
        if decision["profile_gate_passed"] and decision["status"] in {"eligible", "suppressed"}
    }
    candidate_units: list[_EditionCandidate] = []
    bundled_ids: set[str] = set()
    ordered_candidates = sorted(candidates, key=lambda candidate: _editorial_order(candidate[2], candidate[0]))
    for story, cost, decision in ordered_candidates:
        if story.id in bundled_ids:
            continue
        related = None
        evidence = None
        possible = sorted(
            (stories_by_id[story_id] for story_id in available_ids
             if story_id != story.id and story_id not in bundled_ids),
            key=lambda value: _editorial_order(story_decisions[value.id], value),
        )
        for other in possible:
            candidate_evidence = _agent_incident_relationship(story, other)
            if candidate_evidence:
                related, evidence = other, candidate_evidence
                break
        if related is None:
            candidate_units.append(_EditionCandidate(story, (story,), cost, decision))
            continue

        components = tuple(sorted(
            (story, related),
            key=lambda value: _editorial_order(story_decisions[value.id], value),
        ))
        component_decisions = tuple(story_decisions[value.id] for value in components)
        for member_decision in component_decisions:
            member_decision["pre_bundle_status"] = member_decision["status"]
        display_story, bundle_id = _editorial_bundle(components)
        bundle_cost, _ = rendered_story_cost(display_story)
        bundle_decision = _bundle_decision(
            bundle_id, display_story, components, component_decisions, bundle_cost, evidence,
        )
        bundle_decision["editorial_information_value"] = editorial_information_value(
            display_story,
            {"civic_significance": {
                "qualifies": any(
                    decision["local_relevance"]["civic_significance"]["qualifies"]
                    for decision in component_decisions
                ),
                "consequence_evidence": next((
                    decision["local_relevance"]["civic_significance"]["consequence_evidence"]
                    for decision in component_decisions
                    if decision["local_relevance"]["civic_significance"]["qualifies"]
                ), None),
            }},
        )
        bundle_decision["renderable_information_value"] = bundle_decision["editorial_information_value"]
        bundle_decision["publication_eligible"] = bundle_decision["editorial_information_value"]["level"] != "limited"
        decisions.append(bundle_decision)
        for component, member_decision in zip(components, component_decisions, strict=True):
            bundled_ids.add(component.id)
            member_decision.update({
                "status": "bundled_component",
                "editorial_bundle_id": bundle_id,
                "editorial_bundle_component": True,
                "selected": False,
                "selection_reason": "represented by the combined editorial story",
            })
        candidate_units.append(_EditionCandidate(
            display_story, components, bundle_cost, bundle_decision, bundle_id,
            component_decisions,
        ))

    candidate_units.sort(key=lambda candidate: _editorial_order(candidate.decision, candidate.story))
    for personalized_rank, candidate in enumerate(candidate_units, start=1):
        candidate.decision["personalized_rank"] = personalized_rank
        for member_decision in candidate.component_decisions:
            member_decision["personalized_rank"] = personalized_rank
            member_decision["bundle_personalized_rank"] = personalized_rank
    ranked_remaining = sorted(
        (decision for decision in decisions if decision["personalized_rank"] is None),
        key=lambda decision: (
            not decision["profile_gate_passed"],
            -decision["personalized_order_score"],
            decision["rank"],
            decision["story_id"],
        ),
    )
    for personalized_rank, decision in enumerate(ranked_remaining, start=len(candidate_units) + 1):
        decision["personalized_rank"] = personalized_rank

    chosen: list[_EditionCandidate] = []
    used = 0
    for candidate in candidate_units:
        story, cost, decision = candidate.story, candidate.cost, candidate.decision
        if (decision["editorial_information_value"]["level"] == "limited"
                or not decision["publication_eligible"]):
            decision.update({
                "status": "below_information_value_floor",
                "selection_reason": (
                    "permitted visible content has limited retained evidence; "
                    "assessment value does not grant publication rights; underfill is preferred to filler"
                ),
            })
            continue
        if used + cost > maximum_seconds:
            decision.update({"status": "over_maximum", "selection_reason":
                             f"{used}s used + {cost}s story exceeds {maximum_seconds}s hard maximum"})
            continue
        if not _soft_extension_allowed(used, cost, target_seconds, decision["renderable_information_value"]):
            decision.update({"status": "after_target", "selection_reason":
                             "crossing the soft target requires substantial permitted visible evidence"})
            continue
        if used >= target_seconds:
            decision.update({"status": "after_target", "selection_reason":
                             f"soft target already met at {used}s; ranked later"})
            continue
        chosen.append(candidate)
        used += cost
        decision.update({"selected": True, "status": "selected",
                         "selection_reason": "fits hard maximum before ranked soft-target cutoff"})
        for member_decision in candidate.component_decisions:
            member_decision["bundle_selected"] = True
            member_decision["selection_reason"] = "selected within its editorial bundle"
    for candidate in candidate_units:
        if not candidate.decision["selected"]:
            for member_decision in candidate.component_decisions:
                member_decision["bundle_selected"] = False

    # Preserve personalized ordering except when a better-evidenced item can replace a weaker one.
    selected_ids = {candidate.bundle_id or candidate.story.id for candidate in chosen}
    replaced_any = False
    for candidate in candidate_units:
        key = candidate.bundle_id or candidate.story.id
        if key in selected_ids:
            continue
        if not candidate.decision["publication_eligible"]:
            continue
        candidate_value = candidate.decision["renderable_information_value"]
        candidate_tier = _INFORMATION_LEVEL_ORDER[candidate_value["level"]]
        possible_replacements = [
            existing for existing in chosen
            if candidate_tier > _INFORMATION_LEVEL_ORDER[
                existing.decision["renderable_information_value"]["level"]
            ]
            and _substitution_evidence(candidate_value, existing.decision["renderable_information_value"])["justified"]
            and used - existing.cost + candidate.cost <= maximum_seconds
            and _soft_extension_allowed(used - existing.cost, candidate.cost, target_seconds, candidate_value)
        ]
        if not possible_replacements:
            continue
        replaced = min(possible_replacements, key=lambda existing: (
            _INFORMATION_LEVEL_ORDER[existing.decision["renderable_information_value"]["level"]],
            existing.decision["personalized_order_score"],
            -existing.decision["reading_seconds"],
            existing.decision["personalized_rank"],
        ))
        benefit = _substitution_evidence(candidate_value, replaced.decision["renderable_information_value"])
        candidate.decision["substitution_evidence"] = benefit
        replaced.decision["substitution_evidence"] = benefit
        replaced.decision.update({
            "selected": False,
            "status": "replaced",
            "replaced_by_title": candidate.story.title,
            "selection_reason": (
                f"replaced by {candidate.story.title}: stronger supplied information evidence "
                f"({candidate_value['level']} vs "
                f"{replaced.decision['editorial_information_value']['level']})"
            ),
        })
        for member_decision in replaced.component_decisions:
            member_decision["bundle_selected"] = False
            member_decision["selection_reason"] = "editorial bundle replaced by a stronger-evidence candidate"
        candidate.decision.update({
            "selected": True,
            "status": "selected",
            "replaced_title": replaced.story.title,
            "selection_reason": (
                f"replaced a weaker selected item on supplied information evidence; "
                f"{candidate_value['level']}: " + "; ".join(candidate_value["evidence"])
            ),
        })
        for member_decision in candidate.component_decisions:
            member_decision["bundle_selected"] = True
            member_decision["selection_reason"] = "selected within its editorial bundle after evidence-based substitution"
        chosen.remove(replaced)
        chosen.append(candidate)
        used = used - replaced.cost + candidate.cost
        replaced_any = True
        selected_ids.remove(replaced.bundle_id or replaced.story.id)
        selected_ids.add(key)
        chosen.sort(key=lambda item: item.decision["personalized_rank"])

    if replaced_any:
        selected_tier = min(
            _INFORMATION_LEVEL_ORDER[candidate.decision["renderable_information_value"]["level"]]
            for candidate in chosen
        )
        for candidate in candidate_units:
            key = candidate.bundle_id or candidate.story.id
            if key in selected_ids or candidate.decision["status"] not in {
                "after_target", "over_maximum",
            }:
                continue
            decision = candidate.decision
            tier = _INFORMATION_LEVEL_ORDER[decision["renderable_information_value"]["level"]]
            if used + candidate.cost > maximum_seconds:
                decision.update({
                    "status": "over_maximum",
                    "selection_reason": (
                        f"{used}s used + {candidate.cost}s story exceeds "
                        f"{maximum_seconds}s hard maximum"
                    ),
                })
            elif not _soft_extension_allowed(used, candidate.cost, target_seconds, decision["renderable_information_value"]):
                decision.update({
                    "status": "after_target",
                    "selection_reason": "crossing the soft target requires substantial permitted visible evidence",
                })
            elif used >= target_seconds:
                decision.update({
                    "status": "after_target",
                    "selection_reason": (
                        f"soft target already met at {used}s; ranked later"
                    ),
                })
            elif tier < selected_tier:
                decision.update({
                    "status": "not_refilled_after_substitution",
                    "selection_reason": (
                        "not added after substitution because its captured information evidence "
                        "is weaker than the selected stories"
                    ),
                })
            else:
                chosen.append(candidate)
                selected_ids.add(key)
                used += candidate.cost
                decision.update({
                    "selected": True,
                    "status": "selected",
                    "selection_reason": (
                        "selected after substitution on comparable or stronger information evidence; "
                        f"total {used}s stays within the {maximum_seconds}s hard maximum"
                    ),
                })
                for member_decision in candidate.component_decisions:
                    member_decision["bundle_selected"] = True
                    member_decision["selection_reason"] = (
                        "selected within its editorial bundle after substitution"
                    )
        chosen.sort(key=lambda item: item.decision["personalized_rank"])

    earlier: list[_EditionCandidate] = []
    for candidate in chosen:
        current_interests = set(candidate.decision["matched_specific_interests"])
        related = []
        for previous in earlier:
            shared = sorted(current_interests & set(previous.decision["matched_specific_interests"]))
            if shared:
                related.append({"story_id": previous.story.id, "shared_interests": shared})
        candidate.decision["marginal_contribution"] = {
            "binding": False, "earlier_shared_subjects": related,
            "question_evidence": candidate.story.title,
            "shared_evidence_sentences": sorted(set(
                sentence for examples in candidate.decision["renderable_information_value"]["evidence_examples"].values()
                for sentence in examples
            ) & set(
                sentence for previous in earlier
                for examples in previous.decision["renderable_information_value"]["evidence_examples"].values()
                for sentence in examples
            )),
            "supplied_evidence": candidate.decision["renderable_information_value"]["evidence_examples"],
            "interpretation": "Shared interests are an audit prompt, not proof of repeated mechanisms or findings.",
        }
        earlier.append(candidate)
    for decision in decisions:
        decision.setdefault("marginal_contribution", {"binding": False, "evaluated": False})

    generated_at = (now or datetime.now(UTC)).astimezone(UTC)
    plan: list[EditionItem] = []
    items: list[Item] = []
    for candidate in chosen:
        story, cost = candidate.story, candidate.cost
        section = next((p.group_label for p in story.provenance if p.group_label), "Kagi News")
        plan.append(EditionItem(story, section, "standard", cost))
        _, body = rendered_story_cost(story)
        image = next((value for value in story.image_candidates if value.data), None)
        representatives = representative_sources(story)
        representative = representatives[0][0] if representatives else story.source_items[0]
        item_key = (
            "kaagu-bundle-" + candidate.bundle_id.removeprefix("kaagu:bundle:")
            if candidate.bundle_id else "kaagu-" + story.id.removeprefix("kaagu:")
        )
        items.append(replace(
            representative,
            key=item_key,
            source_id=representative.source_id, source_name=representative.source_name,
            source_priority=representative.source_priority,
            source_item_id=story.id, canonical_url=representative.canonical_url,
            title=story.title, author=None, published_at=story.published_at,
            first_seen_at=corpus.created_at, body_xhtml=body,
            has_full_feed_content=False, estimated_reading_minutes=max(1, (cost + 30) // 60),
            image=image, section=section, navigation_title=navigation_title(story.title),
            publication_date_display=_explicit_story_publication_date_label(story),
            language=story.language or representative.language,
        ))

    next_history = {"schema": 1, "stories": dict(prior)}
    for candidate in chosen:
        for story in candidate.components:
            previous = prior.get(story.id)
            next_history["stories"][story.id] = _make_history_entry(
                story, previous, update_claims_by_id.get(story.id, []), generated_at,
            )
    identity_data = {
        "batch_id": corpus.batch_id, "profile": profile_name,
        "items": [(item.key, item.body_xhtml,
                   item.image.href if item.image and item.image.data else None,
                   item.image.caption if item.image else "",
                   item.image.credit if item.image else "") for item in items],
    }
    edition_id = "urn:sha256:" + hashlib.sha256(
        json.dumps(identity_data, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    edition = Edition(
        edition_id, profile_name, generated_at, publication_date or generated_at.date(),
        profile.target_reading_minutes, tuple(items), reading_time_seconds=used,
    )
    return CompositionResult(
        edition, tuple(plan), next_history,
        tuple(sorted(decisions, key=lambda decision: decision["personalized_rank"])),
        used, maximum_seconds,
    )
