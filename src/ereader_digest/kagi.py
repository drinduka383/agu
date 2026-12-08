"""Optional Kagi News batch capture, normalization, and replayable image cache."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from PIL import Image, UnidentifiedImageError

from .http_client import safe_error
from .images import MAX_DOWNLOAD_BYTES, MAX_PACKAGED_BYTES, prepare_image
from .models import (
    ArticleImage,
    Item,
    PresentationOption,
    Story,
    StoryCitation,
    StoryContentBlock,
    StoryProvenance,
)

API_BASE = "https://kite.kagi.com"
SNAPSHOT_SCHEMA = 1
IMAGE_CACHE_SCHEMA = 1
IMAGE_CACHE_PATH = Path("image-cache/manifest.json")
_CITATION = re.compile(r"\[([A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,})#(\d+)\]")
_IMAGE_STOPWORDS = frozenset(
    "a an and are as at be been by can did do for from has have how in into is it its "
    "of on or our said that the their this to was were what when where which who with "
    "will would new says report reports update story image photo credit".split()
)
_BLOCK_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("historical_background", "background", "Background"),
    ("geopolitical_context", "context", "Geopolitical context"),
    ("humanitarian_impact", "context", "Humanitarian impact"),
    ("economic_implications", "context", "Economic implications"),
    ("future_outlook", "context", "What happens next"),
    ("business_angle_text", "context", "Business context"),
    ("destination_highlights", "context", "Destination context"),
    ("culinary_significance", "context", "Culinary context"),
    ("league_standings", "context", "Standings"),
    ("diy_tips", "context", "Practical context"),
    ("design_principles", "context", "Design context"),
    ("technical_specifications", "technical_detail", "Technical specifications"),
    ("technical_details", "technical_detail", "Technical details"),
    ("scientific_significance", "scientific_detail", "Scientific significance"),
    ("business_angle_points", "context", "Business context"),
    ("business_angle", "context", "Business context"),
    ("international_reactions", "context", "International reactions"),
    ("industry_impact", "context", "Industry impact"),
    ("travel_advisory", "context", "Travel advisory"),
    ("key_players", "context", "Key players"),
    ("performance_statistics", "technical_detail", "Performance"),
    ("gameplay_mechanics", "technical_detail", "Gameplay"),
    ("user_experience_impact", "context", "User experience"),
    ("did_you_know", "context", "Did you know"),
)


@dataclass(frozen=True, slots=True)
class KagiCorpus:
    batch_id: str
    created_at: datetime
    categories: tuple[tuple[str, str], ...]
    stories: tuple[Story, ...]
    snapshot_path: Path


def canonical_source_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parts = urlsplit(value.strip())
        scheme = parts.scheme.lower()
        if scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
            return None
        host = parts.hostname.lower().rstrip(".")
        port = parts.port
        netloc = host if port is None or (scheme, port) in {("http", 80), ("https", 443)} else f"{host}:{port}"
        path = (parts.path or "/").rstrip("/") or "/"
        return urlunsplit((scheme, netloc, path, parts.query, ""))
    except ValueError:
        return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _batch_datetime(value: object) -> datetime:
    dt = _parse_datetime(value)
    if dt is None:
        raise ValueError("Kagi batch is missing a valid createdAt timestamp")
    return dt


def capture_snapshot(
    category_ids: tuple[str, ...],
    destination: Path,
    *,
    history: dict | None = None,
    language: str = "en",
    timeout_seconds: float = 30.0,
) -> Path:
    """Fetch one pinned Kagi batch and atomically save every raw response."""
    if not category_ids or any(not isinstance(v, str) or not v.strip() for v in category_ids):
        raise ValueError("at least one explicit Kagi category ID is required")
    if len({v.casefold() for v in category_ids}) != len(category_ids):
        raise ValueError("Kagi category IDs must be unique")
    staging = destination.with_name(destination.name + ".tmp")
    if destination.exists() or staging.exists():
        raise FileExistsError(f"snapshot path already exists: {destination}")

    responses: list[tuple[str, str, bytes, dict[str, object]]] = []
    with httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=True,
        headers={"Accept": "application/json", "User-Agent": "agu/0.1"},
    ) as client:
        latest_url = f"{API_BASE}/api/batches/latest/categories"
        resp = client.get(latest_url, params={"lang": language})
        resp.raise_for_status()
        latest = resp.json()
        if not isinstance(latest, dict) or not latest.get("batchId"):
            raise ValueError("Kagi latest categories response has no batchId")
        batch_id = str(latest["batchId"])
        responses.append(("latest_categories", f"{latest_url}?{urlencode({'lang': language})}", resp.content, {}))

        cat_url = f"{API_BASE}/api/batches/{batch_id}/categories"
        cat_resp = client.get(cat_url, params={"lang": language})
        cat_resp.raise_for_status()
        cat_payload = cat_resp.json()
        if not isinstance(cat_payload, dict) or str(cat_payload.get("batchId")) != batch_id:
            raise ValueError("pinned Kagi category response does not match the latest batch")
        responses.append(("batch_categories", f"{cat_url}?{urlencode({'lang': language})}", cat_resp.content, {}))
        upstream = cat_payload.get("categories")
        if not isinstance(upstream, list):
            raise ValueError("Kagi categories response has no categories array")
        by_id = {str(r["categoryId"]): r for r in upstream if isinstance(r, dict) and r.get("categoryId")}

        for cid in category_ids:
            row = by_id.get(cid)
            if row is None or not row.get("id"):
                raise ValueError(f"Kagi category unavailable in batch {batch_id}: {cid}")
            offset = 0
            for _ in range(50):
                params = {"lang": language, "limit": 100, "offset": offset}
                url = f"{API_BASE}/api/batches/{batch_id}/categories/{row['id']}/stories"
                s_resp = client.get(url, params=params)
                s_resp.raise_for_status()
                s_payload = s_resp.json()
                if not isinstance(s_payload, dict) or not isinstance(s_payload.get("stories"), list):
                    raise ValueError(f"Kagi stories response is malformed for {cid}")
                responses.append(("stories", f"{url}?{urlencode(params)}", s_resp.content, {"category_id": cid, "offset": offset}))
                count = len(s_payload["stories"])
                if count < 100 or count == 0:
                    break
                offset += count

    created_at = _batch_datetime(cat_payload.get("createdAt") or latest.get("createdAt"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging.mkdir(parents=True)
    try:
        manifest_responses = []
        for idx, (kind, url, raw, details) in enumerate(responses):
            safe_cid = re.sub(r"[^A-Za-z0-9._-]+", "_", str(details.get("category_id", ""))).strip("._") or "category"
            suffix = f"-{safe_cid}-{int(details['offset']):06d}" if kind == "stories" else ""
            rel = Path("raw") / f"{idx:03d}-{kind}{suffix}.json"
            target = staging / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            manifest_responses.append({"kind": kind, "url": url, "path": rel.as_posix(), "sha256": _sha256(raw), **details})
        history_raw = _json_bytes(history or {"schema": 1, "stories": {}})
        (staging / "history-input.json").write_bytes(history_raw)
        manifest = {
            "schema": SNAPSHOT_SCHEMA,
            "kind": "kaagu-kagi-batch",
            "batch_id": batch_id,
            "created_at": created_at.isoformat(),
            "captured_at": datetime.now(UTC).isoformat(),
            "language": language,
            "category_ids": list(category_ids),
            "history_input_sha256": _sha256(history_raw),
            "responses": manifest_responses,
        }
        (staging / "manifest.json").write_bytes(_json_bytes(manifest))
        staging.rename(destination)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return destination


def load_snapshot(path: Path) -> KagiCorpus:
    """Verify checksums and normalize a saved Kagi snapshot offline."""
    root = Path(path)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != SNAPSHOT_SCHEMA or manifest.get("kind") != "kaagu-kagi-batch":
        raise ValueError("unsupported Kagi snapshot format")
    payloads: list[tuple[dict[str, object], dict]] = []
    for meta in manifest.get("responses", []):
        rel = Path(str(meta.get("path", "")))
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("snapshot response path is unsafe")
        raw = (root / rel).read_bytes()
        if _sha256(raw) != meta.get("sha256"):
            raise ValueError(f"snapshot checksum mismatch: {rel}")
        decoded = json.loads(raw)
        if not isinstance(decoded, dict):
            raise ValueError(f"snapshot response is not a JSON object: {rel}")
        payloads.append((meta, decoded))
    if _sha256((root / "history-input.json").read_bytes()) != manifest.get("history_input_sha256"):
        raise ValueError("snapshot history input checksum mismatch")

    cat_payload = next((p for m, p in payloads if m.get("kind") == "batch_categories"), None)
    if cat_payload is None:
        raise ValueError("snapshot has no pinned category response")
    cat_rows = {str(r["categoryId"]): r for r in cat_payload.get("categories", []) if isinstance(r, dict) and r.get("categoryId")}
    categories: list[tuple[str, str]] = []
    for cid in manifest.get("category_ids", []):
        row = cat_rows.get(str(cid))
        if row is None:
            raise ValueError(f"snapshot is missing category metadata: {cid}")
        categories.append((str(cid), str(row.get("categoryName") or cid)))
    cat_names = dict(categories)
    created_at = _batch_datetime(manifest.get("created_at"))
    stories = [
        story
        for meta, payload in payloads if meta.get("kind") == "stories"
        for raw_story in payload.get("stories", []) if isinstance(raw_story, dict)
        if (story := normalize_story(raw_story, str(meta["category_id"]), cat_names[str(meta["category_id"])], created_at))
    ]
    merged = _load_cached_images(root, merge_category_duplicates(tuple(stories)))
    return KagiCorpus(str(manifest["batch_id"]), created_at, tuple(categories), merged, root)


def _safe_image_url(value: object) -> str | None:
    url = canonical_source_url(value)
    if not url:
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold().removeprefix("www.")
    return url if parts.scheme == "https" and host == "kagiproxy.com" and parts.port in {None, 443} else None


def _image_score(title: str, summary: str, cand: ArticleImage) -> int:
    def terms(text: str) -> set[str]:
        return {t for t in re.findall(r"[a-z0-9]+", text.casefold()) if len(t) > 2 and t not in _IMAGE_STOPWORDS}

    def weight(shared: set[str]) -> int:
        return sum(min(len(t), 12) for t in shared)

    tt, st = terms(title), terms(summary)
    ct, lt, cr = terms(cand.caption + " " + cand.alt), terms(cand.source_page_url or ""), terms(cand.credit)
    return 4 * weight(tt & ct) + 2 * weight(st & ct) + weight(tt & lt) + weight(st & lt) + weight((tt | st) & cr) // 2


def _rank_image_candidates(title: str, summary: str, candidates: Iterable[ArticleImage]) -> tuple[ArticleImage, ...]:
    ranked = sorted(
        enumerate(candidates),
        key=lambda row: (row[1].provenance_type == "source_article", -_image_score(title, summary, row[1]), row[1].provenance_type != "story_primary", row[0]),
    )
    story_imgs = [img for _, img in ranked if img.provenance_type != "source_article"]
    art_img = next((img for _, img in ranked if img.provenance_type == "source_article"), None)
    return tuple(story_imgs + ([art_img] if art_img else []))


def _image_candidates(raw: dict) -> tuple[ArticleImage, ...]:
    candidates: list[ArticleImage] = []
    seen: set[str] = set()
    for key, prov in (("primary_image", "story_primary"), ("secondary_image", "story_secondary")):
        val = raw.get(key)
        url = _safe_image_url(val.get("url")) if isinstance(val, dict) else None
        if not url or url in seen:
            continue
        seen.add(url)
        cap = val.get("caption").strip() if isinstance(val.get("caption"), str) else ""
        cred = val.get("credit").strip() if isinstance(val.get("credit"), str) else ""
        candidates.append(ArticleImage(url, cap or "Story image", cap, credit=cred, source_page_url=canonical_source_url(val.get("link")), provenance_type=prov))
    for art in raw.get("articles") if isinstance(raw.get("articles"), list) else ():
        url = _safe_image_url(art.get("image")) if isinstance(art, dict) else None
        if not url or url in seen:
            continue
        cap = art.get("image_caption").strip() if isinstance(art.get("image_caption"), str) else ""
        cred = next((art[k].strip() for k in ("image_credit", "image_credit_name", "credit") if isinstance(art.get(k), str) and art[k].strip()), "")
        alt = cap or (art.get("title") if isinstance(art.get("title"), str) else "") or (raw.get("title") if isinstance(raw.get("title"), str) else "") or "Story image"
        candidates.append(ArticleImage(url, alt.strip(), cap, credit=cred, source_page_url=canonical_source_url(art.get("link")), provenance_type="source_article"))
        break
    return tuple(candidates)


def _read_image_cache(root: Path) -> dict[str, dict]:
    path = root / IMAGE_CACHE_PATH
    if not path.exists():
        return {}
    val = json.loads(path.read_text(encoding="utf-8"))
    if val.get("schema") != IMAGE_CACHE_SCHEMA or not isinstance(val.get("entries"), dict):
        raise ValueError("unsupported Kagi image cache format")
    return val["entries"]


def _write_image_cache(root: Path, entries: dict[str, dict]) -> None:
    path = root / IMAGE_CACHE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_bytes(_json_bytes({"schema": IMAGE_CACHE_SCHEMA, "entries": entries}))
    tmp.replace(path)


def _load_cached_images(root: Path, stories: tuple[Story, ...]) -> tuple[Story, ...]:
    entries = _read_image_cache(root)
    if not entries:
        return stories
    hydrated = []
    for story in stories:
        imgs = []
        for cand in story.image_candidates:
            entry = entries.get(cand.source_url, {})
            if entry.get("status") != "embedded":
                imgs.append(cand)
                continue
            rel = Path(str(entry.get("path", "")))
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError("image cache path is unsafe")
            data = (root / rel).read_bytes()
            if len(data) > MAX_PACKAGED_BYTES or _sha256(data) != entry.get("sha256") or entry.get("media_type") not in {"image/jpeg", "image/png"}:
                raise ValueError(f"image cache checksum mismatch: {rel}")
            imgs.append(replace(cand, data=data, media_type=str(entry["media_type"]), width=int(entry.get("width", 0)), height=int(entry.get("height", 0))))
        hydrated.append(replace(story, image_candidates=tuple(imgs)))
    return tuple(hydrated)


def capture_selected_images(snapshot: Path, selected_stories: Iterable[Story]) -> tuple[dict, ...]:
    """Download only selected Kagi-supplied images and cache successes/failures for replay."""
    root = Path(snapshot)
    selected_list = tuple(selected_stories)
    corpus = load_snapshot(root)
    urls = {img.source_url for s in selected_list for img in s.image_candidates}
    stories = [s for s in corpus.stories if any(i.source_url in urls for i in s.image_candidates)]
    known = {s.id for s in stories}
    stories.extend(s for s in selected_list if s.id not in known and s.image_candidates)
    entries = _read_image_cache(root)
    diagnostics = []
    with httpx.Client(
        timeout=httpx.Timeout(20.0, connect=5.0),
        follow_redirects=False,
        headers={"User-Agent": "agu/0.1", "Accept": "image/jpeg, image/png, image/webp"},
    ) as client:
        for story in stories:
            attempts, chosen_url = [], None
            for cand in story.image_candidates:
                url = _safe_image_url(cand.source_url)
                if not url:
                    entries[cand.source_url] = {"status": "failed", "reason": "rejected image URL"}
                    _write_image_cache(root, entries)
                    attempts.append({"url": cand.source_url, "status": "rejected"})
                    continue
                entry = entries.get(url)
                if entry and entry.get("status") == "embedded":
                    chosen_url = url
                    attempts.append({"url": url, "status": "cached"})
                    break
                if entry and entry.get("status") == "failed":
                    attempts.append({"url": url, "status": "cached_failure", "reason": entry.get("reason", "download failed")})
                    continue
                try:
                    with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        cl = resp.headers.get("content-length")
                        if cl and cl.isdigit() and int(cl) > MAX_DOWNLOAD_BYTES:
                            raise ValueError("image response exceeded size limit")
                        body = bytearray()
                        for chunk in resp.iter_bytes():
                            body.extend(chunk)
                            if len(body) > MAX_DOWNLOAD_BYTES:
                                raise ValueError("image response exceeded size limit")
                        img = prepare_image(cand, bytes(body), resp.headers.get("content-type", ""), allow_downscale_retry=True)
                    digest = _sha256(img.data)
                    rel = Path("image-cache") / f"{digest}.{'jpg' if img.media_type == 'image/jpeg' else 'png'}"
                    target = root / rel
                    if not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        tmp = target.with_suffix(target.suffix + ".tmp")
                        tmp.write_bytes(img.data)
                        tmp.replace(target)
                    entries[url] = {"status": "embedded", "path": rel.as_posix(), "sha256": digest, "media_type": img.media_type, "width": img.width, "height": img.height}
                    _write_image_cache(root, entries)
                    chosen_url = url
                    attempts.append({"url": url, "status": "embedded", "sha256": digest})
                    break
                except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError, UnidentifiedImageError) as error:
                    reason = safe_error(error)
                    entries[url] = {"status": "failed", "reason": reason}
                    _write_image_cache(root, entries)
                    attempts.append({"url": url, "status": "failed", "reason": reason})
            diagnostics.append({
                "story_id": story.id,
                "status": "embedded" if chosen_url else ("failed" if story.image_candidates else "not_supplied"),
                "selected_url": chosen_url,
                "attempts": attempts,
            })
    return tuple(diagnostics)


def stories_needing_images(snapshot: Path, stories: Iterable[Story]) -> tuple[Story, ...]:
    entries = _read_image_cache(Path(snapshot))
    pending = []
    for story in stories:
        for cand in story.image_candidates:
            entry = entries.get(cand.source_url)
            if entry and entry.get("status") == "embedded":
                break
            if entry and entry.get("status") == "failed":
                continue
            pending.append(story)
            break
    return tuple(pending)


def _optional_strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        return [p.strip() for p in value if isinstance(p, str) and p.strip()]
    return []


def _add_source(
    items: dict[str, Item], url: object, *, title: object = None, domain: object = None,
    author: object = None, published: object = None, seen_at: datetime,
) -> Item | None:
    canonical = canonical_source_url(url)
    if canonical is None:
        return None
    key = _sha256(canonical.encode("utf-8"))
    if key in items:
        return items[key]
    host = (domain.strip().lower() if isinstance(domain, str) and domain.strip() else (urlsplit(canonical).hostname or "").lower())
    item = Item(
        key=key, source_id=host, source_name=host or "Source", source_priority=0,
        source_item_id=canonical, canonical_url=canonical,
        title=title.strip() if isinstance(title, str) and title.strip() else host or canonical,
        author=author.strip() if isinstance(author, str) and author.strip() else None,
        published_at=_parse_datetime(published), first_seen_at=seen_at,
        body_xhtml="", has_full_feed_content=False, estimated_reading_minutes=0,
    )
    items[key] = item
    return item


def _citation_text(text: str, by_domain: dict[str, list[Item]]) -> tuple[str, tuple[StoryCitation, ...]]:
    out, cites, cursor, length = [], [], 0, 0
    for match in _CITATION.finditer(text):
        prefix = text[cursor:match.start()]
        out.append(prefix)
        length += len(prefix)
        domain, num = match.group(1).lower(), int(match.group(2))
        bare = domain.removeprefix("www.")
        cands = by_domain.get(domain) or by_domain.get(bare) or []
        if not cands:
            matches = [rows for k, rows in by_domain.items() if k.startswith(bare + ".")]
            if len(matches) == 1:
                cands = matches[0]
        if 1 <= num <= len(cands):
            cites.append(StoryCitation(cands[num - 1].key, length))
        else:
            out.append(match.group(0))
            length += len(match.group(0))
        cursor = match.end()
    out.append(text[cursor:])
    return "".join(out), tuple(cites)


def normalize_story(raw: dict, category_id: str, category_name: str, batch_created_at: datetime) -> Story | None:
    title, summary = raw.get("title"), raw.get("short_summary")
    if not isinstance(title, str) or not title.strip() or not isinstance(summary, str) or not summary.strip():
        return None
    source_items: dict[str, Item] = {}
    by_domain: dict[str, list[Item]] = {}
    for art in raw.get("articles") if isinstance(raw.get("articles"), list) else ():
        if not isinstance(art, dict):
            continue
        item = _add_source(
            source_items, art.get("link"), title=art.get("title"), domain=art.get("domain"),
            author=art.get("author"), published=art.get("date"), seen_at=batch_created_at,
        )
        if item:
            dom = str(art.get("domain") or urlsplit(item.canonical_url or "").hostname or "").lower()
            by_domain.setdefault(dom, []).append(item)
            by_domain.setdefault(dom.removeprefix("www."), by_domain[dom])
    if not source_items:
        return None

    blocks: list[StoryContentBlock] = []
    for para in re.split(r"\n\s*\n", summary.strip()):
        txt, cites = _citation_text(para, by_domain)
        if txt.strip():
            blocks.append(StoryContentBlock("summary", txt.strip(), citations=cites))
    for val in _optional_strings(raw.get("talking_points")):
        txt, cites = _citation_text(val, by_domain)
        blocks.append(StoryContentBlock("talking_point", txt.strip(), heading="Talking points", citations=cites))
    for entry in raw.get("timeline") if isinstance(raw.get("timeline"), list) else ():
        if isinstance(entry, dict):
            disp, iso, content = str(entry.get("date") or "").strip() or None, str(entry.get("date_iso") or "").strip() or None, entry.get("content")
        elif isinstance(entry, str) and "::" in entry:
            left, content = entry.split("::", 1)
            disp, iso = left.strip() or None, None
        else:
            continue
        if isinstance(content, str) and content.strip():
            txt, cites = _citation_text(content, by_domain)
            blocks.append(StoryContentBlock("timeline", txt.strip(), heading="Timeline", display_date=disp, iso_date=iso, citations=cites))
    for persp in raw.get("perspectives") if isinstance(raw.get("perspectives"), list) else ():
        if not isinstance(persp, dict) or not isinstance(persp.get("text"), str):
            continue
        txt, base_cites = _citation_text(persp["text"], by_domain)
        cites = list(base_cites)
        for ref in persp.get("sources") if isinstance(persp.get("sources"), list) else ():
            if isinstance(ref, dict):
                item = _add_source(source_items, ref.get("url"), title=ref.get("name"), domain=ref.get("name"), seen_at=batch_created_at)
                if item:
                    cites.append(StoryCitation(item.key, len(txt)))
        blocks.append(StoryContentBlock("perspective", txt.strip(), heading="Perspectives", citations=tuple(cites)))
    for field_key, kind, heading in _BLOCK_FIELDS:
        for val in _optional_strings(raw.get(field_key)):
            txt, cites = _citation_text(val, by_domain)
            blocks.append(StoryContentBlock(kind, txt.strip(), heading=heading, citations=cites))
    quote = raw.get("quote")
    if isinstance(quote, str) and quote.strip():
        attr = ", ".join(str(raw[k]).strip() for k in ("quote_author", "quote_attribution") if isinstance(raw.get(k), str) and raw[k].strip())
        txt, cites = _citation_text(quote, by_domain)
        if raw.get("quote_source_url"):
            item = _add_source(source_items, raw["quote_source_url"], title=attr or raw.get("quote_source_domain"), domain=raw.get("quote_source_domain"), seen_at=batch_created_at)
            if item:
                cites = (*cites, StoryCitation(item.key, len(txt)))
        blocks.append(StoryContentBlock("quote", txt.strip(), heading=attr or None, citations=cites))
    for corr in raw.get("corrections") if isinstance(raw.get("corrections"), list) else ():
        if isinstance(corr, dict) and isinstance(corr.get("note"), str):
            blocks.append(StoryContentBlock("context", corr["note"].strip(), heading="Correction", iso_date=str(corr.get("appliedAt") or "") or None))

    urls = sorted(i.canonical_url for i in source_items.values() if i.canonical_url)
    if not urls or not blocks:
        return None
    topics = [category_name]
    sub = raw.get("category")
    if isinstance(sub, str) and sub.strip() and sub.casefold() != category_name.casefold():
        topics.append(sub.strip())
    loc = raw.get("location")
    return Story(
        id="kaagu:" + _sha256("\n".join(urls).encode("utf-8")),
        title=title.strip(),
        source_items=tuple(source_items.values()),
        topics=tuple(topics),
        locations=(loc.strip(),) if isinstance(loc, str) and loc.strip() else (),
        scope="global",
        public_importance=1,
        confidence=2,
        options=(PresentationOption("standard", 1),),
        content_blocks=tuple(blocks),
        provenance=(StoryProvenance("kagi-news", str(raw["id"]) if raw.get("id") else None, category_id, category_name),),
        image_candidates=_rank_image_candidates(title.strip(), " ".join(b.text for b in blocks if b.kind == "summary"), _image_candidates(raw)),
    )


def merge_category_duplicates(stories: tuple[Story, ...]) -> tuple[Story, ...]:
    """Merge Kagi stories across categories that share >=2 and >=50% canonical source URLs."""
    parents = list(range(len(stories)))

    def find(idx: int) -> int:
        while parents[idx] != idx:
            parents[idx] = parents[parents[idx]]
            idx = parents[idx]
        return idx

    url_sets = [{i.canonical_url for i in s.source_items if i.canonical_url} for s in stories]
    for i in range(len(stories)):
        for j in range(i + 1, len(stories)):
            shared = len(url_sets[i] & url_sets[j])
            smaller = min(len(url_sets[i]), len(url_sets[j]))
            if shared >= 2 and smaller > 0 and shared / smaller >= 0.5:
                li, rj = find(i), find(j)
                if li != rj:
                    parents[rj] = li

    groups: dict[int, list[Story]] = {}
    for idx, story in enumerate(stories):
        groups.setdefault(find(idx), []).append(story)

    result = []
    for group in groups.values():
        if len(group) == 1:
            result.append(group[0])
            continue
        rep = max(group, key=lambda s: (sum(b.kind != "sources" for b in s.content_blocks), sum(len(b.text) for b in s.content_blocks), s.id))
        source_items = {i.key: i for s in group for i in s.source_items}
        blocks = list(dict.fromkeys(b for s in group for b in s.content_blocks))
        imgs = {img.source_url: img for s in group for img in s.image_candidates}
        merged_urls = sorted({i.canonical_url for i in source_items.values() if i.canonical_url})
        result.append(replace(
            rep,
            id="kaagu:" + _sha256("\n".join(merged_urls).encode("utf-8")),
            source_items=tuple(source_items.values()),
            topics=tuple(dict.fromkeys(t for s in group for t in s.topics)),
            locations=tuple(dict.fromkeys(loc for s in group for loc in s.locations)),
            content_blocks=tuple(blocks),
            provenance=tuple(dict.fromkeys(p for s in group for p in s.provenance)),
            image_candidates=_rank_image_candidates(rep.title, " ".join(b.text for b in blocks if b.kind == "summary"), imgs.values()),
        ))
    return tuple(result)
