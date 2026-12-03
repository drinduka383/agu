"""Editorial e-ink cover generation for agu (Kobo Sync & preview).

Primary style (``aperture``):
    Pre-dawn pure monochrome black -> strict white gradient dissolving into an
    unruled pure white Japanese paper *obi* band, overlaid edge-to-edge with
    strictly white 15 m NASA SRTM topographic contours of the full Prishtina
    urban basin (Dragodan, Center, Dardania, Veternik, Bregu i Diellit, Gërmia).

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
from pathlib import Path
import re
from xml.etree import ElementTree as ET
import zipfile

from PIL import Image, ImageChops, ImageDraw, ImageFont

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

# Cross-platform font search paths prioritizing Swiss neo-grotesque, crisp
# monospace, and editorial serif typefaces on Raspberry Pi / Debian, Ubuntu,
# macOS, and Windows.
_SANS_BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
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
_SANS_REGULAR_CANDIDATES = (
    "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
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


def _format_vertical_date(iso_date: str) -> str:
    parsed = _parse_iso_date(iso_date)
    if parsed is None:
        return iso_date.upper()
    return f"{parsed.day:02d} {_MONTHS_SHORT[parsed.month - 1]} {parsed.year}"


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


@lru_cache(maxsize=1)
def _carta_16_palette() -> Image.Image:
    """16-level pure monochrome palette matching Kobo Carta 1300 grayscale steps."""
    pal_img = Image.new("P", (1, 1))
    palette: list[int] = []
    for i in range(16):
        v = i * 17  # 0, 17, 34, ..., 255
        palette.extend((v, v, v))
    palette.extend([255, 255, 255] * (256 - 16))
    pal_img.putpalette(palette)
    return pal_img


@lru_cache(maxsize=4)
def _grain_tile(size: int = 256, amplitude: int = 4) -> Image.Image:
    """Deterministic lightweight organic grain tile centered around 128."""
    # Simple LCG for zero-dependency reproducibility
    state = 0x5A17C0DE
    buf = bytearray(size * size)
    span = amplitude * 2 + 1
    for i in range(size * size):
        state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
        buf[i] = 128 - amplitude + ((state >> 24) % span)
    return Image.frombytes("L", (size, size), bytes(buf))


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


def _render_vertical_label(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: int,
    *,
    tracking: float = 0.0,
) -> Image.Image:
    """Render crisp text rotated 90° clockwise (CSS writing-mode: vertical-rl)."""
    w = max(8, int(round(_text_width(font, text, tracking))) + 6)
    bbox = font.getbbox(text or "A")
    h = max(8, int(bbox[3] - bbox[1]) + 6)
    strip = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(strip)
    _draw_tracked_text(draw, (3, 3 - bbox[1]), text, font, fill, tracking=tracking)
    return strip.rotate(-90, expand=True)


def _render_aperture(info: CoverInfo, w: int, h: int) -> Image.Image:
    """Render Winner A1: fine 10m strictly-white Prishtina contours + pure white obi."""
    hy = max(1, min(h - 20, round(h * 0.725)))
    u = min(float(w), float(h) * 0.75)

    # 1. Pure monochrome black (8) -> strict white (255) low-horizon bloom (pow 3.2)
    black = 8.0
    white = 255.0
    col_vals = bytearray(hy)
    for y in range(hy):
        t = (y / float(hy)) ** 3.2
        col_vals[y] = max(0, min(255, int(round(black + (white - black) * t))))
    sky = Image.frombytes("L", (1, hy), bytes(col_vals)).resize((w, hy), Image.Resampling.NEAREST)

    # Subtle organic grain only in mid-gradient transition (prevents flat bands on 16-level e-ink)
    grain = _grain_tile(256, 4)
    tiled_grain = Image.new("L", (w, hy), 128)
    for gy in range(0, hy, 256):
        for gx in range(0, w, 256):
            tiled_grain.paste(grain, (gx, gy))
    # Only apply grain softly inside the middle sky region
    sky = ImageChops.add(sky, tiled_grain, scale=1.0, offset=-128)

    # 2. Strictly white (#ffffff) 10m Prishtina-Gërmia elevation contours (unmasked full sky!)
    # Draw at 2x supersampling for razor-sharp anti-aliased hairline curves.
    ss = 2 if w <= 900 else 2
    mw_s, mh_s = w * ss, hy * ss
    mask_hi = Image.new("L", (mw_s, mh_s), 0)
    mdraw = ImageDraw.Draw(mask_hi)

    map_x0 = -0.06 * w * ss
    map_w = 1.12 * w * ss
    map_y0 = -0.02 * h * ss
    map_h = 0.78 * h * ss

    # Resolution-adaptive strictly white contour visibility:
    # Small My Books list thumbnails (e.g. 149x198) need brighter, crisper white
    # strokes so Prishtina's ridges remain unmistakable on 16-level e-ink;
    # large sleep-screen covers keep refined architectural hairlines.
    small_t = max(0.0, min(1.0, (640.0 - float(w)) / 380.0))
    index_w = max(2 if w <= 360 else 1, round(u * (0.0036 + 0.0018 * small_t) * ss))
    minor_w = max(1, round(u * (0.0020 + 0.0008 * small_t) * ss))
    index_val = round(148 + 62 * small_t)  # 58% large -> 82% small list thumbnail
    minor_val = round(68 + 28 * small_t)   # 27% large -> 38% small list thumbnail

    for is_index, pts in _load_prishtina_contours():
        coords = [(map_x0 + px * map_w, map_y0 + py * map_h) for px, py in pts]
        mdraw.line(
            coords,
            fill=index_val if is_index else minor_val,
            width=index_w if is_index else minor_w,
            joint="curve",
        )

    mask = mask_hi.resize((w, hy), Image.Resampling.LANCZOS)
    pure_white = Image.new("L", (w, hy), 255)
    sky = Image.composite(pure_white, sky, mask)

    # 3. C-speed Floyd-Steinberg 16-level Carta 1300 monochrome dithering on sky
    sky = sky.convert("RGB").quantize(
        palette=_carta_16_palette(),
        dither=Image.Dither.FLOYDSTEINBERG,
    ).convert("L")

    # 4. Assemble full cover with STRICTLY WHITE (#ffffff) obi band below hy
    canvas = Image.new("L", (w, h), 255)
    canvas.paste(sky, (0, 0))
    draw = ImageDraw.Draw(canvas)

    # 5. Upper typography (pure #ffffff, zero mask boxes)
    pad_x = max(8, round(w * 0.072))
    pad_top = max(8, round(h * 0.048))

    meta_size = max(8, round(u * 0.0265))
    mono_bold = _load_font(_MONO_BOLD_CANDIDATES, meta_size)
    meta_track = meta_size * 0.11

    right_parts: list[str] = []
    if info.reading_minutes:
        right_parts.append(f"~{info.reading_minutes} MIN")
    if len(info.languages) > 1:
        right_parts.append(" / ".join(lang.upper() for lang in info.languages[:2]))
    elif info.story_count:
        right_parts.append(f"{info.story_count:02d}")
    right_meta = " · ".join(right_parts)

    avail_top_w = float(w - 2 * pad_x)
    left_label = "MORNING EDITION"
    left_w = _text_width(mono_bold, left_label, meta_track)
    right_w = _text_width(mono_bold, right_meta, meta_track) if right_meta else 0.0
    min_gap = max(6.0, meta_size * 0.9)
    if right_meta and left_w + right_w + min_gap > avail_top_w:
        # Compact cleanly on very small Kobo list-view thumbnails (e.g. 149x198)
        right_meta = f"~{info.reading_minutes}M" if info.reading_minutes else ""
        right_w = _text_width(mono_bold, right_meta, meta_track) if right_meta else 0.0
        if left_w + right_w + min_gap > avail_top_w:
            left_label = "EDITION"
            left_w = _text_width(mono_bold, left_label, meta_track)
        if left_w + right_w + min_gap > avail_top_w:
            right_meta = ""

    _draw_tracked_text(draw, (pad_x, pad_top), left_label, mono_bold, 255, tracking=meta_track)
    if right_meta:
        _draw_tracked_text(
            draw,
            (w - pad_x, pad_top),
            right_meta,
            mono_bold,
            255,
            tracking=meta_track,
            anchor_right=True,
        )

    # Bold Swiss grotesque wordmark 'agu' with tight optical tracking
    word_size = max(24, round(u * 0.215))
    sans_bold_word = _load_font(_SANS_BOLD_CANDIDATES, word_size)
    word_y = pad_top + round(meta_size * 1.95)
    word_track = -word_size * 0.042
    _draw_tracked_text(draw, (pad_x - round(word_size * 0.03), word_y), "agu", sans_bold_word, 255, tracking=word_track)

    # 6. Strict pure white (#ffffff) rule-free Japanese obi band (Pin 1/8 dual-axis)
    obi_h = h - hy
    obi_pad_x = pad_x
    obi_pad_r = max(6, round(w * 0.052))

    # Right-edge rotated vertical date (02 DEC 2026)
    v_size = max(8, round(u * 0.0265))
    mono_reg = _load_font(_MONO_REGULAR_CANDIDATES, v_size)
    v_label = _render_vertical_label(
        _format_vertical_date(info.issue_date),
        mono_reg,
        34,
        tracking=v_size * 0.13,
    )
    vx = w - obi_pad_r - v_label.width
    vy = hy + max(4, (obi_h - v_label.height) // 2)
    # Keep rotated date cleanly inside obi
    if v_label.height <= obi_h - 6:
        canvas.paste(v_label, (vx, vy))
        text_right_edge = vx - max(8, round(w * 0.042))
    else:
        text_right_edge = w - obi_pad_x

    max_text_w = max(40.0, float(text_right_edge - obi_pad_x))

    lead_size = max(9, round(u * 0.0365))
    sec_size = max(8, round(u * 0.0295))
    lead_font = _load_font(_SANS_BOLD_CANDIDATES, lead_size)
    sec_font = _load_font(_SANS_REGULAR_CANDIDATES, sec_size)

    lead_text = info.lead_headline or format_display_date(info.issue_date)
    if info.secondary_headlines:
        shown = list(info.secondary_headlines[:2])
        rem = len(info.secondary_headlines) - len(shown)
        if rem > 0:
            shown.append(f"plus {rem} more.")
        secondary_text = " · ".join(shown)
    elif info.sections:
        secondary_text = " · ".join(name for name, _ in info.sections[:4])
    else:
        secondary_text = f"{_format_weekday(info.issue_date).title()} · Morning Edition"

    lead_lines = _wrap_lines(lead_text, lead_font, max_text_w, max_lines=2)
    sec_lines = _wrap_lines(secondary_text, sec_font, max_text_w, max_lines=2)

    lead_lh = round(lead_size * 1.28)
    sec_lh = round(sec_size * 1.38)
    block_gap = max(4, round(u * 0.024))
    max_obi_content_h = max(lead_lh, obi_h - max(10, round(obi_h * 0.16)))
    while sec_lines and (len(lead_lines) * lead_lh + block_gap + len(sec_lines) * sec_lh) > max_obi_content_h:
        sec_lines.pop()
    total_text_h = len(lead_lines) * lead_lh + (block_gap + len(sec_lines) * sec_lh if sec_lines else 0)
    ty = hy + max(5, (obi_h - total_text_h) // 2)

    for line in lead_lines:
        draw.text((obi_pad_x, ty), line, fill=14, font=lead_font)
        ty += lead_lh
    if sec_lines:
        ty += block_gap
        for line in sec_lines:
            draw.text((obi_pad_x, ty), line, fill=68, font=sec_font)
            ty += sec_lh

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


def render_cover_jpeg(
    info: CoverInfo,
    width: int,
    height: int,
    *,
    style: str = "aperture",
) -> bytes:
    """Render a crisp 300 PPI monochrome e-ink edition cover as JPEG bytes."""
    w = max(80, min(1600, int(width)))
    h = max(100, min(2000, int(height)))
    chosen = (style or "aperture").strip().lower()
    if chosen not in COVER_STYLES:
        chosen = "aperture"
    # Automatic serif broadsheet fallback if no TrueType sans-serif font exists
    if chosen == "aperture" and _find_font_path(_SANS_BOLD_CANDIDATES) is None and _find_font_path(_SERIF_BOLD_CANDIDATES) is not None:
        chosen = "broadsheet"

    if chosen == "broadsheet":
        image = _render_broadsheet(info, w, h)
    else:
        image = _render_aperture(info, w, h)

    buffer = BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=88, subsampling=0)
    return buffer.getvalue()
