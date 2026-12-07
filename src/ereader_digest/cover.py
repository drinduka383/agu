"""Editorial e-ink cover generation for agu (Kobo Sync & preview).

Primary style (``aperture``):
    Flat matte monochrome upper field overlaid with full 15 m NASA SRTM
    topographic contours of the Prishtina basin (75 m index ridges emphasized
    for 16-level e-ink contrast), full-width oversized ``agu`` poster
    wordmark, optically centered ``Morning Edition`` / ``No. XXX`` lockup, and
    an unruled pure-white Japanese *obi* band with balanced Swiss-poster
    typography and an upright date column (zero gradients).

Alternate / fallback style (``broadsheet``):
    Asymmetric Swiss-Japanese editorial serif broadsheet with a double-ruled
    *daisen* title cartouche, 1-bit dithered newsprint toner mist, and a
    calibrated right-hand issue index column.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from importlib import resources
from io import BytesIO
import json
import os
from pathlib import Path
import re
from xml.etree import ElementTree as ET
import zipfile

from PIL import Image, ImageDraw, ImageFont

COVER_STYLES = ("aperture", "broadsheet")

_MONTHS_FULL = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_MONTHS_SHORT = (
    "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
)
_WEEKDAYS_UPPER = (
    "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY",
)

_LOCAL_WIN_FONTS = (
    Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts"
    if os.environ.get("LOCALAPPDATA")
    else None
)


def _win_user_font(filename: str) -> tuple[str, ...]:
    if _LOCAL_WIN_FONTS is None:
        return ()
    return (str(_LOCAL_WIN_FONTS / filename),)


# Cross-platform font search paths prioritizing one unified grotesque family (Inter)
# across Raspberry Pi / Debian, Ubuntu, macOS, and Windows.
_SANS_DISPLAY_BOLD_CANDIDATES = (
    "/usr/share/fonts/opentype/inter/InterDisplay-Bold.otf",
    "/usr/share/fonts/truetype/inter/InterDisplay-Bold.ttf",
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
    *_win_user_font("InterDisplay-Bold.otf"),
    *_win_user_font("Inter-Bold.otf"),
    *_win_user_font("Inter-SemiBold.otf"),
    "C:/Windows/Fonts/HelveticaNeueBold.otf",
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexSans-Bold.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexSans-Bold.otf",
    "/usr/share/fonts/opentype/urw-base35/NimbusSans-Bold.otf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
)
_SANS_BOLD_CANDIDATES = (
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
    "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
    "/usr/share/fonts/truetype/inter/Inter-SemiBold.ttf",
    *_win_user_font("Inter-Bold.otf"),
    *_win_user_font("Inter-SemiBold.otf"),
    "C:/Windows/Fonts/HelveticaNeueBold.otf",
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexSans-Bold.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexSans-Bold.otf",
    "/usr/share/fonts/opentype/urw-base35/NimbusSans-Bold.otf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
)
_SANS_MEDIUM_CANDIDATES = (
    "/usr/share/fonts/opentype/inter/Inter-Medium.otf",
    "/usr/share/fonts/truetype/inter/Inter-Medium.ttf",
    "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
    *_win_user_font("Inter-Medium.otf"),
    *_win_user_font("Inter-SemiBold.otf"),
    "C:/Windows/Fonts/HelveticaNeueMedium.otf",
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexSans-Medium.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexSans-Medium.otf",
    "/usr/share/fonts/opentype/urw-base35/NimbusSans-Regular.otf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)
_SANS_REGULAR_CANDIDATES = (
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
    "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
    *_win_user_font("Inter-Regular.otf"),
    "C:/Windows/Fonts/HelveticaNeueRoman.otf",
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexSans-Regular.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexSans-Regular.otf",
    "/usr/share/fonts/opentype/urw-base35/NimbusSans-Regular.otf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
)
_MONO_BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexMono-SemiBold.ttf",
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexMono-Medium.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexMono-SemiBold.otf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexMono-Medium.otf",
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-SemiBold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "C:/Windows/Fonts/consolab.ttf",
    "C:/Windows/Fonts/CascadiaMono.ttf",
)
_MONO_REGULAR_CANDIDATES = (
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexMono-Regular.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexMono-Regular.otf",
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/CascadiaMono.ttf",
)
_SERIF_BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexSerif-Bold.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexSerif-Bold.otf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Georgia Bold.ttf",
    "C:/Windows/Fonts/georgiab.ttf",
    "C:/Windows/Fonts/timesbd.ttf",
)
_SERIF_REGULAR_CANDIDATES = (
    "/usr/share/fonts/truetype/ibm-plex/IBMPlexSerif-Regular.ttf",
    "/usr/share/fonts/opentype/ibm-plex/IBMPlexSerif-Regular.otf",
    "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "C:/Windows/Fonts/georgia.ttf",
    "C:/Windows/Fonts/times.ttf",
)

_MINUTES_RE = re.compile(r"~?\s*(\d+)\s*min\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class CoverInfo:
    issue_date: str
    title: str
    reading_minutes: int | None = None
    story_count: int = 0
    languages: tuple[str, ...] = ("en",)
    lead_headline: str = ""
    secondary_headlines: tuple[str, ...] = ()
    sections: tuple[tuple[str, int], ...] = ()


def _parse_iso_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def format_display_date(iso_date: str) -> str:
    parsed = _parse_iso_date(iso_date)
    if parsed is None:
        return iso_date
    return f"{parsed.day} {_MONTHS_FULL[parsed.month - 1]} {parsed.year}"


def _format_weekday(iso_date: str) -> str:
    parsed = _parse_iso_date(iso_date)
    if parsed is None:
        return "EDITION"
    return _WEEKDAYS_UPPER[parsed.weekday()]


def _day_of_year(iso_date: str) -> int | None:
    parsed = _parse_iso_date(iso_date)
    return parsed.timetuple().tm_yday if parsed is not None else None


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def extract_cover_info(
    epub_path: Path | None,
    *,
    issue_date: str,
    title: str,
    language: str = "en",
) -> CoverInfo:
    """Inspect an agu EPUB to pull real headlines, languages, and reading time."""
    base_lang = (language or "en").split("-", 1)[0].lower()
    if epub_path is None or not Path(epub_path).is_file():
        return CoverInfo(issue_date=issue_date, title=title, languages=(base_lang,))

    languages: list[str] = []
    reading_minutes: int | None = None
    headlines: list[str] = []
    sections: list[tuple[str, int]] = []

    try:
        with zipfile.ZipFile(epub_path) as archive:
            names = set(archive.namelist())

            if "EPUB/package.opf" in names:
                ns = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
                pkg = ET.fromstring(archive.read("EPUB/package.opf"))
                for elem in pkg.findall("opf:metadata/dc:language", namespaces=ns):
                    raw = (elem.text or "").strip().split("-", 1)[0].lower()
                    if re.fullmatch(r"[a-z]{2,3}", raw) and raw not in languages:
                        languages.append(raw)

            if "EPUB/title.xhtml" in names:
                title_root = ET.fromstring(archive.read("EPUB/title.xhtml"))
                all_text = " ".join(title_root.itertext())
                match = _MINUTES_RE.search(all_text)
                if match:
                    reading_minutes = max(1, int(match.group(1)))

            if "EPUB/contents.xhtml" in names:
                xhtml = {"x": "http://www.w3.org/1999/xhtml"}
                croot = ET.fromstring(archive.read("EPUB/contents.xhtml"))
                current_section = ""
                section_mins: dict[str, int] = {}
                for elem in croot.iter():
                    tag = elem.tag.rsplit("}", 1)[-1]
                    cls = elem.attrib.get("class", "")
                    if (tag == "h2" and "contents-section" in cls) or (tag in {"a", "span"} and "section-label" in cls):
                        current_section = _clean_text("".join(elem.itertext()))
                        if current_section and current_section not in section_mins:
                            section_mins[current_section] = 0
                    elif tag == "a" and "toc-link" in cls:
                        hl = _clean_text("".join(elem.itertext()))
                        if hl:
                            headlines.append(hl)
                    elif tag == "span" and "toc-meta" in cls and current_section:
                        meta_text = _clean_text("".join(elem.itertext()))
                        m = _MINUTES_RE.search(meta_text)
                        section_mins[current_section] = section_mins.get(current_section, 0) + (
                            int(m.group(1)) if m else 1
                        )
                sections = [(name, mins or 1) for name, mins in section_mins.items()]
            elif "EPUB/nav.xhtml" in names:
                nroot = ET.fromstring(archive.read("EPUB/nav.xhtml"))
                for elem in nroot.iter():
                    tag = elem.tag.rsplit("}", 1)[-1]
                    if tag == "a" and "section-label" not in elem.attrib.get("class", ""):
                        hl = _clean_text("".join(elem.itertext()))
                        if hl:
                            headlines.append(hl)
    except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError, ValueError):
        pass

    if not languages:
        languages = [base_lang]

    lead = headlines[0] if headlines else ""
    secondary = tuple(headlines[1:]) if len(headlines) > 1 else ()
    return CoverInfo(
        issue_date=issue_date,
        title=title,
        reading_minutes=reading_minutes,
        story_count=len(headlines),
        languages=tuple(languages),
        lead_headline=lead,
        secondary_headlines=secondary,
        sections=tuple(sections),
    )


def format_description(info: CoverInfo) -> str:
    """Build concise, informative Kobo book description metadata."""
    parts = [format_display_date(info.issue_date)]
    if info.reading_minutes:
        parts.append(f"~{info.reading_minutes} min")
    if info.story_count:
        noun = "story" if info.story_count == 1 else "stories"
        parts.append(f"{info.story_count} {noun}")
    if len(info.languages) > 1:
        parts.append(" / ".join(lang.upper() for lang in info.languages[:3]))
    header = " · ".join(parts)
    if info.lead_headline:
        return f"agu morning edition — {header}. Lead: {info.lead_headline}"
    return f"agu morning edition — {header}."


@lru_cache(maxsize=1)
def _load_prishtina_contours() -> tuple[tuple[bool, tuple[tuple[float, float], ...]], ...]:
    """Load bundled offline 15 m NASA SRTM full-city Prishtina contour polylines."""
    asset = resources.files("ereader_digest").joinpath("assets/prishtina_contours.json")
    payload = json.loads(asset.read_text(encoding="utf-8"))
    out: list[tuple[bool, tuple[tuple[float, float], ...]]] = []
    for group in payload.get("contours", ()):
        is_index = bool(group.get("index", False))
        for line in group.get("lines", ()):
            if len(line) >= 2:
                out.append((is_index, tuple((float(pt[0]), float(pt[1])) for pt in line)))
    return tuple(out)


def _chaikin_smooth(pts: tuple[tuple[float, float], ...]) -> tuple[tuple[float, float], ...]:
    """One gentle Chaikin corner-cutting pass to soften 30 m SRTM grid staircases."""
    if len(pts) < 3:
        return pts
    closed = abs(pts[0][0] - pts[-1][0]) < 1e-6 and abs(pts[0][1] - pts[-1][1]) < 1e-6
    out: list[tuple[float, float]] = [] if closed else [pts[0]]
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        out.append((0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1))
        out.append((0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1))
    out.append(out[0] if closed else pts[-1])
    return tuple(out)


@lru_cache(maxsize=1)
def _load_smoothed_prishtina_contours() -> tuple[tuple[bool, tuple[tuple[float, float], ...]], ...]:
    return tuple((is_index, _chaikin_smooth(pts)) for is_index, pts in _load_prishtina_contours())


@lru_cache(maxsize=16)
def _find_font_path(candidates: tuple[str, ...]) -> str | None:
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


@lru_cache(maxsize=128)
def _load_font(candidates: tuple[str, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    px = max(8, int(size))
    path = _find_font_path(candidates)
    if path is not None:
        try:
            return ImageFont.truetype(path, px)
        except OSError:
            pass
    return ImageFont.load_default()


def _text_width(font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str, tracking: float = 0.0) -> float:
    if not text:
        return 0.0
    if tracking == 0.0:
        return float(font.getlength(text))
    total = sum(float(font.getlength(ch)) for ch in text)
    return total + tracking * max(0, len(text) - 1)


def _draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: int,
    *,
    tracking: float = 0.0,
    anchor_right: bool = False,
) -> float:
    x, y = xy
    width = _text_width(font, text, tracking)
    if anchor_right:
        x -= width
    if tracking == 0.0:
        draw.text((x, y), text, fill=fill, font=font)
        return width
    cursor = x
    for ch in text:
        draw.text((cursor, y), ch, fill=fill, font=font)
        cursor += float(font.getlength(ch)) + tracking
    return width


def _wrap_lines(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: float,
    max_lines: int,
) -> list[str]:
    clean = _clean_text(text)
    if not clean or max_lines <= 0:
        return []
    words = clean.split(" ")
    lines: list[str] = []
    current = ""
    idx = 0
    while idx < len(words):
        word = words[idx]
        candidate = word if not current else f"{current} {word}"
        if font.getlength(candidate) <= max_width:
            current = candidate
            idx += 1
            continue
        if not current:
            # Single long token: truncate cleanly
            trimmed = word
            while len(trimmed) > 1 and font.getlength(trimmed + "…") > max_width:
                trimmed = trimmed[:-1]
            lines.append(trimmed + "…")
            idx += 1
        else:
            lines.append(current)
            current = ""
        if len(lines) == max_lines:
            # Ellipsize last line if unread words remain
            if idx < len(words):
                last = lines[-1].rstrip(" .,;:-·")
                while len(last) > 1 and font.getlength(last + "…") > max_width:
                    last = last[:-1].rstrip(" .,;:-·")
                lines[-1] = last + "…"
            return lines
    if current and len(lines) < max_lines:
        lines.append(current)
    return lines


def _is_truetype(font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> bool:
    return isinstance(font, ImageFont.FreeTypeFont)


def _baseline_text_width(
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str, tracking: float = 0.0
) -> float:
    if not text:
        return 0.0
    return float(font.getlength(text)) + tracking * max(0, len(text) - 1)


def _draw_baseline_text(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: int,
    *,
    tracking: float = 0.0,
    align: str = "l",
) -> float:
    """Draw text on baseline y (with graceful fallback for bitmap default fonts)."""
    width = _baseline_text_width(font, text, tracking)
    if align == "m":
        x -= width / 2.0
    elif align == "r":
        x -= width
    use_anchor = _is_truetype(font)
    if not use_anchor:
        bbox = font.getbbox(text or "A")
        top_y = y - (bbox[3] - bbox[1])
        draw.text((x, top_y), text, font=font, fill=fill)
        return width
    if tracking == 0.0:
        draw.text((x, y), text, font=font, fill=fill, anchor="ls")
        return width
    for idx, ch in enumerate(text):
        ox = float(font.getlength(text[:idx])) + idx * tracking
        draw.text((x + ox, y), ch, font=font, fill=fill, anchor="ls")
    return width


def _ink_box(
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont, text: str, tracking: float = 0.0
) -> tuple[float, float, float, float]:
    if not _is_truetype(font):
        b = font.getbbox(text or "A")
        h = float(b[3] - b[1])
        return (0.0, -h, float(b[2] - b[0]), 0.0)
    if tracking == 0.0:
        b = font.getbbox(text or "A", anchor="ls")
        return (float(b[0]), float(b[1]), float(b[2]), float(b[3]))
    x0 = y0 = 1e9
    x1 = y1 = -1e9
    for idx, ch in enumerate(text):
        ox = float(font.getlength(text[:idx])) + idx * tracking
        b = font.getbbox(ch, anchor="ls")
        x0 = min(x0, ox + b[0])
        y0 = min(y0, float(b[1]))
        x1 = max(x1, ox + b[2])
        y1 = max(y1, float(b[3]))
    return (x0, y0, x1, y1)


def _cap_height(font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> float:
    if _is_truetype(font):
        return float(-font.getbbox("H", anchor="ls")[1])
    b = font.getbbox("H")
    return float(max(6, b[3] - b[1]))


def _balanced_wrap(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: float,
    max_lines: int,
) -> list[str]:
    base = _wrap_lines(text, font, max_width, max_lines)
    if not base or any(line.endswith("…") for line in base):
        return base
    target_lines = len(base)
    lo, hi = max_width * 0.4, max_width
    best = base
    for _ in range(16):
        mid = (lo + hi) / 2.0
        trial = _wrap_lines(text, font, mid, max_lines)
        if len(trial) == target_lines and not any(line.endswith("…") for line in trial):
            best, hi = trial, mid
        else:
            lo = mid
    return best


def _balanced_section_lines(
    sections: list[str],
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: float,
    max_lines: int = 2,
) -> list[str]:
    if not sections:
        return []

    def _greedy(limit: float) -> list[str]:
        out: list[str] = []
        cur = ""
        for item in sections:
            cand = item if not cur else f"{cur} · {item}"
            if cur and font.getlength(cand) > limit:
                out.append(cur)
                cur = item
            else:
                cur = cand
        if cur:
            out.append(cur)
        return out

    base = _greedy(max_width)
    if len(base) > max_lines:
        return base[:max_lines]
    best, lo, hi = base, max_width * 0.4, max_width
    for _ in range(16):
        mid = (lo + hi) / 2.0
        trial = _greedy(mid)
        if len(trial) == len(base) and all(font.getlength(line) <= max_width for line in trial):
            best, hi = trial, mid
        else:
            lo = mid
    return best


def _hrule(draw: ImageDraw.ImageDraw, x0: float, y: float, x1: float, width: int, fill: int) -> None:
    top = round(y - width / 2.0)
    draw.rectangle([round(x0), top, round(x1) - 1, top + max(1, width) - 1], fill=fill)


def _vrule(draw: ImageDraw.ImageDraw, x: float, y0: float, y1: float, width: int, fill: int) -> None:
    left = round(x - width / 2.0)
    draw.rectangle([left, round(y0), left + max(1, width) - 1, round(y1)], fill=fill)


def _render_aperture(info: CoverInfo, w: int, h: int) -> Image.Image:
    """Swiss poster front-page + matte Prishtina topography + balanced white obi band.

    Zero gradients, single unified grotesque family, no rotated date, crisp on 16-level e-ink.
    """
    ink = 0
    paper = 255
    # True E-Ink Level 0 matte black: immune to 4-bit truncation cliffs (0..15 -> L0),
    # cannot undershoot below zero, and renders with zero dither speckles.
    field = 0
    u = min(float(w), float(h) * 0.75)
    small = u < 520.0
    # Align the dark->white obi seam to an 8 px JPEG MCU block boundary so lossy sync
    # thumbnails never ring across the horizon.
    hy = max(8, min(h - 24, round(h * 0.705 / 8.0) * 8))
    pad = max(8, round(w * 0.07))

    canvas = Image.new("L", (w, h), paper)

    # 1. Flat matte upper field + full 15 m Prishtina relief with pronounced 75 m index ridges.
    # Use 4x supersampling + exact BOX area averaging (strictly non-negative kernel, zero
    # Lanczos ringing halos) and exact Carta 16-level gray targets (0 / 51 / 119 / 255).
    ss = 4
    fl = Image.new("L", (w * ss, hy * ss), field)
    fd = ImageDraw.Draw(fl)
    side = max(float(w), float(hy)) * 1.10 * ss
    ox = (w * ss - side) / 2.0
    oy = (hy * ss - side) / 2.0 + hy * ss * 0.04
    if small:
        maj_w = max(4, round(u * 0.0022 * 2.0 * ss))
        min_w = max(2, round(u * 0.0011 * 1.6 * ss))
        maj_fill = 96
        min_fill = 44
    else:
        maj_w = max(4, round(u * 0.0023 * ss))
        min_w = max(4, round(u * 0.0014 * ss))
        maj_fill = 119
        min_fill = 51
    contours = _load_smoothed_prishtina_contours()
    for is_index, pts in contours:
        if is_index:
            continue
        fd.line(
            [(ox + px * side, oy + py * side) for px, py in pts],
            fill=min_fill,
            width=min_w,
            joint="curve",
        )
    for is_index, pts in contours:
        if not is_index:
            continue
        fd.line(
            [(ox + px * side, oy + py * side) for px, py in pts],
            fill=maj_fill,
            width=maj_w,
            joint="curve",
        )
    canvas.paste(fl.resize((w, hy), Image.Resampling.BOX), (0, 0))
    draw = ImageDraw.Draw(canvas)

    # 2. Full-width oversized 'agu' poster wordmark at top of matte field
    target_w = max(24.0, float(w - 2 * pad))
    word_size = max(16.0, u * 0.50)
    word_font = _load_font(_SANS_DISPLAY_BOLD_CANDIDATES, round(word_size))
    word_track = -word_size * 0.045
    if _is_truetype(word_font):
        for _ in range(3):
            word_font = _load_font(_SANS_DISPLAY_BOLD_CANDIDATES, round(word_size))
            word_track = -word_size * 0.045
            box = _ink_box(word_font, "agu", word_track)
            span = max(1.0, box[2] - box[0])
            word_size *= target_w / span
        word_font = _load_font(_SANS_DISPLAY_BOLD_CANDIDATES, round(word_size))
        word_track = -word_size * 0.045
    box = _ink_box(word_font, "agu", word_track)
    word_base = h * 0.055 - box[1]
    _draw_baseline_text(draw, pad - box[0], word_base, "agu", word_font, paper, tracking=word_track)

    # 3. 'Morning Edition' + '—— No. XXX ——' optically centered in the space between agu and obi
    # Weight flat 'a'/'u' baseline (65%) and 'g' descender (35%) so the text sits at true
    # optical center instead of feeling pulled down by the lone descender.
    agu_optical_bottom = word_base + box[3] * 0.35
    mf = _load_font(_SANS_MEDIUM_CANDIDATES, max(9, round(u * 0.034)))
    mf_size = float(getattr(mf, "size", max(9, round(u * 0.034))))
    mf_cap = _cap_height(mf)
    space_center = (agu_optical_bottom + float(hy)) / 2.0

    doy = _day_of_year(info.issue_date)
    issue_label = f"No. {doy:03d}" if doy is not None else ""
    if not small and issue_label:
        sub_gap = u * 0.058
        # Total lockup height runs from (mark_base - mf_cap) to (mark_base + sub_gap)
        mark_base = space_center + (mf_cap - sub_gap) / 2.0
        _draw_baseline_text(
            draw, w / 2.0, mark_base, "Morning Edition", mf, paper, tracking=mf_size * 0.03, align="m"
        )
        sub_f = _load_font(_SANS_REGULAR_CANDIDATES, max(8, round(u * 0.0235)))
        sub_y = mark_base + sub_gap
        sub_w = _baseline_text_width(sub_f, issue_label)
        _draw_baseline_text(draw, w / 2.0, sub_y, issue_label, sub_f, paper, align="m")
        ry = sub_y - _cap_height(sub_f) * 0.42
        rule_len = u * 0.062
        rule_w = max(1, round(u * 0.0019))
        gap = u * 0.022
        _hrule(draw, w / 2.0 - sub_w / 2.0 - gap - rule_len, ry, w / 2.0 - sub_w / 2.0 - gap, rule_w, paper)
        _hrule(draw, w / 2.0 + sub_w / 2.0 + gap, ry, w / 2.0 + sub_w / 2.0 + gap + rule_len, rule_w, paper)
    else:
        mark_base = space_center + mf_cap / 2.0
        _draw_baseline_text(
            draw, w / 2.0, mark_base, "Morning Edition", mf, paper, tracking=mf_size * 0.03, align="m"
        )

    # 4. Crisp pure-white obi band: left headline/sections/meta + vertical rule + upright date column
    parsed_date = _parse_iso_date(info.issue_date)
    day_num = f"{parsed_date.day:02d}" if parsed_date else "—"
    month_full = _MONTHS_FULL[parsed_date.month - 1] if parsed_date else ""
    month_short = _MONTHS_SHORT[parsed_date.month - 1].title() if parsed_date else ""
    year_str = str(parsed_date.year) if parsed_date else ""
    weekday_str = _WEEKDAYS_UPPER[parsed_date.weekday()].title() if parsed_date else ""

    top = float(hy) + h * (0.052 if not small else 0.045)
    bottom = float(h) - h * (0.050 if not small else 0.045)
    rx = float(w - pad)

    num_f = _load_font(_SANS_DISPLAY_BOLD_CANDIDATES, max(14, round(u * (0.150 if not small else 0.20))))
    mon_f = _load_font(
        _SANS_BOLD_CANDIDATES if small else _SANS_MEDIUM_CANDIDATES,
        max(8, round(u * (0.068 if small else 0.032))),
    )
    yr_f = _load_font(_SANS_REGULAR_CANDIDATES, max(8, round(u * 0.0245)))
    nb = _ink_box(num_f, day_num)
    lead_text = info.lead_headline or format_display_date(info.issue_date)

    if small:
        right_w = max(nb[2] - nb[0], _baseline_text_width(mon_f, month_short))
        col_x = rx - right_w
        _draw_baseline_text(draw, col_x - nb[0], top - nb[1], day_num, num_f, ink)
        if month_short:
            _draw_baseline_text(draw, col_x, bottom, month_short, mon_f, ink)
        div_x = col_x - u * 0.048
        _vrule(draw, div_x, top, bottom, max(1, round(u * 0.004)), ink)

        left_w = max(24.0, div_x - u * 0.048 - pad)
        sm_meta_f = _load_font(_SANS_MEDIUM_CANDIDATES, max(8, round(u * 0.040)))
        sm_meta_parts: list[str] = []
        if info.reading_minutes:
            sm_meta_parts.append(f"~{info.reading_minutes} min")
        if info.story_count and w >= 220:
            noun = "story" if info.story_count == 1 else "stories"
            sm_meta_parts.append(f"{info.story_count} {noun}")
        elif info.languages and w >= 220:
            sm_meta_parts.append(" · ".join(lang.upper() for lang in info.languages[:2]))
        sm_meta = " · ".join(sm_meta_parts)
        if sm_meta and _baseline_text_width(sm_meta_f, sm_meta) > left_w and info.reading_minutes:
            sm_meta = f"~{info.reading_minutes} min"

        meta_top = bottom - _cap_height(sm_meta_f) if sm_meta else bottom
        hf = _load_font(_SANS_BOLD_CANDIDATES, max(8, round(u * 0.056)))
        hf_size = float(getattr(hf, "size", max(8, round(u * 0.056))))
        line_step = hf_size * 1.15
        lines: list[str] = []
        for hl_scale in (0.056, 0.052, 0.048):
            cand_f = _load_font(_SANS_BOLD_CANDIDATES, max(8, round(u * hl_scale)))
            cand_sz = float(getattr(cand_f, "size", max(8, round(u * hl_scale))))
            cand_step = cand_sz * 1.15
            avail_h = (meta_top - top - cand_sz * 0.45) if sm_meta else (bottom - top)
            max_hl_lines = max(1, min(3, int((avail_h - _cap_height(cand_f)) // cand_step) + 1))
            cand_lines = _wrap_lines(lead_text, cand_f, left_w, max_hl_lines)
            hf, hf_size, line_step, lines = cand_f, cand_sz, cand_step, cand_lines
            if cand_lines and not cand_lines[-1].endswith("…"):
                break

        y = top + _cap_height(hf)
        for line in lines:
            if y > (meta_top - 2 if sm_meta else bottom + 2):
                break
            _draw_baseline_text(draw, float(pad), y, line, hf, ink, tracking=-hf_size * 0.01)
            y += line_step
        if sm_meta:
            _draw_baseline_text(draw, float(pad), bottom, sm_meta, sm_meta_f, ink)
        return canvas

    # Full-size upright date block on the right
    col_w = max(
        nb[2] - nb[0],
        _baseline_text_width(mon_f, month_full),
        _baseline_text_width(yr_f, weekday_str),
    )
    col_x = rx - col_w
    _draw_baseline_text(draw, col_x - nb[0], top - nb[1], day_num, num_f, ink)
    mon_size = float(getattr(mon_f, "size", max(8, round(u * 0.032))))
    y = top + (nb[3] - nb[1]) + u * 0.040 + _cap_height(mon_f)
    if month_full:
        _draw_baseline_text(draw, col_x, y, month_full, mon_f, ink)
        y += mon_size * 1.30
    if year_str:
        _draw_baseline_text(draw, col_x, y, year_str, yr_f, ink)
    if weekday_str:
        _draw_baseline_text(draw, col_x, bottom, weekday_str, yr_f, ink)

    div_x = col_x - u * 0.045
    _vrule(draw, div_x, top, bottom, max(1, round(u * 0.0019)), ink)

    # Full-size left editorial column: headline + sections + bottom facts
    left_w = max(60.0, div_x - u * 0.045 - pad)
    hf = _load_font(_SANS_BOLD_CANDIDATES, max(10, round(u * 0.0375)))
    hf_size = float(getattr(hf, "size", max(10, round(u * 0.0375))))
    y = top + _cap_height(hf)
    for line in _balanced_wrap(lead_text, hf, left_w, 3):
        _draw_baseline_text(draw, float(pad), y, line, hf, ink, tracking=-hf_size * 0.01)
        y += hf_size * 1.16

    meta_f = _load_font(_SANS_MEDIUM_CANDIDATES, max(8, round(u * 0.0245)))

    meta_parts: list[str] = []
    if info.reading_minutes:
        meta_parts.append(f"~{info.reading_minutes} min")
    if info.story_count:
        noun = "story" if info.story_count == 1 else "stories"
        meta_parts.append(f"{info.story_count} {noun}")
    if info.languages:
        meta_parts.append(" · ".join(lang.upper() for lang in info.languages[:3]))
    meta_line = "  ·  ".join(meta_parts)
    if meta_line:
        _draw_baseline_text(draw, float(pad), bottom, meta_line, meta_f, ink)

    sec_names = [name for name, _ in info.sections[:7]]
    if sec_names:
        sf = _load_font(_SANS_REGULAR_CANDIDATES, max(8, round(u * 0.0245)))
        sf_size = float(getattr(sf, "size", max(8, round(u * 0.0245))))
        sec_lines: list[str] = []
        for scale in (0.0245, 0.0225, 0.0205):
            sf = _load_font(_SANS_REGULAR_CANDIDATES, max(8, round(u * scale)))
            sf_size = float(getattr(sf, "size", max(8, round(u * scale))))
            trial = _balanced_section_lines(sec_names, sf, left_w, 2)
            joined_count = sum(line.count(" · ") + 1 for line in trial)
            sec_lines = trial
            if joined_count >= len(sec_names):
                break
        lh = sf_size * 1.45
        if sec_lines:
            sy = bottom - lh * (len(sec_lines) + (0.6 if meta_line else -0.4))
            if sy > y + sf_size * 0.4:
                for line in sec_lines:
                    _draw_baseline_text(draw, float(pad), sy, line, sf, ink)
                    sy += lh

    return canvas


def _render_broadsheet(info: CoverInfo, w: int, h: int) -> Image.Image:
    """Render serif + 1-bit dithered newsprint toner fallback (Pin 2 / Pin 6 balance)."""
    u = min(float(w), float(h) * 0.75)
    canvas = Image.new("L", (w, h), 248)

    pad_x = max(8, round(w * 0.056))
    pad_y = max(8, round(h * 0.045))
    right_col_w = round(w * 0.29)
    split_x = w - pad_x - right_col_w
    left_w = split_x - pad_x - max(8, round(w * 0.036))

    # 1. Tactile 1-bit Floyd-Steinberg newsprint toner mist in lower-middle left field
    # Render at coarse newsprint dot pitch (target ~2px toner dots at 300 PPI) so it stays
    # visibly printed and tactile on high-DPI e-ink instead of blending into flat gray.
    mist_x0 = pad_x
    mist_x1 = max(mist_x0 + 16, split_x - max(8, round(w * 0.036)))
    mist_y0 = round(h * 0.36)
    mist_y1 = round(h * 0.78)
    mw = mist_x1 - mist_x0
    mh = max(8, mist_y1 - mist_y0)
    dot_scale = max(1, round(u / 320.0))
    dw = max(8, mw // dot_scale)
    dh = max(8, mh // dot_scale)

    ramp = bytearray(dh)
    for y in range(dh):
        t = y / float(max(1, dh - 1))
        density = min(0.84, (t ** 2.6) * 0.82)
        ramp[y] = max(20, min(255, int(round(255 - density * 231))))
    mist = Image.frombytes("L", (1, dh), bytes(ramp)).resize((dw, dh), Image.Resampling.NEAREST)
    dithered_1bit = mist.convert("1", dither=Image.Dither.FLOYDSTEINBERG).convert("L")
    toner = dithered_1bit.point(lambda v: 24 if v < 128 else 248)
    if dot_scale > 1:
        toner = toner.resize((mw, mh), Image.Resampling.NEAREST)
    canvas.paste(toner, (mist_x0, mist_y0))

    draw = ImageDraw.Draw(canvas)
    hair = max(1, round(u * 0.0028))

    # 2. Double-ruled serif daisen title cartouche (Pin 2 / Pin 6)
    box_w = max(60, min(left_w, round(w * 0.42)))
    box_h = max(46, round(h * 0.21))
    bx0, by0 = pad_x, pad_y
    bx1, by1 = bx0 + box_w, by0 + box_h
    draw.rectangle([bx0, by0, bx1, by1], fill=252, outline=20, width=max(1, round(u * 0.0045)))
    inset = max(3, round(u * 0.013))
    draw.rectangle([bx0 + inset, by0 + inset, bx1 - inset, by1 - inset], outline=96, width=hair)

    word_size = max(18, round(u * 0.145))
    serif_bold = _load_font(_SERIF_BOLD_CANDIDATES, word_size)
    sub_size = max(7, round(u * 0.028))
    mono_reg = _load_font(_MONO_REGULAR_CANDIDATES, sub_size)

    inner_x = bx0 + inset + max(6, round(u * 0.032))
    inner_y = by0 + inset + max(5, round(u * 0.028))
    draw.text((inner_x, inner_y), "agu", fill=18, font=serif_bold)
    rule_y = by1 - inset - max(14, round(sub_size * 2.15))
    draw.line([inner_x, rule_y, bx1 - inset - max(6, round(u * 0.032)), rule_y], fill=135, width=hair)
    _draw_tracked_text(draw, (inner_x, rule_y + max(3, round(sub_size * 0.48))), "MORNING ED.", mono_reg, 72, tracking=sub_size * 0.08)

    # 3. Bottom-left date & edition meta
    foot_y = round(h * 0.835)
    draw.line([pad_x, foot_y, mist_x1, foot_y], fill=24, width=max(1, round(u * 0.0035)))
    day_size = max(10, round(u * 0.052))
    serif_day = _load_font(_SERIF_BOLD_CANDIDATES, day_size)
    draw.text((pad_x, foot_y + max(6, round(u * 0.025))), format_display_date(info.issue_date), fill=18, font=serif_day)

    meta_parts = [_format_weekday(info.issue_date)]
    if info.reading_minutes:
        meta_parts.append(f"~{info.reading_minutes} MIN")
    if len(info.languages) > 1:
        meta_parts.append(" / ".join(lang.upper() for lang in info.languages[:2]))
    meta_size = max(7, round(u * 0.026))
    mono_meta = _load_font(_MONO_REGULAR_CANDIDATES, meta_size)
    _draw_tracked_text(
        draw,
        (pad_x, foot_y + max(6, round(u * 0.025)) + round(day_size * 1.45)),
        " · ".join(meta_parts),
        mono_meta,
        74,
        tracking=meta_size * 0.07,
    )

    # 4. Calibrated right-hand index column (Pin 2 asymmetric balance)
    draw.line([split_x, pad_y, split_x, h - pad_y], fill=40, width=hair)
    rx = split_x + max(7, round(w * 0.03))
    r_max_w = max(28.0, float(w - pad_x - rx))
    _draw_tracked_text(draw, (rx, pad_y), f"INDEX · {info.story_count:02d}", mono_meta, 86, tracking=meta_size * 0.08)
    top_sep_y = pad_y + round(meta_size * 1.9)
    draw.line([rx, top_sep_y, w - pad_x, top_sep_y], fill=150, width=hair)

    items = list(info.sections[:5])
    if not items and info.lead_headline:
        items = [("Morning", info.reading_minutes or 10)]
    sec_font = _load_font(_SANS_BOLD_CANDIDATES, max(8, round(u * 0.031)))
    num_font = _load_font(_MONO_REGULAR_CANDIDATES, max(7, round(u * 0.024)))
    if items:
        avail_top = top_sep_y + round(h * 0.06)
        avail_bot = h - pad_y - round(meta_size * 2.5)
        step = max(round(u * 0.085), (avail_bot - avail_top) // max(1, len(items)))
        iy = avail_top + max(0, (avail_bot - avail_top - step * len(items)) // 2)
        for idx, (sec_name, mins) in enumerate(items, start=1):
            _draw_tracked_text(draw, (rx, iy), f"{idx:02d} · {mins}M", num_font, 102, tracking=0.5)
            short_sec = _wrap_lines(sec_name, sec_font, r_max_w, 1)
            if short_sec:
                draw.text((rx, iy + round(meta_size * 1.3)), short_sec[0], fill=20, font=sec_font)
            iy += step

    bot_sep_y = h - pad_y - round(meta_size * 2.0)
    draw.line([rx, bot_sep_y, w - pad_x, bot_sep_y], fill=150, width=hair)
    doy = _day_of_year(info.issue_date)
    issue_tag = f"NO. {doy:03d}" if doy is not None else "AGU"
    _draw_tracked_text(draw, (rx, bot_sep_y + max(4, round(meta_size * 0.55))), issue_tag, mono_meta, 56, tracking=meta_size * 0.08)

    return canvas


def _render_cover_image(
    info: CoverInfo,
    width: int,
    height: int,
    *,
    style: str = "aperture",
) -> Image.Image:
    w = max(80, min(1600, int(width)))
    h = max(100, min(2000, int(height)))
    chosen = (style or "aperture").strip().lower()
    if chosen not in COVER_STYLES:
        chosen = "aperture"
    # Automatic serif broadsheet fallback if no TrueType sans-serif font exists
    if chosen == "aperture" and _find_font_path(_SANS_BOLD_CANDIDATES) is None and _find_font_path(_SERIF_BOLD_CANDIDATES) is not None:
        chosen = "broadsheet"

    if chosen == "broadsheet":
        return _render_broadsheet(info, w, h).convert("L")
    return _render_aperture(info, w, h).convert("L")


def render_cover_png(
    info: CoverInfo,
    width: int,
    height: int,
    *,
    style: str = "aperture",
) -> bytes:
    """Render a lossless 300 PPI monochrome e-ink edition cover as PNG bytes (for EPUB)."""
    image = _render_cover_image(info, width, height, style=style)
    buffer = BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def render_cover_jpeg(
    info: CoverInfo,
    width: int,
    height: int,
    *,
    style: str = "aperture",
) -> bytes:
    """Render a high-quality 300 PPI monochrome e-ink edition cover as JPEG bytes (for Kobo Sync)."""
    image = _render_cover_image(info, width, height, style=style)
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=95, optimize=True)
    return buffer.getvalue()
