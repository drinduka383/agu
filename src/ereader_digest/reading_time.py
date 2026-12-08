"""Multilingual (Latin, Albanian, CJK, mixed-script) reading-time and script helpers."""
from __future__ import annotations

import html
import math
import re

_TAG_RE = re.compile(r"<[^>]+>")
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_ARABIC_RE = re.compile(r"[\u0600-\u06ff]")
_WORD_RE = re.compile(r"\b[\w'-]+\b", re.UNICODE)
_BCP47_RE = re.compile(r"^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$")

_ALBANIAN_MARKERS = frozenset({
    "është", "eshte", "për", "në", "të", "dhe", "nga", "që", "një",
    "janë", "jane", "duke", "nuk", "por", "edhe", "pas", "para",
    "kosovë", "kosova", "kosovës", "prishtinë", "prishtina", "prishtinës",
    "shqipëri", "shqipëria", "shqipërisë", "qeveria", "kuvendi",
})


def plain_text(value: str) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", value))).strip()


def script_counts(text: str) -> tuple[int, int]:
    """Return (non_cjk_word_count, cjk_character_count) for plain or HTML text."""
    cleaned = plain_text(text)
    if not cleaned:
        return 0, 0
    cjk_chars = len(_CJK_CHAR_RE.findall(cleaned))
    if cjk_chars == 0:
        return len(_WORD_RE.findall(cleaned)), 0
    without_cjk = _CJK_CHAR_RE.sub(" ", cleaned)
    words = len(_WORD_RE.findall(without_cjk))
    return words, cjk_chars


def effective_word_count(text: str) -> int:
    """Word-equivalent count: exact Latin/Unicode words plus CJK character equivalents."""
    words, cjk_chars = script_counts(text)
    if cjk_chars == 0:
        return words
    return words + math.ceil(cjk_chars * 200 / 450)


def estimate_reading_seconds(
    text: str,
    *,
    words_per_minute: int = 200,
    cjk_chars_per_minute: int = 450,
) -> int:
    """Estimate reading time in seconds accurately across Latin, Albanian, and CJK scripts."""
    words, cjk_chars = script_counts(text)
    if cjk_chars == 0:
        return max(1, math.ceil(words * 60 / words_per_minute))
    seconds = (words * 60 / words_per_minute) + (cjk_chars * 60 / cjk_chars_per_minute)
    return max(1, math.ceil(seconds))


def estimate_reading_minutes(
    body_xhtml: str,
    *,
    words_per_minute: int = 220,
    cjk_chars_per_minute: int = 450,
) -> int:
    """Estimate reading time in minutes (minimum 1) across Latin and CJK scripts."""
    words, cjk_chars = script_counts(body_xhtml)
    if cjk_chars == 0:
        return max(1, (words + words_per_minute - 1) // words_per_minute)
    minutes = (words / words_per_minute) + (cjk_chars / cjk_chars_per_minute)
    return max(1, math.ceil(minutes))


def normalize_language_tag(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().replace("_", "-")
    if not cleaned or not _BCP47_RE.fullmatch(cleaned):
        return None
    parts = cleaned.split("-")
    normalized = [parts[0].lower()]
    for part in parts[1:]:
        if len(part) == 4 and part.isalpha():
            normalized.append(part.title())
        elif len(part) == 2 and part.isalpha():
            normalized.append(part.upper())
        else:
            normalized.append(part.lower())
    return "-".join(normalized)


def detect_script_language(text: str, *, fallback: str = "en") -> str:
    """Deterministic script & lightweight Albanian detector for untagged feed entries."""
    cleaned = plain_text(text)
    letters = [ch for ch in cleaned if ch.isalpha()]
    total = len(letters)
    if total < 6:
        return normalize_language_tag(fallback) or "en"
    kana = len(_KANA_RE.findall(cleaned))
    hangul = len(_HANGUL_RE.findall(cleaned))
    han = len(_HAN_RE.findall(cleaned))
    cyrillic = len(_CYRILLIC_RE.findall(cleaned))
    arabic = len(_ARABIC_RE.findall(cleaned))
    if kana / total >= 0.15:
        return "ja"
    if hangul / total >= 0.20:
        return "ko"
    if han / total >= 0.15:
        return "zh"
    if cyrillic / total >= 0.30:
        return "sr" if any(ch in cleaned.casefold() for ch in "ђјљњћџ") else "ru"
    if arabic / total >= 0.30:
        return "ar"
    lowered = cleaned.casefold()
    words = set(_WORD_RE.findall(lowered))
    sq_hits = len(words & _ALBANIAN_MARKERS)
    diacritics = lowered.count("ë") + lowered.count("ç")
    if sq_hits >= 3 or (sq_hits >= 2 and diacritics >= 2):
        return "sq"
    return normalize_language_tag(fallback) or "en"
