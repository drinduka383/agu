"""Private-alpha discovery → replayable editorial decisions → canonical EPUB.

No model-written prose: source abstracts, release notes and feed texts retain their
original epistemic status. Sparse input yields a sparse edition, not invented depth.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, replace
from datetime import UTC, datetime
import hashlib
import json
import math
from pathlib import Path
import re
import unicodedata
import subprocess
from urllib.parse import urlsplit

from .config import load_reader_profile
from .discovery import (GENERIC_TOPICS, Signal, academic_quality, capture, compile_plan, fingerprint,
                         has_term, normalize_snapshot, profile_topic_matches, release_has_substance, terms, topic_matches, write_json)
from .epub import build_epub
from .models import ArticleImage, Edition, FeedConfig, Item, PublicationConfig, ReaderProfile
from .treatment import TreatmentResult, treat_signal


UTILITY = ("exhibition", "festival", "concert", "workshop", "application", "deadline",
           "outage", "closure", "warning", "izložb", "koncert", "radionic", "obustav",
           "isključen", "vode", "struje", "promet", "poez", "knjig", "teatr")
EXCEPTION = ("evacuation", "emergency", "earthquake", "flood warning", "scholarship",
             "application deadline", "evaku", "poplav")


# Ranking uses title anchors and bounded body evidence. Admission remains unchanged.
RANK_ANCHORS = {
    "biorobotics": ("biorobotics", "biorobotic", "bio-inspired robot", "soft robotics", "robot-assisted rehabilitation", "robotics", "actuator"),
    "prosthetics": ("prosthetic", "neuroprosthetic", "bionic", "myoelectric", "amputee", "assistive device"),
    "biomechanics": ("biomechanics", "gait", "locomotion", "kinematic", "kinetic", "joint", "motion capture"),
    "engineering": ("mechanical engineering", "engineering design", "mechanism", "robotics", "actuator", "fabrication", "prototype", "computer memory", "memory hierarchy", "processor", "chip"),
    "design": ("design", "fabrication", "prototype", "additive manufacturing", "material", "structural"),
    "philosophy": ("philosophy", "philosopher", "philosophers", "philosophical", "metaphysics", "epistemology", "ethics", "argument", "meaning", "existence"),
    "psychology": ("psychology", "psychological", "cognitive", "perception", "behavior", "emotion", "identity"),
    "mysticism": ("mysticism", "mystical", "spirituality", "spiritual", "contemplative", "esoteric", "gnostic", "transcendence"),
    "mindfulness": ("mindfulness", "meditation", "meditative", "contemplative", "present-moment"),
    "culture_arts": ("culture", "cultural", "arts", "visual art", "literature", "book", "books", "poetry", "music", "film", "theater", "exhibition", "museum"),
    "education": ("education", "educational", "teaching", "learning", "school", "university", "curriculum", "pedagogy"),
    "biomedical": ("biomedical", "medical device", "biomedical engineering", "clinical research"),
    "bioinformatics": ("bioinformatics", "computational biology", "genomics", "genome", "proteomics"),
    "open_source": ("open source", "linux", "repository", "github", "release"),
    "artificial_intelligence": ("artificial intelligence", "machine learning", "neural network", "deep learning", "inference", "model"),
    "computer_architecture": ("computer architecture", "microarchitecture", "instruction set", "cache", "memory hierarchy"),
    "risc_v": ("risc-v", "instruction set", "isa"),
    "fpga": ("fpga", "synthesis", "verilog", "vhdl", "place and route"),
    "memory_systems": ("memory system", "dram", "hbm", "cache", "memory hierarchy"),
    "semiconductors": ("semiconductor", "chip", "transistor", "silicon", "foundry", "process node", "lithography", "wafer", "packaging"),
    "computer_engineering": ("computer architecture", "processor", "cpu", "gpu", "accelerator", "embedded", "system-on-chip", "microarchitecture", "instruction set"),
    "nvidia": ("nvidia", "nvlink", "cuda", "data center", "inference", "accelerator"),
    "arm": ("arm architecture", "cortex", "neoverse", "instruction set", "processor", "cpu"),
    "intel": ("intel", "x86", "foundry", "processor", "process node"),
    "apple_silicon": ("apple silicon", "m-series", "neural engine", "unified memory", "processor"),
    "3d_technology": ("3d", "3d printing", "additive manufacturing", "fabrication", "manufacturing", "prototype"),
}
RANK_LURES = {
    "psychology": ("mental health", "therapy", "hospital", "patient", "disease", "drug", "ozempic", "lawyer", "teens"),
    "philosophy": ("ethics board", "ethics investigation", "compliance", "lobbying", "city attorney", "disclosure", "complaints"),
    "3d_technology": ("raises", "million", "funding", "network", "ghana", "market", "business", "expands"),
    "computer_engineering": ("gains", "shares", "stock", "investor", "investment", "market", "demand", "should it be", "gaming", "games"),
    "arm": ("gains", "shares", "stock", "investor", "investment", "market", "demand", "gaming", "games"),
    "apple_silicon": ("gaming", "games", "consumer", "phone", "laptop", "review"),
    "nvidia": ("gaming", "games", "geforce now", "stock", "shares", "investor"),
    "semiconductors": ("supply chain", "market", "investor", "stock"),
}


def _term_count(text: str, vocabulary: tuple[str, ...]) -> int:
    return sum(has_term(text, (term,)) for term in vocabulary)


def story_topic_score(signal: Signal, topic: str, weight: int) -> tuple[int, dict]:
    """Score concrete story-topic evidence for ranking without changing admission."""
    title = signal.title
    body = signal.text
    vocabulary = terms(topic)
    anchors = RANK_ANCHORS.get(topic, vocabulary)
    lures = RANK_LURES.get(topic, ())
    title_anchor_hits = _term_count(title, anchors)
    title_term_hits = _term_count(title, vocabulary)
    body_anchor_hits = _term_count(body, anchors)
    body_term_hits = _term_count(body, vocabulary)
    lure_hits = _term_count(title, lures)
    raw = (30 * min(title_anchor_hits, 2) + 5 * min(title_term_hits, 4)
           + 3 * min(body_anchor_hits, 4) + min(body_term_hits, 6))
    lure_penalty = 5 * min(lure_hits, 3)
    if not title_anchor_hits:
        lure_penalty += 3 * min(lure_hits, 2)
    score = weight * max(0, raw - lure_penalty)
    return score, {"weight": weight, "title_anchor_hits": title_anchor_hits,
                   "title_term_hits": title_term_hits, "body_anchor_hits": body_anchor_hits,
                   "body_term_hits": body_term_hits, "lure_hits": lure_hits,
                   "lure_penalty": weight * lure_penalty, "score": score}


def lexical(text: str, topic: str, title: str | None = None) -> bool:
    return profile_topic_matches(text, topic, title)


TITLE_STOPWORDS = frozenset({"a", "an", "and", "for", "from", "in", "of", "on", "the", "to", "with"})
EVENT_STOPWORDS = TITLE_STOPWORDS | frozenset({"new", "officially", "brings", "open", "hardware", "board", "system", "report", "study"})


def title_tokens(title: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+", title.casefold())
            if len(token) > 2 and token not in TITLE_STOPWORDS}


def event_tokens(title: str) -> set[str]:
    main = title.casefold().split(" - ", 1)[0]
    return {token for token in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", main)
            if len(token) > 2 and token not in EVENT_STOPWORDS}


def obvious_duplicate(left: Signal, right: Signal) -> bool:
    if left.topic != right.topic:
        return False
    left_tokens = title_tokens(left.title)
    right_tokens = title_tokens(right.title)
    overlap = left_tokens & right_tokens
    if len(overlap) >= 5 and len(overlap) / min(len(left_tokens), len(right_tokens)) >= 0.55:
        return True
    anchors = event_tokens(left.title) & event_tokens(right.title)
    return len(anchors) >= 2 and any(any(character.isdigit() for character in token) or "-" in token
                                     for token in anchors)


COMPOSITION_MINIMUM_SCORE = 30
COMPOSITION_TOPIC_PENALTY = 65
COMPOSITION_PUBLISHER_PENALTY = 30
COMPOSITION_COMPANY_PENALTY = 45
COMPOSITION_KIND_PENALTY = 8
COMPOSITION_NOVELTY_BONUS = 20
COMPOSITION_BRANDS = ("nvidia", "arm", "intel", "apple_silicon")


def _publisher(signal: Signal) -> str | None:
    """Return the actual publisher, not a discovery backend label."""
    source = signal.source.strip()
    if source.startswith("Google News"):
        if " - " in signal.title:
            publisher = signal.title.rsplit(" - ", 1)[1].strip()
            if publisher:
                return publisher
        return None
    if source.startswith("ScienceDaily "):
        return "ScienceDaily"
    return source or None


def _composition_topic(row: dict, signal: Signal) -> str:
    scores = row["specific_match_scores"]
    return min(scores, key=lambda topic: (-scores[topic], topic)) if scores else signal.topic


def _composition_company(row: dict, signal: Signal) -> str | None:
    scores = row["specific_match_scores"]
    branded = [topic for topic in COMPOSITION_BRANDS if topic in scores]
    if branded:
        return min(branded, key=lambda topic: (-scores[topic], topic))
    title = signal.title.casefold()
    for company, vocabulary in (("nvidia", ("nvidia",)), ("arm", ("arm",)),
                                ("intel", ("intel",)), ("apple_silicon", ("apple", "iphone"))):
        if has_term(title, vocabulary):
            return company
    return None


def _composition_dimensions(row: dict, signal: Signal) -> dict[str, str | None]:
    return {"topic": _composition_topic(row, signal), "publisher": _publisher(signal),
            "company": _composition_company(row, signal), "kind": signal.kind}


def _composition_penalty(dimensions: dict[str, str | None], exposure: dict[str, dict[str, int]]) -> int:
    penalty = sum((COMPOSITION_TOPIC_PENALTY, COMPOSITION_PUBLISHER_PENALTY,
                   COMPOSITION_COMPANY_PENALTY, COMPOSITION_KIND_PENALTY)[index]
                  * exposure[key].get(value, 0)
                  for index, key in enumerate(("topic", "publisher", "company", "kind"))
                  if (value := dimensions[key]) is not None)
    return penalty


def _estimated_cost_seconds(signal: Signal) -> int:
    words = len((signal.title + " " + signal.text + " " + signal.source + " "
                 + (signal.published or "")).split())
    return max(1, math.ceil(words / 200)) * 60


def facts(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]


_UPDATE_FINGERPRINT_VERSION = 1
_UPDATE_STOPWORDS = frozenset(
    "a an and are as at be been being by can could did do does for from had has have he her his "
    "how in into is it its may more most of on or our said she that the their them then there "
    "these they this to was we were what when where which who will with would you according "
    "also today currently"
    .split()
)
_UPDATE_ALIASES = {
    "announced": "announce", "announces": "announce", "announcing": "announce",
    "adopted": "adopt", "adopts": "adopt", "adopting": "adopt",
    "approved": "approve", "approves": "approve", "approving": "approve",
    "rejected": "reject", "rejects": "reject", "rejecting": "reject",
    "released": "release", "releases": "release", "releasing": "release",
    "deployed": "deploy", "deploys": "deploy", "deploying": "deploy",
    "integrated": "integrate", "integrates": "integrate", "integrating": "integrate",
    "connected": "connect", "connects": "connect", "connecting": "connect",
    "planned": "plan", "plans": "plan", "planning": "plan",
    "delayed": "delay", "delays": "delay", "cancelled": "cancel", "canceled": "cancel",
    "completed": "complete", "completes": "complete", "ongoing": "ongo",
}
_UPDATE_NOISE = frozenset({
    "advertisement", "skip to main content", "news & analysis", "products", "design", "tools",
    "about us", "aspencore network", "contact us", "subscribe", "sign in", "menu",
})
_UPDATE_FAQ = re.compile(r"\b(?:quick answers|frequently asked questions|faq|q\s*&\s*a)\b", re.I)
_UPDATE_QUESTION = re.compile(r"^(?:what|who|how|why|when|where|which)\b", re.I)
_UPDATE_BACKGROUND = re.compile(
    r"^(?:about(?: the company)?|background|overview|history|company profile|the company was founded|"
    r"founded in|the company is based|the team consists|according to its website|this article)\b",
    re.I,
)
_UPDATE_CAPTION = re.compile(
    r"(?:^(?:photo|image|caption|credit|courtesy|figure)\b|\((?:left|right|center|middle|from left|from right)\))",
    re.I,
)
_UPDATE_TERMINAL = re.compile(r"[.!?][\"'»”’\)\]]*$")
_UPDATE_PATTERNS = (
    ("release", re.compile(r"\b(?:announc\w*|adopt\w*|launch\w*|releas\w*|introduc\w*|unveil\w*|deploy\w*|integrat\w*|connect\w*|partner\w*|acquir\w*|ship\w*)\b", re.I)),
    ("result", re.compile(r"\b(?:find\w*|show\w*|demonstrat\w*|achiev\w*|result\w*|perform\w*|outperform\w*|measur\w*|benchmark\w*|improv\w*|reduc\w*|increas\w*|decreas\w*|accelerat\w*)\b", re.I)),
    ("decision", re.compile(r"\b(?:decid\w*|approv\w*|reject\w*|vot\w*|elect\w*|select\w*|sett\w*|sign\w*|agre\w*)\b", re.I)),
    ("status", re.compile(r"\b(?:availab\w*|delay\w*|cancel\w*|complet\w*|ongo\w*|pending|approv\w*|reject\w*|deplo\w*|releas\w*|open|clos\w*|underway|planned)\b", re.I)),
    ("consequence", re.compile(r"\b(?:enabl\w*|allow\w*|lead\w*|result\w*|caus\w*|impact\w*|consequence\w*|mean\w*|because|therefore|lower\w*|higher\w*|faster|slower|risk\w*|cost\w*|benefit\w*)\b", re.I)),
    ("specification", re.compile(r"\b(?:up to|at least|specification\w*|specs?\b|\d+(?:\.\d+)?\s*(?:x|%|percent|ghz|mhz|khz|gb|tb|mb|kb|nm|bit|bits|week\w*|month\w*|year\w*|million|billion))", re.I)),
    ("date", re.compile(r"\b(?:19|20)\d{2}\b|\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b", re.I)),
)
_UPDATE_ANCHORS = frozenset({
    "approve", "reject", "pending", "delay", "cancel", "complete", "ongo", "available", "deploy",
    "release", "adopt", "launch", "plan", "open", "close", "underway",
})


def _canonical_update_token(token: str) -> str:
    token = _UPDATE_ALIASES.get(token, token)
    if token.endswith("ies") and len(token) > 4:
        token = token[:-3] + "y"
    elif token.endswith("ing") and len(token) > 5:
        token = token[:-3]
    elif token.endswith("ed") and len(token) > 4:
        token = token[:-2]
    elif token.endswith("s") and not token.endswith("ss") and len(token) > 4:
        token = token[:-1]
    return _UPDATE_ALIASES.get(token, token)


def _update_tokens(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    raw = re.findall(r"[a-z0-9]+(?:[./-][a-z0-9]+)*", normalized)
    return sorted({
        token for token in (_canonical_update_token(value) for value in raw)
        if len(token) > 2 and token not in _UPDATE_STOPWORDS
    })


def _update_kinds(text: str) -> tuple[str, ...]:
    return tuple(kind for kind, pattern in _UPDATE_PATTERNS if pattern.search(text))


def _update_noise(text: str) -> bool:
    normalized = " ".join(text.split())
    lowered = normalized.casefold()
    return (lowered in _UPDATE_NOISE or bool(_UPDATE_BACKGROUND.match(normalized))
            or lowered.startswith(("skip to ", "news the ", "the trusted news "))
            or bool(_UPDATE_CAPTION.search(normalized)))


def material_update_claims(text: str) -> list[dict[str, object]]:
    """Extract order-independent, material event claims from source text.

    The extractor intentionally omits FAQ sections, page furniture, captions, headings,
    and an incomplete terminal fragment. It is conservative: continuity should not
    reopen a story merely because retrieval exposed more prose.
    """
    claims: dict[str, dict[str, object]] = {}
    parts = facts(text)
    for index, part in enumerate(parts):
        normalized = " ".join(unicodedata.normalize("NFKC", part).split())
        if _UPDATE_FAQ.search(normalized) or _UPDATE_QUESTION.match(normalized):
            break
        if not normalized or _update_noise(normalized):
            continue
        if not _UPDATE_TERMINAL.search(normalized):
            continue
        kinds = _update_kinds(normalized)
        tokens = _update_tokens(normalized)
        if not kinds or len(tokens) < 3:
            continue
        claim = {"kind": "+".join(kinds), "tokens": tokens, "text": normalized}
        key = claim["kind"] + "|" + " ".join(tokens)
        claims.setdefault(key, claim)
    return sorted(claims.values(), key=lambda claim: (str(claim["kind"]), tuple(claim["tokens"])))


def _stored_update_claims(previous: dict) -> list[dict[str, object]]:
    if "update_claims" in previous:
        return [
            {"kind": str(claim.get("kind", "claim")),
             "tokens": sorted({str(token) for token in claim.get("tokens", [])}),
             "text": str(claim.get("text", ""))}
            for claim in previous.get("update_claims", [])
            if isinstance(claim, dict) and claim.get("tokens")
        ]
    return material_update_claims("\n".join(str(fact) for fact in previous.get("facts", [])))


def _update_fingerprint(claims: list[dict[str, object]]) -> str:
    return fingerprint({
        "version": _UPDATE_FINGERPRINT_VERSION,
        "claims": [{"kind": claim["kind"], "tokens": claim["tokens"]} for claim in claims],
    })


def _claim_anchors(claim: dict[str, object]) -> set[str]:
    return {
        token for token in claim["tokens"]
        if any(character.isdigit() for character in token) or token in _UPDATE_ANCHORS
    }


def _claims_match(current: dict[str, object], previous: dict[str, object]) -> bool:
    left, right = set(current["tokens"]), set(previous["tokens"])
    overlap = len(left & right)
    if overlap < 3:
        return False
    minimum = min(len(left), len(right))
    union = len(left | right)
    return overlap / minimum >= 0.7 and overlap / union >= 0.45


def _new_update_claims(current: list[dict[str, object]], previous: list[dict[str, object]]) -> list[dict[str, object]]:
    new_claims = []
    for claim in current:
        matches = [old for old in previous if _claims_match(claim, old)]
        if not matches:
            new_claims.append(claim)
            continue
        old = max(matches, key=lambda candidate: len(set(candidate["tokens"]) & set(claim["tokens"])))
        if _claim_anchors(claim) - _claim_anchors(old):
            new_claims.append(claim)
    return new_claims


def _merge_update_claims(previous: list[dict[str, object]], new: list[dict[str, object]]) -> list[dict[str, object]]:
    merged = {}
    for claim in previous + new:
        key = str(claim["kind"]) + "|" + " ".join(claim["tokens"])
        merged.setdefault(key, claim)
    return sorted(merged.values(), key=lambda claim: (str(claim["kind"]), tuple(claim["tokens"])))
def _code_revision() -> str | None:
    try:
        result = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def _code_state() -> dict[str, object]:
    root = Path(__file__).resolve().parents[2]
    try:
        status = subprocess.run(["git", "status", "--porcelain=v1", "--untracked-files=no"], cwd=root, capture_output=True, text=True, check=True, timeout=2).stdout
        diff = subprocess.run(["git", "diff", "HEAD", "--binary", "--no-ext-diff", "--", "src/"], cwd=root, capture_output=True, check=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return {"tracked_worktree_dirty": None, "source_state_fingerprint": None, "source_state_scope": "src/"}
    return {"tracked_worktree_dirty": bool(status), "source_state_fingerprint": hashlib.sha256(diff).hexdigest(), "source_state_scope": "src/"}


def clusters(signals: list[Signal]) -> list[list[Signal]]:
    """Conservative union on stable source identity or exact normalized title.

    Copies are familiarity evidence, never automatic independent corroboration.
    Semantic event merging is intentionally not guessed from shared keywords.
    """
    groups: list[list[Signal]] = []
    for signal in sorted(signals, key=lambda s: (s.identity, s.source, s.topic)):
        title = re.sub(r"\W+", " ", signal.title.casefold()).strip()
        matching = [g for g in groups if any(s.identity == signal.identity or
                    re.sub(r"\W+", " ", s.title.casefold()).strip() == title or
                    obvious_duplicate(signal, s) for s in g)]
        if matching:
            merged = [signal]
            for group in matching:
                merged.extend(group)
                groups.remove(group)
            groups.append(merged)
        else:
            groups.append([signal])
    return groups


def treatment(signal: Signal, new_facts: list[str] | None = None) -> tuple[str, int]:
    result = treat_signal(signal, new_facts)
    return result.body, result.minutes


def _apply_treatment(row: dict, result: TreatmentResult) -> None:
    row["treatment_cost_seconds"] = result.minutes * 60
    row["cost_seconds"] = result.minutes * 60
    row["treatment_type"] = result.treatment_type
    row["treatment"] = result.treatment_type
    row["treatment_source_words"] = result.source_words
    row["treatment_output_words"] = result.treated_words
    row["treatment_selected_sentences"] = result.selected_sentences
    row["treatment_evidence"] = list(result.selected_evidence)
    row["treatment_ready"] = result.publication_ready
    row["treatment_required"] = False
    row["treatment_status"] = ("withheld" if not result.publication_ready else
                                ("treated" if row.get("treatment_was_required")
                                 else "treatment-ready"))
    row["reasons"] = [reason for reason in row["reasons"]
                      if reason not in row["treatment_reasons"]]


def _withhold_treatment(row: dict, result: TreatmentResult) -> None:
    reason = result.publication_reason or "treatment did not produce publishable source material"
    row["publication_status"] = "withheld"
    for field in ("publication_reasons", "selection_reasons", "reasons"):
        if reason not in row[field]:
            row[field].append(reason)


def _edition_item(row: dict, signal: Signal, result: TreatmentResult, end: datetime) -> Item:
    section = ("Research" if signal.kind == "research preprint" else
               "Releases" if signal.kind == "release notes" else
               "Local" if signal.local else "Reading")
    published_value = signal.event_date + "T00:00:00+00:00" if signal.event_date else signal.published
    return Item(fingerprint(row["id"]), fingerprint(row["publisher"])[:12],
                row["publisher"], 0, signal.identity, signal.url, signal.title, None,
                datetime.fromisoformat(published_value.replace("Z", "+00:00")), end,
                result.body, True, result.minutes, None, section)


def compose(profile: ReaderProfile, snapshot: dict, history: dict, name: str) -> tuple[Edition, dict, dict]:
    end = datetime.fromisoformat(snapshot["plan"]["end"])
    start = datetime.fromisoformat(snapshot["plan"]["start"])
    signals = normalize_snapshot(snapshot)
    snapshot_identity = fingerprint(snapshot)
    profile_identity = fingerprint(asdict(profile))
    history_identity = fingerprint(history)
    enrichment_by_identity: dict[str, list[dict]] = {}
    for observation in snapshot.get("observations", []):
        attempts = observation.get("enrichment_attempts")
        if attempts:
            for attempt in attempts:
                candidate = attempt.get("candidate_id")
                if candidate:
                    enrichment_by_identity.setdefault(candidate, []).append(dict(attempt))
        else:
            for attempt in observation.get("enrichments", []):
                text = attempt.get("text") or ""
                record = {key: attempt.get(key) for key in ("source", "status", "error") if key in attempt}
                record.update({"outcome": "success", "text_words": len(text.split()), "text_sha256": fingerprint(text)})
                enrichment_by_identity.setdefault(attempt.get("identity", ""), []).append(record)
    rows = []
    prepared = {}
    prior = history.get("stories", {})
    for group in clusters(signals):
        # Prefer direct research/release records; then the richest available text.
        signal = sorted(group, key=lambda s: (s.kind not in ("research preprint", "release notes", "official statement"),
                                              -len(s.text), s.identity))[0]
        identity = min(s.identity for s in group)
        cluster_members = sorted(s.identity for s in group)
        cluster_id = fingerprint({"members": cluster_members})
        candidate_id = fingerprint({"cluster_id": cluster_id, "signal_id": signal.identity})
        previous = prior.get(identity)
        unique_reports = {(s.identity, s.source) for s in group}
        text = signal.title + " " + signal.text
        specific = {topic: weight for topic, weight in profile.specific_interests.items()
                    if weight and lexical(text, topic, signal.title)}
        focused_specific = {topic: weight for topic, weight in specific.items()
                            if topic not in GENERIC_TOPICS}
        generic_specific = {topic: weight for topic, weight in specific.items()
                            if topic in GENERIC_TOPICS}
        # Repository scope only counts when the release body contains topic substance.
        if (signal.kind == "release notes" and profile.interests.get(signal.topic, 0)
                and release_has_substance(signal.text, signal.topic)):
            specific[signal.topic] = profile.interests[signal.topic]
            if signal.topic not in GENERIC_TOPICS:
                focused_specific[signal.topic] = profile.interests[signal.topic]
        broad = {topic: weight for topic, weight in profile.broad_interests.items()
                 if weight and lexical(text, topic, signal.title)}
        local_title = signal.title.casefold()
        local_utility = signal.local and any(word in local_title for word in UTILITY)
        local_exception = signal.local and any(word in text.casefold() for word in EXCEPTION)
        local_relevance = signal.local and (bool(focused_specific or generic_specific or broad)
                                            or local_utility or local_exception)
        exclusions = [topic for topic in profile.exclusions if lexical(text, topic)]
        current_update_claims = material_update_claims(signal.text)
        previous_update_claims = _stored_update_claims(previous) if previous else []
        previous_update_fingerprint = (previous.get("update_fingerprint") if previous else None) or (
            _update_fingerprint(previous_update_claims) if previous else None)
        new_update_claims = (current_update_claims if not previous else
                             _new_update_claims(current_update_claims, previous_update_claims))
        update_claims = _merge_update_claims(previous_update_claims, new_update_claims)
        current_update_fingerprint = _update_fingerprint(update_claims)
        history_status = "new" if not previous else ("textual update" if new_update_claims else "unchanged")
        continuity_reason = (
            "new story; no prior update fingerprint" if not previous else
            ("continuity: material update; new material claim(s) detected" if new_update_claims else
             "continuity: no material update; current claims are covered by prior factual fingerprint")
        )
        specificity = max(focused_specific.values(), default=0)
        generic_specificity = max(generic_specific.values(), default=0)
        relevance = max(broad.values(), default=0)
        familiarity = max(0, len(unique_reports) - 1) + (2 if previous else 0)
        credibility = 3 if signal.kind in ("research preprint", "release notes", "official statement") else 2
        research_quality = academic_quality(signal)
        specific_scores = {}
        specific_score_details = {}
        for topic, weight in specific.items():
            score, detail = story_topic_score(signal, topic, weight)
            specific_scores[topic] = score
            specific_score_details[topic] = detail
        broad_scores = {topic: story_topic_score(signal, topic, weight)[0]
                        for topic, weight in broad.items()}
        ordered_scores = sorted(specific_scores.values(), reverse=True)
        primary_specific_score = ordered_scores[0] if ordered_scores else 0
        secondary_specific_score = ordered_scores[1] if len(ordered_scores) > 1 else 0
        broad_score = max(broad_scores.values(), default=0)
        ranking_score = (primary_specific_score + min(secondary_specific_score // 6, 12)
                         + min(broad_score // 12, 6) + research_quality
                         + (8 if local_utility else 0) - min(familiarity, 4))
        attention = ranking_score
        editorial_reasons = []
        date_basis = signal.event_date if signal.local and signal.event_date else signal.published
        if not date_basis:
            editorial_reasons.append("missing publication date")
        elif signal.local and signal.event_date:
            event_day = datetime.fromisoformat(signal.event_date).date()
            if not start.date() <= event_day <= end.date():
                editorial_reasons.append("outside event window")
        else:
            published = datetime.fromisoformat(date_basis.replace("Z", "+00:00"))
            published = (published.replace(tzinfo=UTC) if published.tzinfo is None
                         else published.astimezone(UTC))
            if not start <= published <= end:
                editorial_reasons.append("outside discovery window")
        if signal.language.split("-")[0] not in profile.languages:
            editorial_reasons.append("language outside profile")
        if exclusions:
            editorial_reasons.append("excluded: " + ", ".join(exclusions))
        if research_quality <= -6:
            editorial_reasons.append("weak academic source substance")
        if previous and history_status == "unchanged":
            editorial_reasons.append(continuity_reason)
        has_focused_profile = any(topic not in GENERIC_TOPICS for topic, weight in profile.specific_interests.items() if weight)
        if has_focused_profile and not focused_specific and not local_relevance:
            editorial_reasons.append("insufficient focused attention")
        elif not has_focused_profile and not specific and not local_relevance and relevance < 3:
            editorial_reasons.append("insufficient specific attention")
        if lexical(text, "artificial_intelligence", signal.title) and not any(t != "artificial_intelligence" for t in focused_specific):
            editorial_reasons.append("generic AI without specific mechanism or application match")
        if signal.local:
            policy = profile.local_information.policy
            if policy == "none" or (policy == "exception_only" and not local_exception) or (policy == "utility_only" and not local_utility):
                editorial_reasons.append("local policy: " + policy)

        source_text_words = len(signal.text.split())
        treatment_required = source_text_words > 1400
        treatment_reasons = (["source text exceeds bounded whole-text treatment; extraction or summarization required"]
                             if treatment_required else [])
        row = {"id": identity, "signal_id": signal.identity, "candidate_id": candidate_id,
               "story_id": cluster_id, "cluster_id": cluster_id, "cluster_members": cluster_members,
               "snapshot_id": snapshot_identity, "profile_id": profile_identity, "history_id": history_identity,
               "title": signal.title, "source": signal.source, "url": signal.url,
               "published": signal.published, "event_date": signal.event_date, "date_basis": date_basis,
               "kind": signal.kind, "provenance": [asdict(s) for s in group],
               "enrichment_attempts": enrichment_by_identity.get(signal.identity, []),
               "credibility": credibility, "credibility_basis": "direct provenance" if credibility == 3 else "publisher provenance; claims unverified",
               "specific_matches": specific, "focused_specific_matches": focused_specific,
               "generic_specific_matches": generic_specific, "broad_matches": broad,
               "specificity": specificity, "generic_specificity": generic_specificity,
               "relevance": relevance, "familiarity": familiarity, "independent_corroboration": "not established",
               "distinct_reports": len(unique_reports), "local_utility": local_utility,
                 "academic_quality": research_quality, "history": history_status, "new_fact_count": len(new_update_claims),
                 "continuity_reason": continuity_reason, "previous_update_fingerprint": previous_update_fingerprint,
                 "update_fingerprint": current_update_fingerprint, "update_claims": update_claims,
                 "new_update_claims": new_update_claims,
               "source_text_words": source_text_words, "enrichment_candidate": source_text_words < 35,
               "attention": attention, "ranking_score": ranking_score, "specificity_score": primary_specific_score,
               "specific_match_scores": specific_scores, "specific_match_details": specific_score_details,
               "broad_match_scores": broad_scores, "editorial_reasons": editorial_reasons,
               "editorially_admissible": not editorial_reasons, "selection_reasons": [], "selected": False,
               "treatment_required": treatment_required, "treatment_was_required": treatment_required,
               "treatment_ready": not treatment_required,
               "treatment_status": "treatment-required" if treatment_required else "treatment-ready",
               "treatment_type": "pending" if treatment_required else "source-text",
               "treatment_reasons": treatment_reasons, "treatment": "extraction or summarization required" if treatment_required else "source-text",
               "treatment_source_words": source_text_words, "treatment_output_words": None,
               "treatment_selected_sentences": 0, "treatment_evidence": [],
               "treatment_cost_seconds": None, "cost_seconds": None, "publication_reasons": [],
               "publication_status": "not selected", "published_to_edition": False,
               "reasons": list(editorial_reasons)}
        rows.append(row)
        prepared[identity] = signal

    rows.sort(key=lambda row: (-row["attention"], -row["specificity"], row["id"]))
    admissible_rows = [row for row in rows if row["editorially_admissible"]]
    composition_floor = max(COMPOSITION_MINIMUM_SCORE,
                            max((row["ranking_score"] for row in admissible_rows), default=0) // 3)
    target_seconds = profile.target_reading_minutes * 60
    maximum_minutes = profile.maximum_reading_minutes or profile.target_reading_minutes
    maximum_seconds = maximum_minutes * 60
    for row in rows:
        signal = prepared[row["id"]]
        row["publisher"] = _publisher(signal) or "unresolved publisher"
        row["composition_topic"] = _composition_topic(row, signal)
        row["company"] = _composition_company(row, signal)
        row["estimated_cost_seconds"] = _estimated_cost_seconds(signal)
        row["composition_penalty"] = 0
        row["composition_score"] = row["ranking_score"]

    used = 0
    items = []
    next_history = {"schema": 1, "stories": dict(prior)}
    exposure: dict[str, dict[str, int]] = {"topic": {}, "publisher": {}, "company": {}, "kind": {}}
    treatment_results: dict[str, TreatmentResult] = {}

    def treatment_result(row: dict, signal: Signal) -> TreatmentResult:
        result = treatment_results.get(row["id"])
        if result is None:
            result = treat_signal(signal, facts(signal.text) if row["history"] == "textual update" else None)
            treatment_results[row["id"]] = result
        return result

    while True:
        choices = []
        for row in rows:
            if not row["editorially_admissible"] or row["selected"]:
                continue
            signal = prepared[row["id"]]
            dimensions = _composition_dimensions(row, signal)
            dimensions["publisher"] = row["publisher"]
            penalty = _composition_penalty(dimensions, exposure)
            novelty = (COMPOSITION_NOVELTY_BONUS
                       if not exposure["topic"].get(dimensions["topic"], 0) else 0)
            score = row["ranking_score"] - penalty + novelty
            row["composition_penalty"] = penalty
            row["composition_score"] = score
            if score < composition_floor:
                continue
            result = treatment_result(row, signal)
            actual_cost_seconds = result.minutes * 60
            if used + actual_cost_seconds > maximum_seconds:
                continue
            choices.append((score, row, dimensions, penalty, result, actual_cost_seconds))
        if not choices:
            break
        score, row, dimensions, penalty, result, actual_cost_seconds = min(
            choices,
            key=lambda choice: (-choice[0], -choice[1]["ranking_score"],
                                choice[5], choice[1]["id"]),
        )
        row["selected"] = True
        row["composition_score"] = score
        row["composition_penalty"] = penalty
        _apply_treatment(row, result)
        if not result.publication_ready:
            _withhold_treatment(row, result)
            continue
        row["publication_status"] = ("selected; treated"
                                      if row["treatment_was_required"]
                                      else "selected; treatment-ready")
        items.append(_edition_item(row, prepared[row["id"]], result, end))
        used += actual_cost_seconds
        for key, value in dimensions.items():
            if value is not None:
                exposure[key][value] = exposure[key].get(value, 0) + 1
        row["published_to_edition"] = True
        row["publication_status"] = "published"
        next_history["stories"][row["id"]] = {
            "facts": facts(prepared[row["id"]].text),
            "update_fingerprint": row["update_fingerprint"],
            "update_claims": row["update_claims"],
            "published_in": end.isoformat(), "title": prepared[row["id"]].title,
        }

    used = sum(item.estimated_reading_minutes * 60 for item in items)
    for row in rows:
        if not row["editorially_admissible"] or row["selected"]:
            continue
        signal = prepared[row["id"]]
        dimensions = _composition_dimensions(row, signal)
        dimensions["publisher"] = row["publisher"]
        penalty = _composition_penalty(dimensions, exposure)
        novelty = (COMPOSITION_NOVELTY_BONUS
                   if not exposure["topic"].get(dimensions["topic"], 0) else 0)
        score = row["ranking_score"] - penalty + novelty
        row["composition_penalty"] = penalty
        row["composition_score"] = score
        reasons = []
        candidate_result = treatment_results.get(row["id"])
        candidate_cost_seconds = (candidate_result.minutes * 60
                                  if candidate_result is not None
                                  else row["estimated_cost_seconds"])
        if used + candidate_cost_seconds > maximum_seconds:
            reasons.append("exceeds maximum edition window")
        if score < composition_floor:
            reasons.append("below composition quality floor after concentration adjustment")
        if not reasons:
            reasons.append("not selected after stronger composition alternatives")
        row["selection_reasons"].extend(reasons)
        row["reasons"].extend(reasons)

    # Bounded local continuity ledger; deterministic newest-first retention.
    next_history["stories"] = dict(sorted(next_history["stories"].items(),
        key=lambda pair: (pair[1]["published_in"], pair[0]), reverse=True)[:1000])
    edition_id = fingerprint({"name": name, "end": end.isoformat(), "items": [(item.key, item.body_xhtml) for item in items]})
    edition = Edition(edition_id, name, end, end.date(), profile.target_reading_minutes, tuple(items))
    interest_weights = {**profile.broad_interests, **profile.specific_interests}
    attention_areas = {}
    for topic, weight in interest_weights.items():
        if not weight:
            continue
        topic_signals = [signal for signal in signals if signal.topic == topic]
        matched_rows = [row for row in rows if topic in row["specific_matches"] or topic in row["broad_matches"]]
        attention_areas[topic] = {"weight": weight,
            "scope": "specific" if topic in profile.specific_interests else "broad",
            "discovered_candidates": len(topic_signals),
            "matched_candidates": len(matched_rows),
            "admissible_candidates": sum(row["editorially_admissible"] for row in matched_rows),
            "selected_candidates": sum(row["selected"] for row in matched_rows),
            "published_candidates": sum(row["published_to_edition"] for row in matched_rows),
            "sources": sorted({signal.source for signal in topic_signals})}
    published_rows = [row for row in rows if row["published_to_edition"]]
    discovery_source_mix: dict[str, int] = {}
    publisher_mix: dict[str, int] = {}
    topic_mix: dict[str, int] = {}
    company_mix: dict[str, int] = {}
    kind_mix: dict[str, int] = {}
    for row in published_rows:
        signal = prepared[row["id"]]
        discovery_source_mix[signal.source] = discovery_source_mix.get(signal.source, 0) + 1
        publisher_mix[row["publisher"]] = publisher_mix.get(row["publisher"], 0) + 1
        topic_mix[row["composition_topic"]] = topic_mix.get(row["composition_topic"], 0) + 1
        if row["company"]:
            company_mix[row["company"]] = company_mix.get(row["company"], 0) + 1
        kind_mix[row["kind"]] = kind_mix.get(row["kind"], 0) + 1
    selected_titles = [row["title"] for row in rows if row["selected"]]
    published_titles = [item.title for item in items]
    selected_rows = [row for row in rows if row["selected"]]
    for row in rows:
        row["stage_decisions"] = {
            "admission": {"admitted": row["editorially_admissible"], "reasons": list(row["editorial_reasons"])},
            "ranking": {"score": row["ranking_score"], "matched_interests": row["specific_matches"], "specific_scores": row["specific_match_scores"], "broad_scores": row["broad_match_scores"]},
            "shortlist": {"selected": row["selected"], "reasons": list(row["selection_reasons"])},
            "treatment": {"status": row["treatment_status"], "required": row["treatment_required"], "reasons": list(row["treatment_reasons"])},
            "composition": {"score": row["composition_score"], "penalty": row["composition_penalty"], "selected": row["selected"], "reasons": list(row["selection_reasons"])},
            "publication": {"status": row["publication_status"], "published": row["published_to_edition"], "reasons": list(row["publication_reasons"])},
        }
    code_state = _code_state()
    run_manifest = {
        "schema": 1,
        "run_id": fingerprint({"snapshot": snapshot_identity, "profile": profile_identity, "history": history_identity, "end": end.isoformat()}),
        "discovery_window": {"start": start.isoformat(), "end": end.isoformat()},
        "plan_version": snapshot.get("plan", {}).get("version"),
        "snapshot_identity": snapshot_identity,
        "profile_identity": profile_identity,
        "history_identity": history_identity,
        "code_revision": _code_revision(),
        "tracked_worktree_dirty": code_state["tracked_worktree_dirty"],
        "source_state_fingerprint": code_state["source_state_fingerprint"],
        "source_state_scope": code_state["source_state_scope"],
    }
    report = {"schema": 1, "profile": name, "window": {"start": start.isoformat(), "end": end.isoformat()},
              "run_manifest": run_manifest,
              "plan": snapshot["plan"], "history_input": history,
              "providers": [{key: value for key, value in o.items() if key != "body"} for o in snapshot["observations"]],
              "normalized_signals": len(signals), "clusters": len(rows), "used_seconds": used,
                "budget_seconds": target_seconds, "maximum_seconds": maximum_seconds,
                "underfill_seconds": max(0, target_seconds - used), "shortlist_cap": None,
                "composition_floor": composition_floor,
              "editorially_admissible": sum(row["editorially_admissible"] for row in rows),
              "selected_titles": selected_titles, "published_titles": published_titles,
              "attention_areas": attention_areas,
                "composition": {"target_seconds": target_seconds, "maximum_seconds": maximum_seconds,
                                "underfill_seconds": max(0, target_seconds - used),
                                "floor": composition_floor, "discovery_source_mix": discovery_source_mix,
                                "publisher_mix": publisher_mix, "topic_mix": topic_mix,
                                "company_mix": company_mix, "kind_mix": kind_mix},
              "treatment_summary": {"selected": len(selected_rows),
                                    "required": sum(row["treatment_required"] for row in selected_rows),
                                    "treated": sum(row["treatment_was_required"] for row in selected_rows),
                                    "ready": sum(row["treatment_ready"] for row in selected_rows),
                                    "published": sum(row["published_to_edition"] for row in selected_rows)},
              "enrichment": {"attempted": sum(o.get("enrichment_count", 0) for o in snapshot["observations"]),
                             "enriched_decisions": sum(any(p.get("enriched") for p in r.get("provenance", [])) for r in rows),
                             "selected_enriched": sum(r["selected"] and any(p.get("enriched") for p in r.get("provenance", [])) for r in rows)},
                "decisions": rows, "limitations": ["Exact-identity/title clustering; semantic paraphrases may remain separate.",
                "Material update detection fingerprints factual claims; retrieval-only additions are suppressed.",
              "Research treatment preserves supplied evidence from the source, not the full paper or independent peer-review assessment.",
              "Feed text can lack mechanism or event details; no linked-page extraction or fabricated completion.",
              "Long selected sources receive deterministic content-aware extractive treatment; no AI service is required.",
              "No inferred world-event importance; generic headlines do not bypass specific attention admission."]}
    return edition, report, next_history


async def add_images(edition: Edition, report: dict, publication: PublicationConfig) -> Edition:
    """At most two publisher-host thumbnails, two 512 KB requests, 256 KB packaged."""
    from .images import embed_article_images
    candidates = []
    feeds = {}
    allowed = {}
    for row in report["decisions"]:
        if row["selected"]:
            signal = row["provenance"][0]
            url = signal.get("image_url")
            if url and urlsplit(url).scheme == "https" and urlsplit(url).hostname == urlsplit(row["url"]).hostname:
                allowed[row["url"]] = url
    for item in edition.items:
        if item.canonical_url in allowed and len(candidates) < 2:
            candidates.append(replace(item, image=ArticleImage(allowed[item.canonical_url], "", "")))
            feeds[item.source_id] = FeedConfig(item.source_id, item.source_name, item.canonical_url)
    bounded = replace(publication, max_response_bytes=512_000, read_timeout_seconds=8)
    embedded = await embed_article_images(tuple(candidates), feeds, bounded)
    accepted = {}
    total = 0
    for item in embedded:
        if item.image and total + len(item.image.data) <= 256_000:
            accepted[item.key] = item.image
            total += len(item.image.data)
    report["images"].update(attempted=len(candidates), embedded=len(accepted), packaged_bytes=total)
    return replace(edition, items=tuple(replace(item, image=accepted.get(item.key)) for item in edition.items))


async def run(profile_path: Path, output: Path, end: datetime, hours: int = 168,
              replay: Path | None = None, history_path: Path | None = None,
              images: bool = False, history_input: Path | None = None) -> dict:
    profile = load_reader_profile(profile_path)
    name = profile_path.stem
    output.mkdir(parents=True, exist_ok=True)
    plan = compile_plan(profile, end, hours)
    if replay:
        snapshot = json.loads(replay.read_text(encoding="utf-8"))
        # Replay consumes the frozen plan embedded in the snapshot.
        # The snapshot is the authority for its original window and strategy.
        write_json(output / "snapshot.json", snapshot)
    else:
        snapshot = await capture(plan, output / "snapshot.json")
    history = json.loads(history_input.read_text(encoding="utf-8")) if history_input else (
        json.loads(history_path.read_text(encoding="utf-8")) if history_path and history_path.exists() else {"schema": 1, "stories": {}})
    edition, report, next_history = compose(profile, snapshot, history, name)
    report["images"] = {"enabled": images, "attempted": 0, "embedded": 0, "packaged_bytes": 0,
                        "max_images": 2, "max_download_bytes_each": 512_000, "max_packaged_bytes": 256_000}
    write_json(output / "history-input.json", history)
    write_json(output / "run-manifest.json", report["run_manifest"])
    write_json(output / "decision-trace.json", {"schema": 1, "run_manifest": report["run_manifest"], "decisions": report["decisions"]})
    publication = PublicationConfig("agu", profile.languages[0], "UTC", hours, 30, output,
                                    output / "unused.sqlite", 3, 5, 15, 2_000_000)
    if images and edition.items:
        edition = await add_images(edition, report, publication)
    report["epub"] = str(output / f"agu-{name}-{end.date()}.epub") if edition.items else None
    write_json(output / "diagnostics.json", report)
    shortlist = [row for row in report["decisions"] if row["selected"]]
    lines = [f"# {name}: {end.date()}", "", f"Window: {snapshot['plan']['start']} to {snapshot['plan']['end']}",
             f"Reading: {report['used_seconds'] // 60}/{profile.target_reading_minutes} minutes",
             f"Editorially admissible: {report['editorially_admissible']}",
             f"Editorial shortlist: {len(shortlist)}; treated: {report['treatment_summary']['treated']}; treatment-ready: {report['treatment_summary']['ready']}",
             "", "## Editorial shortlist"]
    lines.extend(f"- {row['title']} [{row['publication_status']}]" for row in shortlist)
    lines.extend(["", "## Published"])
    lines.extend(f"- {item.title} ({item.estimated_reading_minutes} min)" for item in edition.items)
    lines.extend(["", "## Provider observations"])
    lines.extend(f"- {o['request']['source']} / {o['request']['topic']}: {o.get('error', str(o.get('normalized_count', 0)) + ' candidates')}" for o in snapshot["observations"])
    lines.extend(["", "## Decisions"])
    lines.extend(f"- {r['title']}: editorially_admissible={r['editorially_admissible']}; selected={r['selected']}; treatment={r['treatment_status']} ({r.get('treatment_type', 'unknown')}); status={r['publication_status']}; why={'; '.join(r['reasons']) or 'none'}; attention={r['attention']}, specificity={r['specificity']}, credibility={r['credibility']}, familiarity={r['familiarity']}, history={r['history']}, cost={r['cost_seconds']}s" for r in report["decisions"])
    lines.extend(["", "## Limits", *["- " + value for value in report["limitations"]]])
    (output / "diagnostics.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not edition.items and not report["selected_titles"]:
        raise ValueError(f"no admissible stories; diagnostics written to {output}")
    if edition.items:
        build_epub(edition, publication, Path(report["epub"]))
    if history_path and not replay:
        write_json(history_path, next_history)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--end", default="2026-09-12T08:00:00+00:00")
    parser.add_argument("--hours", type=int, default=168)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--history", type=Path)
    parser.add_argument("--history-input", type=Path, help="explicit frozen continuity input for exact replay")
    parser.add_argument("--images", action="store_true", help="opt in to bounded publisher thumbnails")
    args = parser.parse_args()
    try:
        report = asyncio.run(run(args.profile, args.output, datetime.fromisoformat(args.end), args.hours,
                                 args.replay, args.history, args.images, args.history_input))
    except (ValueError, OSError) as error:
        parser.exit(1, f"agu morning: {error}\n")
    print(json.dumps({"epub": report["epub"], "stories": report["selected_titles"],
                      "diagnostics": str(args.output / "diagnostics.json")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
