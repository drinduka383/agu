"""Source-neutral factual-claim continuity helpers shared by edition paths."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata


_FINGERPRINT_VERSION = 1
_STOPWORDS = frozenset(
    "a an and are as at be been being by can could did do does for from had has have he her his "
    "how in into is it its may more most of on or our said she that the their them then there "
    "these they this to was we were what when where which who will with would you according "
    "also today currently".split()
)
_ALIASES = {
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
_NOISE = frozenset({
    "advertisement", "skip to main content", "news & analysis", "products", "design", "tools",
    "about us", "aspencore network", "contact us", "subscribe", "sign in", "menu",
})
_FAQ = re.compile(r"\b(?:quick answers|frequently asked questions|faq|q\s*&\s*a)\b", re.I)
_QUESTION = re.compile(r"^(?:what|who|how|why|when|where|which)\b", re.I)
_BACKGROUND = re.compile(
    r"^(?:about(?: the company)?|background|overview|history|company profile|the company was founded|"
    r"founded in|the company is based|the team consists|according to its website|this article)\b",
    re.I,
)
_CAPTION = re.compile(
    r"(?:^(?:photo|image|caption|credit|courtesy|figure)\b|\((?:left|right|center|middle|from left|from right)\))",
    re.I,
)
_TERMINAL = re.compile(r"[.!?][\"'»”’\)\]]*$")
_PATTERNS = (
    ("release", re.compile(r"\b(?:announc\w*|adopt\w*|launch\w*|releas\w*|introduc\w*|unveil\w*|deploy\w*|integrat\w*|connect\w*|partner\w*|acquir\w*|ship\w*)\b", re.I)),
    ("result", re.compile(r"\b(?:find\w*|show\w*|demonstrat\w*|achiev\w*|result\w*|perform\w*|outperform\w*|measur\w*|benchmark\w*|improv\w*|reduc\w*|increas\w*|decreas\w*|accelerat\w*)\b", re.I)),
    ("decision", re.compile(r"\b(?:decid\w*|approv\w*|reject\w*|vot\w*|elect\w*|select\w*|sett\w*|sign\w*|agre\w*)\b", re.I)),
    ("status", re.compile(r"\b(?:availab\w*|delay\w*|cancel\w*|complet\w*|ongo\w*|pending|approv\w*|reject\w*|deplo\w*|releas\w*|open|clos\w*|underway|planned)\b", re.I)),
    ("consequence", re.compile(r"\b(?:enabl\w*|allow\w*|lead\w*|result\w*|caus\w*|impact\w*|consequence\w*|mean\w*|because|therefore|lower\w*|higher\w*|faster|slower|risk\w*|cost\w*|benefit\w*)\b", re.I)),
    ("specification", re.compile(r"\b(?:up to|at least|specification\w*|specs?\b|\d+(?:\.\d+)?\s*(?:x|%|percent|ghz|mhz|khz|gb|tb|mb|kb|nm|bit|bits|week\w*|month\w*|year\w*|million|billion))", re.I)),
    ("date", re.compile(r"\b(?:19|20)\d{2}\b|\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b", re.I)),
)
_ANCHORS = frozenset({
    "approve", "reject", "pending", "delay", "cancel", "complete", "ongo", "available", "deploy",
    "release", "adopt", "launch", "plan", "open", "close", "underway",
})


_FACTS_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_MULTI_FACTS_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])\s*|\n+")
_LATIN_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[./-][a-z0-9]+)*")


def facts(text: str) -> list[str]:
    return [part.strip() for part in _FACTS_SPLIT_RE.split(text) if part.strip()]


def multilingual_facts(text: str) -> list[str]:
    """Split sentences across Latin (.!?) and CJK (。！？) punctuation."""
    return [part.strip() for part in _MULTI_FACTS_SPLIT_RE.split(text) if part.strip()]


def _canonical_token(token: str) -> str:
    token = _ALIASES.get(token, token)
    if token.endswith("ies") and len(token) > 4:
        token = token[:-3] + "y"
    elif token.endswith("ing") and len(token) > 5:
        token = token[:-3]
    elif token.endswith("ed") and len(token) > 4:
        token = token[:-2]
    elif token.endswith("s") and not token.endswith("ss") and len(token) > 4:
        token = token[:-1]
    return _ALIASES.get(token, token)


_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")


def _fold_latin(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _cjk_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for run in _CJK_RUN_RE.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
    return tokens


def _tokens(text: str) -> list[str]:
    # Pure ASCII strings are NFKC/NFKD fixed points with no combining marks or CJK runs.
    if text.isascii():
        raw = _LATIN_TOKEN_RE.findall(text.lower())
        return sorted({
            token for token in (_canonical_token(value) for value in raw)
            if len(token) > 2 and token not in _STOPWORDS
        })
    normalized = unicodedata.normalize("NFKC", text).casefold()
    folded = _fold_latin(normalized)
    raw = _LATIN_TOKEN_RE.findall(folded)
    latin = {
        token for token in (_canonical_token(value) for value in raw)
        if len(token) > 2 and token not in _STOPWORDS
    }
    return sorted(latin | set(_cjk_tokens(normalized)))


def title_tokens(text: str) -> frozenset[str]:
    """Multilingual normalized tokens (Latin/Albanian folded + CJK bigrams) for dedupe."""
    return frozenset(_tokens(text))


def token_jaccard(left: frozenset[str] | set[str], right: frozenset[str] | set[str]) -> float:
    if not left or not right:
        return 0.0
    union = len(left | right)
    return len(left & right) / union if union else 0.0


def material_update_claims(text: str) -> list[dict[str, object]]:
    """Extract conservative, order-independent material event claims."""
    claims: dict[str, dict[str, object]] = {}
    for part in facts(text):
        normalized = " ".join(
            (part if part.isascii() else unicodedata.normalize("NFKC", part)).split()
        )
        lowered = normalized.casefold()
        if _FAQ.search(normalized) or _QUESTION.match(normalized):
            break
        if (not normalized or lowered in _NOISE or _BACKGROUND.match(normalized)
                or lowered.startswith(("skip to ", "news the ", "the trusted news "))
                or _CAPTION.search(normalized) or not _TERMINAL.search(normalized)):
            continue
        kinds = tuple(kind for kind, pattern in _PATTERNS if pattern.search(normalized))
        if not kinds:
            continue
        tokens = _tokens(normalized)
        if len(tokens) < 3:
            continue
        claim = {"kind": "+".join(kinds), "tokens": tokens, "text": normalized}
        claims.setdefault(str(claim["kind"]) + "|" + " ".join(tokens), claim)
    return sorted(claims.values(), key=lambda claim: (str(claim["kind"]), tuple(claim["tokens"])))


_MULTILINGUAL_TERMINAL = re.compile(r"[.!?。！？][\"'»”’」』\)\]]*$")
_NUMERIC_CLAIM = re.compile(r"\d+(?:[.,]\d+)?(?:\s*%|°[CF]?|\b)")


def multilingual_update_claims(text: str, language: str = "en") -> list[dict[str, object]]:
    """Extract factual update claims across English, Albanian, Chinese, and other scripts."""
    base = (language or "en").split("-", 1)[0].casefold()
    if base == "en":
        return material_update_claims(text)
    claims: dict[str, dict[str, object]] = {}
    for part in multilingual_facts(text):
        normalized = " ".join(
            (part if part.isascii() else unicodedata.normalize("NFKC", part)).split()
        )
        if not normalized or normalized.endswith(("?", "？")):
            continue
        lowered = normalized.casefold()
        if lowered in _NOISE or _CAPTION.search(normalized):
            continue
        if not _MULTILINGUAL_TERMINAL.search(normalized):
            continue
        tokens = _tokens(normalized)
        if len(tokens) < 4:
            continue
        kind = "quantitative" if _NUMERIC_CLAIM.search(normalized) else "statement"
        claim = {"kind": kind, "tokens": tokens, "text": normalized}
        claims.setdefault(f"{kind}|" + " ".join(tokens), claim)
    return sorted(claims.values(), key=lambda claim: (str(claim["kind"]), tuple(claim["tokens"])))


def update_fingerprint(claims: list[dict[str, object]]) -> str:
    value = {
        "version": _FINGERPRINT_VERSION,
        "claims": [{"kind": claim["kind"], "tokens": claim["tokens"]} for claim in claims],
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _claim_anchors(claim: dict[str, object]) -> set[str]:
    return {
        token for token in claim["tokens"]
        if any(character.isdigit() for character in token) or token in _ANCHORS
    }


def _claims_match(current: dict[str, object], previous: dict[str, object]) -> bool:
    left, right = set(current["tokens"]), set(previous["tokens"])
    overlap = len(left & right)
    if overlap < 3:
        return False
    minimum = min(len(left), len(right))
    union = len(left | right)
    return overlap / minimum >= 0.7 and overlap / union >= 0.45


def new_update_claims(
    current: list[dict[str, object]], previous: list[dict[str, object]],
) -> list[dict[str, object]]:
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


def merge_update_claims(
    previous: list[dict[str, object]], new: list[dict[str, object]],
) -> list[dict[str, object]]:
    merged = {}
    for claim in previous + new:
        key = str(claim["kind"]) + "|" + " ".join(claim["tokens"])
        merged.setdefault(key, claim)
    return sorted(merged.values(), key=lambda claim: (str(claim["kind"]), tuple(claim["tokens"])))
