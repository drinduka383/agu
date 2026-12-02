"""Kagi News batch adapter for the isolated Ka’agu experiment."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

from ..http_client import safe_error
from ..images import MAX_DIMENSION, MAX_DOWNLOAD_BYTES, MAX_PACKAGED_BYTES, prepare_image
from ..models import (
    ArticleImage,
    Item,
    Story,
    StoryCitation,
    StoryContentBlock,
    StoryProvenance,
    PresentationOption,
)

API_BASE = "https://kite.kagi.com"
SNAPSHOT_SCHEMA = 1
IMAGE_CACHE_SCHEMA = 1
IMAGE_CACHE_PATH = Path("image-cache/manifest.json")
_CITATION = re.compile(r"\[([A-Za-z0-9][A-Za-z0-9.\-]*\.[A-Za-z]{2,})#(\d+)\]")
_VALID_KINDS = {
    "summary", "talking_point", "timeline", "perspective", "background", "context",
    "technical_detail", "scientific_detail", "quote", "sources",
}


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
        if (parts.scheme.lower() not in {"http", "https"} or not parts.hostname
                or parts.username or parts.password):
            return None
        host = parts.hostname.lower().rstrip(".")
        port = parts.port
        netloc = host if port is None or (parts.scheme.lower(), port) in {
            ("http", 80), ("https", 443),
        } else f"{host}:{port}"
        path = parts.path or "/"
        if path != "/":
            path = path.rstrip("/")
        return urlunsplit((parts.scheme.lower(), netloc, path, parts.query, ""))
    except ValueError:
        return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)


def _batch_datetime(value: object) -> datetime:
    result = _parse_datetime(value)
    if result is None:
        raise ValueError("Kagi batch is missing a valid createdAt timestamp")
    return result


def _safe_component(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return value or "category"


def capture_snapshot(
    category_ids: tuple[str, ...],
    destination: Path,
    *,
    history: dict | None = None,
    language: str = "en",
    timeout_seconds: float = 30.0,
) -> Path:
    """Fetch one pinned Kagi batch and atomically save every raw response."""
    if not category_ids or any(not isinstance(value, str) or not value.strip() for value in category_ids):
        raise ValueError("at least one explicit Kagi category ID is required")
    if len({value.casefold() for value in category_ids}) != len(category_ids):
        raise ValueError("Kagi category IDs must be unique")
    if destination.exists():
        raise FileExistsError(f"snapshot destination already exists: {destination}")
    staging = destination.with_name(destination.name + ".tmp")
    if staging.exists():
        raise FileExistsError(f"snapshot staging path already exists: {staging}")

    responses: list[tuple[str, str, bytes, dict[str, object]]] = []
    with httpx.Client(timeout=timeout_seconds, follow_redirects=True,
                      headers={"Accept": "application/json", "User-Agent": "kaagu/0.1"}) as client:
        latest_url = f"{API_BASE}/api/batches/latest/categories"
        latest_response = client.get(latest_url, params={"lang": language})
        latest_response.raise_for_status()
        latest_raw = latest_response.content
        latest = latest_response.json()
        if not isinstance(latest, dict) or not latest.get("batchId"):
            raise ValueError("Kagi latest categories response has no batchId")
        batch_id = str(latest["batchId"])
        responses.append(("latest_categories", latest_url + "?" + urlencode({"lang": language}),
                          latest_raw, {}))

        categories_url = f"{API_BASE}/api/batches/{batch_id}/categories"
        categories_response = client.get(categories_url, params={"lang": language})
        categories_response.raise_for_status()
        categories_raw = categories_response.content
        categories_payload = categories_response.json()
        if not isinstance(categories_payload, dict) or str(categories_payload.get("batchId")) != batch_id:
            raise ValueError("pinned Kagi category response does not match the latest batch")
        responses.append(("batch_categories", categories_url + "?" + urlencode({"lang": language}),
                          categories_raw, {}))
        upstream = categories_payload.get("categories")
        if not isinstance(upstream, list):
            raise ValueError("Kagi categories response has no categories array")
        by_id = {
            str(row.get("categoryId")): row
            for row in upstream if isinstance(row, dict) and row.get("categoryId")
        }

        selected: list[tuple[str, dict]] = []
        for category_id in category_ids:
            row = by_id.get(category_id)
            if row is None:
                raise ValueError(f"Kagi category ID is not in batch {batch_id}: {category_id}")
            if not row.get("id"):
                raise ValueError(f"Kagi category has no upstream UUID: {category_id}")
            selected.append((category_id, row))

        for category_id, category in selected:
            offset = 0
            for _ in range(50):
                params = {"lang": language, "limit": 100, "offset": offset}
                url = (f"{API_BASE}/api/batches/{batch_id}/categories/"
                       f"{category['id']}/stories")
                response = client.get(url, params=params)
                response.raise_for_status()
                raw = response.content
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("stories"), list):
                    raise ValueError(f"Kagi stories response is malformed for {category_id}")
                request_url = url + "?" + urlencode(params)
                responses.append(("stories", request_url, raw,
                                  {"category_id": category_id, "offset": offset}))
                count = len(payload["stories"])
                if count < 100 or count == 0:
                    break
                offset += count

    captured_at = datetime.now(UTC)
    batch_id = str(latest["batchId"])
    created_at = _batch_datetime(categories_payload.get("createdAt") or latest.get("createdAt"))
    if destination.exists():
        raise FileExistsError(f"snapshot destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if staging.exists():
        raise FileExistsError(f"snapshot staging path already exists: {staging}")
    staging.mkdir(parents=True)
    try:
        manifest_responses = []
        for index, (kind, url, raw, details) in enumerate(responses):
            suffix = (f"-{_safe_component(str(details['category_id']))}-"
                      f"{int(details['offset']):06d}" if kind == "stories" else "")
            relative = Path("raw") / f"{index:03d}-{kind}{suffix}.json"
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            manifest_responses.append({
                "kind": kind, "url": url, "path": relative.as_posix(),
                "sha256": _sha256(raw), **details,
            })
        history_raw = _json_bytes(history or {"schema": 1, "stories": {}})
        (staging / "history-input.json").write_bytes(history_raw)
        manifest = {
            "schema": SNAPSHOT_SCHEMA,
            "kind": "kaagu-kagi-batch",
            "batch_id": batch_id,
            "created_at": created_at.isoformat(),
            "captured_at": captured_at.isoformat(),
            "language": language,
            "category_ids": list(category_ids),
            "history_input_sha256": _sha256(history_raw),
            "responses": manifest_responses,
        }
        (staging / "manifest.json").write_bytes(_json_bytes(manifest))
        staging.rename(destination)
    except BaseException:
        import shutil
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return destination


def load_snapshot(path: Path) -> KagiCorpus:
    """Verify checksums and normalize a saved snapshot without network access."""
    root = Path(path)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != SNAPSHOT_SCHEMA or manifest.get("kind") != "kaagu-kagi-batch":
        raise ValueError("unsupported Ka’agu snapshot format")
    payloads: list[tuple[dict[str, object], dict]] = []
    for response in manifest.get("responses", []):
        relative = Path(str(response.get("path", "")))
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("snapshot response path is unsafe")
        raw = (root / relative).read_bytes()
        if _sha256(raw) != response.get("sha256"):
            raise ValueError(f"snapshot checksum mismatch: {relative}")
        decoded = json.loads(raw)
        if not isinstance(decoded, dict):
            raise ValueError(f"snapshot response is not a JSON object: {relative}")
        payloads.append((response, decoded))

    history_raw = (root / "history-input.json").read_bytes()
    if _sha256(history_raw) != manifest.get("history_input_sha256"):
        raise ValueError("snapshot history input checksum mismatch")

    category_response = next((payload for meta, payload in payloads
                              if meta.get("kind") == "batch_categories"), None)
    if category_response is None:
        raise ValueError("snapshot has no pinned category response")
    category_rows = {
        str(row.get("categoryId")): row for row in category_response.get("categories", [])
        if isinstance(row, dict) and row.get("categoryId")
    }
    categories: list[tuple[str, str]] = []
    stories: list[Story] = []
    created_at = _batch_datetime(manifest.get("created_at"))
    for category_id in manifest.get("category_ids", []):
        row = category_rows.get(str(category_id))
        if row is None:
            raise ValueError(f"snapshot is missing category metadata: {category_id}")
        category_name = str(row.get("categoryName") or category_id)
        categories.append((str(category_id), category_name))
    category_names = dict(categories)
    for response, payload in payloads:
        if response.get("kind") != "stories":
            continue
        category_id = str(response.get("category_id"))
        for raw_story in payload.get("stories", []):
            if not isinstance(raw_story, dict):
                continue
            story = normalize_story(raw_story, category_id, category_names[category_id], created_at)
            if story is not None:
                stories.append(story)
    merged = merge_category_duplicates(tuple(stories))
    merged = _load_cached_images(root, merged)
    from ..story_render import rendered_story_cost
    merged = tuple(replace(story, options=(PresentationOption("standard", rendered_story_cost(story)[0]),))
                    for story in merged)
    return KagiCorpus(str(manifest["batch_id"]), created_at, tuple(categories), merged, root)


def _safe_image_url(value: object) -> str | None:
    url = canonical_source_url(value)
    if not url:
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold().removeprefix("www.")
    if parts.scheme != "https" or host != "kagiproxy.com" or parts.port not in {None, 443}:
        return None
    return url


_IMAGE_STOPWORDS = frozenset(
    "a an and are as at be been by can did do for from has have how in into is it its "
    "of on or our said that the their this to was were what when where which who with "
    "will would new says said report reports update story image photo credit".split()
)


def _image_terms(value: str) -> set[str]:
    return {term for term in re.findall(r"[a-z0-9]+", value.casefold())
            if len(term) > 2 and term not in _IMAGE_STOPWORDS}


def _image_relevance(title: str, summary: str, candidate: ArticleImage) -> dict:
    # ponytail: lexical overlap has no synonym model; change only if reader reviews show repeated misses.
    title_terms = _image_terms(title)
    summary_terms = _image_terms(summary)
    caption_terms = _image_terms(candidate.caption + " " + candidate.alt)
    link_terms = _image_terms(candidate.source_page_url or "")
    credit_terms = _image_terms(candidate.credit)
    matches = {
        "caption_title_terms": sorted(title_terms & caption_terms),
        "caption_summary_terms": sorted(summary_terms & caption_terms),
        "link_title_terms": sorted(title_terms & link_terms),
        "link_summary_terms": sorted(summary_terms & link_terms),
        "credit_title_terms": sorted(title_terms & credit_terms),
        "credit_summary_terms": sorted(summary_terms & credit_terms),
    }
    def weight(terms: list[str]) -> int:
        return sum(min(len(term), 12) for term in terms)

    score = (
        4 * weight(matches["caption_title_terms"])
        + 2 * weight(matches["caption_summary_terms"])
        + weight(matches["link_title_terms"])
        + weight(matches["link_summary_terms"])
        + weight(matches["credit_title_terms"] + matches["credit_summary_terms"]) // 2
    )
    return {"score": score, "evidence": matches}


def _rank_image_candidates(
    title: str, summary: str, candidates: Iterable[ArticleImage],
) -> tuple[ArticleImage, ...]:
    # Kagi story images compete on caption evidence; source-article images stay fallbacks.
    values = tuple(candidates)
    ranked = sorted(enumerate(values), key=lambda row: (
        row[1].provenance_type == "source_article",
        -_image_relevance(title, summary, row[1])["score"],
        0 if row[1].provenance_type == "story_primary" else 1,
        row[0],
    ))
    story_images = [image for _, image in ranked if image.provenance_type != "source_article"]
    article_image = next(
        (image for _, image in ranked if image.provenance_type == "source_article"), None,
    )
    return tuple(story_images + ([article_image] if article_image else []))


def _image_candidates(raw: dict) -> tuple[ArticleImage, ...]:
    candidates = []
    seen = set()
    for key, provenance in (("primary_image", "story_primary"),
                            ("secondary_image", "story_secondary")):
        value = raw.get(key)
        if not isinstance(value, dict):
            continue
        url = _safe_image_url(value.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        caption = value.get("caption") if isinstance(value.get("caption"), str) else ""
        credit = value.get("credit") if isinstance(value.get("credit"), str) else ""
        page_url = canonical_source_url(value.get("link"))
        candidates.append(ArticleImage(
            source_url=url,
            alt=(caption or "Story image").strip(),
            caption=caption.strip(),
            credit=credit.strip(),
            source_page_url=page_url,
            provenance_type=provenance,
        ))
    articles = raw.get("articles")
    for article in articles if isinstance(articles, list) else ():
        if not isinstance(article, dict):
            continue
        url = _safe_image_url(article.get("image"))
        if not url or url in seen:
            continue
        seen.add(url)
        caption = article.get("image_caption") if isinstance(article.get("image_caption"), str) else ""
        credit = next((article.get(key) for key in ("image_credit", "image_credit_name", "credit")
                       if isinstance(article.get(key), str) and article.get(key).strip()), "")
        page_url = canonical_source_url(article.get("link"))
        article_title = article.get("title") if isinstance(article.get("title"), str) else ""
        story_title = raw.get("title") if isinstance(raw.get("title"), str) else ""
        candidates.append(ArticleImage(
            source_url=url,
            alt=(caption or article_title or story_title or "Story image").strip(),
            caption=caption.strip(),
            credit=credit.strip(),
            source_page_url=page_url,
            provenance_type="source_article",
        ))
        break
    return tuple(candidates)


def _read_image_cache(root: Path) -> dict[str, dict]:
    path = root / IMAGE_CACHE_PATH
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("schema") != IMAGE_CACHE_SCHEMA or not isinstance(value.get("entries"), dict):
        raise ValueError("unsupported Ka’agu image cache format")
    return value["entries"]


def _write_image_cache(root: Path, entries: dict[str, dict]) -> None:
    path = root / IMAGE_CACHE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    value = {"schema": IMAGE_CACHE_SCHEMA, "entries": entries}
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                         encoding="utf-8")
    temporary.replace(path)


def _load_cached_images(root: Path, stories: tuple[Story, ...]) -> tuple[Story, ...]:
    entries = _read_image_cache(root)
    hydrated = []
    for story in stories:
        images = []
        for candidate in story.image_candidates:
            entry = entries.get(candidate.source_url, {})
            if entry.get("status") != "embedded":
                images.append(candidate)
                continue
            relative = Path(str(entry.get("path", "")))
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("image cache path is unsafe")
            data = (root / relative).read_bytes()
            if (len(data) > MAX_PACKAGED_BYTES or _sha256(data) != entry.get("sha256")
                    or entry.get("media_type") not in {"image/jpeg", "image/png"}):
                raise ValueError(f"image cache checksum mismatch: {relative}")
            images.append(replace(
                candidate, data=data, media_type=str(entry["media_type"]),
                width=int(entry.get("width", 0)), height=int(entry.get("height", 0)),
            ))
        hydrated.append(replace(story, image_candidates=tuple(images)))
    return tuple(hydrated)


def _prepare_kagi_image(
    candidate: ArticleImage, data: bytes, content_type: str,
) -> tuple[ArticleImage, int]:
    try:
        return prepare_image(candidate, data, content_type), 1
    except ValueError as error:
        if str(error) != "resized image exceeded the package size cap":
            raise
        last_error = error

    with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as source:
        source.load()
        original = ImageOps.exif_transpose(source).copy()
    dimension = min(MAX_DIMENSION, max(original.size))
    image_type = content_type.split(";", 1)[0].strip().lower()
    expected = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "JPEG"}[image_type]
    retries = (
        ((1.0, 74), (0.9, 80), (0.9, 74), (0.8, 74), (0.7, 72))
        if expected == "JPEG"
        else ((0.9, 80), (0.8, 80), (0.7, 80), (0.6, 80))
    )
    attempts = 1
    for scale, quality in retries:
        attempts += 1
        image = original.copy()
        image.thumbnail((max(1, round(dimension * scale)),) * 2, Image.Resampling.LANCZOS)
        alpha = "A" in image.getbands() or "transparency" in image.info
        image = image.convert("RGBA" if expected == "PNG" and alpha else "RGB")
        image.info.clear()
        output = BytesIO()
        image.save(output, format=expected, **(
            {"quality": quality} if expected == "JPEG" else {"compress_level": 6}
        ))
        data = output.getvalue()
        if len(data) <= MAX_PACKAGED_BYTES:
            return replace(
                candidate, data=data,
                media_type="image/jpeg" if expected == "JPEG" else "image/png",
                width=image.width, height=image.height,
            ), attempts
    raise last_error


def _image_candidate_report(story: Story, candidate: ArticleImage, entries: dict[str, dict]) -> dict:
    relevance = _image_relevance(
        story.title,
        " ".join(block.text for block in story.content_blocks if block.kind == "summary"),
        candidate,
    )
    cached = entries.get(candidate.source_url, {})
    return {
        "url": candidate.source_url,
        "provenance_type": candidate.provenance_type,
        "caption": candidate.caption,
        "credit": candidate.credit,
        "source_page_url": candidate.source_page_url,
        "relevance_score": relevance["score"],
        "relevance_evidence": relevance["evidence"],
        "cache_status": cached.get("status", "pending"),
        "cache_reason": cached.get("reason"),
        "sha256": cached.get("sha256"),
        "cache_path": cached.get("path"),
        "optimization_attempts": cached.get("optimization_attempts"),
    }


def _image_selection_reason(candidate: ArticleImage, report: dict, preferred: dict) -> str:
    evidence = report["relevance_evidence"]
    terms = list(dict.fromkeys(
        evidence["caption_title_terms"] + evidence["caption_summary_terms"]
        + evidence["link_title_terms"] + evidence["link_summary_terms"]
        + evidence["credit_title_terms"] + evidence["credit_summary_terms"]
    ))
    if terms:
        fields = []
        if evidence["caption_title_terms"] or evidence["caption_summary_terms"]:
            fields.append("caption")
        if evidence["link_title_terms"] or evidence["link_summary_terms"]:
            fields.append("source link")
        if evidence["credit_title_terms"] or evidence["credit_summary_terms"]:
            fields.append("credit")
        if candidate.provenance_type == "source_article":
            prefix = ("no Kagi story-level image was supplied; using source-article fallback"
                      if preferred["provenance_type"] == "source_article" else
                      "preferred Kagi story-level image was unavailable; using source-article fallback")
            return prefix + " via " + ", ".join(fields) + ": " + ", ".join(terms)
        if candidate.source_url != preferred["url"]:
            return ("preferred image was unavailable; fallback matches story metadata via "
                    + ", ".join(fields) + ": " + ", ".join(terms))
        return ("best-matching Kagi story-level image via " + ", ".join(fields) + ": "
                + ", ".join(terms))
    if candidate.source_url != preferred["url"]:
        return "preferred image was unavailable; using the next cached candidate"
    if candidate.provenance_type == "story_primary":
        return "no story-specific metadata match; primary image wins the stable tie"
    if candidate.provenance_type == "story_secondary":
        return "no story-specific metadata match; secondary image is the available story image"
    return "no usable Kagi story-level image; using the strongest source-article fallback"


def capture_selected_images(snapshot: Path, selected_stories: Iterable[Story]) -> tuple[dict, ...]:
    """Download only selected Kagi-supplied images; persist successes and failures for replay."""
    root = Path(snapshot)
    selected_list = tuple(selected_stories)
    corpus = load_snapshot(root)
    urls = {image.source_url for story in selected_list for image in story.image_candidates}
    stories = [story for story in corpus.stories
               if any(image.source_url in urls for image in story.image_candidates)]
    known_ids = {story.id for story in stories}
    for story in selected_list:
        if story.id not in known_ids and story.image_candidates:
            stories.append(story)
            known_ids.add(story.id)
    entries = _read_image_cache(root)
    timeout = httpx.Timeout(20.0, connect=5.0)
    diagnostics = []
    with httpx.Client(timeout=timeout, follow_redirects=False,
                      headers={"User-Agent": "kaagu/0.1", "Accept": "image/jpeg, image/png, image/webp"}) as client:
        for story in stories:
            attempts = []
            chosen_url = None
            for candidate in story.image_candidates:
                url = _safe_image_url(candidate.source_url)
                if not url:
                    entries[candidate.source_url] = {"status": "failed", "reason": "rejected image URL"}
                    _write_image_cache(root, entries)
                    attempts.append({"url": candidate.source_url, "status": "rejected"})
                    continue
                entry = entries.get(url)
                if entry and entry.get("status") == "embedded":
                    chosen_url = url
                    attempts.append({"url": url, "status": "cached"})
                    break
                if entry and entry.get("status") == "failed":
                    attempts.append({"url": url, "status": "cached_failure",
                                     "reason": entry.get("reason", "download failed")})
                    continue
                try:
                    with client.stream("GET", url) as response:
                        response.raise_for_status()
                        length = response.headers.get("content-length")
                        if length and length.isdigit() and int(length) > MAX_DOWNLOAD_BYTES:
                            raise ValueError("image response exceeded size limit")
                        body = bytearray()
                        for chunk in response.iter_bytes():
                            body.extend(chunk)
                            if len(body) > MAX_DOWNLOAD_BYTES:
                                raise ValueError("image response exceeded size limit")
                        image, optimization_attempts = _prepare_kagi_image(
                            candidate, bytes(body), response.headers.get("content-type", ""),
                        )
                    digest = _sha256(image.data)
                    suffix = "jpg" if image.media_type == "image/jpeg" else "png"
                    relative = Path("image-cache") / f"{digest}.{suffix}"
                    target = root / relative
                    if not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        temporary = target.with_suffix(target.suffix + ".tmp")
                        temporary.write_bytes(image.data)
                        temporary.replace(target)
                    entries[url] = {
                        "status": "embedded", "path": relative.as_posix(), "sha256": digest,
                        "media_type": image.media_type, "width": image.width, "height": image.height,
                        "optimization_attempts": optimization_attempts,
                    }
                    _write_image_cache(root, entries)
                    chosen_url = url
                    attempts.append({"url": url, "status": "embedded", "sha256": digest})
                    break
                except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError,
                        UnidentifiedImageError) as error:
                    reason = safe_error(error)
                    entries[url] = {"status": "failed", "reason": reason}
                    _write_image_cache(root, entries)
                    attempts.append({"url": url, "status": "failed", "reason": reason})
            diagnostics.append({
                "story_id": story.id, "status": "embedded" if chosen_url else (
                    "failed" if story.image_candidates else "not_supplied"),
                "selected_url": chosen_url, "attempts": attempts,
            })
    return tuple(diagnostics)


def image_cache_diagnostic(snapshot: Path, story: Story) -> dict:
    entries = _read_image_cache(Path(snapshot))
    evaluations = [_image_candidate_report(story, candidate, entries)
                   for candidate in story.image_candidates]
    preferred = evaluations[0] if evaluations else None
    for candidate in story.image_candidates:
        entry = entries.get(candidate.source_url)
        if entry and entry.get("status") == "embedded":
            evaluation = next(row for row in evaluations if row["url"] == candidate.source_url)
            failed_before = []
            for previous in story.image_candidates:
                if previous.source_url == candidate.source_url:
                    break
                failed = entries.get(previous.source_url)
                if failed and failed.get("status") == "failed":
                    failed_before.append({"url": previous.source_url,
                                         "reason": failed.get("reason", "download failed")})
            return {
                "status": "embedded", "url": candidate.source_url,
                "provenance_type": candidate.provenance_type,
                "source_page_url": candidate.source_page_url,
                "caption": candidate.caption, "credit": candidate.credit,
                "sha256": entry.get("sha256"), "cache_path": entry.get("path"),
                "optimization_attempts": entry.get("optimization_attempts", 1),
                "candidate_evaluations": evaluations,
                "preferred_candidate": preferred,
                "selected_candidate": evaluation,
                "selection_reason": _image_selection_reason(candidate, evaluation, preferred),
                "prior_failures": failed_before,
            }
    failures = [
        {"url": candidate.source_url, "reason": entries[candidate.source_url].get("reason", "download failed")}
        for candidate in story.image_candidates
        if candidate.source_url in entries and entries[candidate.source_url].get("status") == "failed"
    ]
    pending = [row for row in evaluations if row["cache_status"] == "pending"]
    return {
        "status": ("not_supplied" if not story.image_candidates else
                   "pending" if pending else "failed"),
        "attempted": failures,
        "candidate_evaluations": evaluations,
        "preferred_candidate": preferred,
        "selected_candidate": None,
        "selection_reason": (
            "no Kagi image candidate was supplied" if not story.image_candidates else
            f"{len(failures)} candidate(s) failed; remaining candidates are pending capture"
            if pending and failures else
            "preferred candidate is pending capture" if pending else
            "all supplied image candidates failed; story remains publishable"
        ),
    }


def stories_needing_images(snapshot: Path, stories: Iterable[Story]) -> tuple[Story, ...]:
    entries = _read_image_cache(Path(snapshot))
    pending = []
    for story in stories:
        if not story.image_candidates:
            continue
        for candidate in story.image_candidates:
            entry = entries.get(candidate.source_url)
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
        return [part.strip() for part in value if isinstance(part, str) and part.strip()]
    return []


def _add_source(
    items: dict[str, Item], url: object, *, title: object = None, domain: object = None,
    author: object = None, published: object = None, seen_at: datetime,
) -> Item | None:
    canonical = canonical_source_url(url)
    if canonical is None:
        return None
    parts = urlsplit(canonical)
    host = (str(domain).strip().lower() if isinstance(domain, str) and domain.strip()
            else (parts.hostname or "").lower())
    key = _sha256(canonical.encode())
    existing = items.get(key)
    if existing:
        return existing
    published_at = _parse_datetime(published)
    item = Item(
        key=key, source_id=host, source_name=host or "Source", source_priority=0,
        source_item_id=canonical, canonical_url=canonical,
        title=str(title).strip() if isinstance(title, str) and title.strip() else host or canonical,
        author=author.strip() if isinstance(author, str) and author.strip() else None,
        published_at=published_at, first_seen_at=seen_at, body_xhtml="",
        has_full_feed_content=False, estimated_reading_minutes=0,
    )
    items[key] = item
    return item


def _citation_text(text: str, by_domain: dict[str, list[Item]]) -> tuple[str, tuple[StoryCitation, ...]]:
    output: list[str] = []
    citations: list[StoryCitation] = []
    cursor = 0
    length = 0
    for match in _CITATION.finditer(text):
        prefix = text[cursor:match.start()]
        output.append(prefix)
        length += len(prefix)
        domain, number = match.group(1).lower(), int(match.group(2))
        bare = domain.removeprefix("www.")
        candidates = by_domain.get(domain) or by_domain.get(bare) or []
        if not candidates:
            prefix_matches = [
                rows for key, rows in by_domain.items()
                if key.startswith(bare + ".")
            ]
            if len(prefix_matches) == 1:
                candidates = prefix_matches[0]
        if 1 <= number <= len(candidates):
            citations.append(StoryCitation(candidates[number - 1].key, length))
        else:
            literal = match.group(0)
            output.append(literal)
            length += len(literal)
        cursor = match.end()
    output.append(text[cursor:])
    return "".join(output), tuple(citations)


def _content_block(
    kind: str, text: str, *, heading: str | None = None, display_date: str | None = None,
    iso_date: str | None = None, citations: tuple[StoryCitation, ...] = (),
) -> StoryContentBlock:
    if kind not in _VALID_KINDS:
        raise ValueError(f"unsupported Story content kind: {kind}")
    return StoryContentBlock(kind, text.strip(), heading, display_date, iso_date, citations)


def normalize_story(
    raw: dict, category_id: str, category_name: str, batch_created_at: datetime,
) -> Story | None:
    title = raw.get("title")
    summary = raw.get("short_summary")
    articles = raw.get("articles")
    if not isinstance(title, str) or not title.strip() or not isinstance(summary, str) or not summary.strip():
        return None
    source_items: dict[str, Item] = {}
    by_domain: dict[str, list[Item]] = {}
    for article in articles if isinstance(articles, list) else []:
        if not isinstance(article, dict):
            continue
        item = _add_source(
            source_items, article.get("link"), title=article.get("title"),
            domain=article.get("domain"), author=article.get("author"),
            published=article.get("date"), seen_at=batch_created_at,
        )
        if item:
            domain = str(article.get("domain") or urlsplit(item.canonical_url or "").hostname or "").lower()
            by_domain.setdefault(domain, []).append(item)
            by_domain.setdefault(domain.removeprefix("www."), by_domain[domain])
    if not source_items:
        return None

    blocks: list[StoryContentBlock] = []
    for paragraph in re.split(r"\n\s*\n", summary.strip()):
        text, citations = _citation_text(paragraph, by_domain)
        if text.strip():
            blocks.append(_content_block("summary", text, citations=citations))

    for value in _optional_strings(raw.get("talking_points")):
        text, citations = _citation_text(value, by_domain)
        blocks.append(_content_block("talking_point", text, heading="Talking points", citations=citations))

    timeline = raw.get("timeline")
    if isinstance(timeline, list):
        for entry in timeline:
            if isinstance(entry, dict):
                display_date = str(entry.get("date") or "").strip() or None
                iso_date = str(entry.get("date_iso") or "").strip() or None
                content = entry.get("content")
            elif isinstance(entry, str) and "::" in entry:
                display_date, content = entry.split("::", 1)
                display_date = display_date.strip() or None
                iso_date = None
            else:
                continue
            if isinstance(content, str) and content.strip():
                text, citations = _citation_text(content, by_domain)
                blocks.append(_content_block("timeline", text, heading="Timeline",
                                             display_date=display_date, iso_date=iso_date,
                                             citations=citations))

    perspectives = raw.get("perspectives")
    if isinstance(perspectives, list):
        for perspective in perspectives:
            if not isinstance(perspective, dict) or not isinstance(perspective.get("text"), str):
                continue
            text, cites = _citation_text(perspective["text"], by_domain)
            citations = list(cites)
            refs = perspective.get("sources")
            if isinstance(refs, list):
                for ref in refs:
                    if not isinstance(ref, dict):
                        continue
                    item = _add_source(source_items, ref.get("url"), title=ref.get("name"),
                                       domain=ref.get("name"), seen_at=batch_created_at)
                    if item:
                        citations.append(StoryCitation(item.key, len(text)))
            blocks.append(_content_block("perspective", text, heading="Perspectives",
                                         citations=tuple(citations)))

    fields = (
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
    )
    for key, kind, heading in fields:
        for value in _optional_strings(raw.get(key)):
            text, citations = _citation_text(value, by_domain)
            blocks.append(_content_block(kind, text, heading=heading, citations=citations))

    for key, kind, heading in (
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
    ):
        for value in _optional_strings(raw.get(key)):
            text, citations = _citation_text(value, by_domain)
            blocks.append(_content_block(kind, text, heading=heading, citations=citations))

    quote = raw.get("quote")
    if isinstance(quote, str) and quote.strip():
        attribution = ", ".join(str(raw.get(key)).strip() for key in ("quote_author", "quote_attribution")
                                 if isinstance(raw.get(key), str) and str(raw[key]).strip())
        text, citations = _citation_text(quote, by_domain)
        quote_url = raw.get("quote_source_url")
        if quote_url:
            item = _add_source(source_items, quote_url,
                               title=attribution or raw.get("quote_source_domain"),
                               domain=raw.get("quote_source_domain"), seen_at=batch_created_at)
            if item:
                citations = (*citations, StoryCitation(item.key, len(text)))
        blocks.append(_content_block("quote", text, heading=attribution or None, citations=citations))

    for value in _optional_strings(raw.get("did_you_know")):
        text, citations = _citation_text(value, by_domain)
        blocks.append(_content_block("context", text, heading="Did you know", citations=citations))

    corrections = raw.get("corrections")
    if isinstance(corrections, list):
        for correction in corrections:
            if not isinstance(correction, dict) or not isinstance(correction.get("note"), str):
                continue
            blocks.append(_content_block(
                "context", correction["note"], heading="Correction",
                iso_date=str(correction.get("appliedAt") or "") or None,
            ))

    for block in blocks:
        for citation in block.citations:
            if citation.source_item_key not in source_items:
                raise ValueError(f"content citation has no source Item: {citation.source_item_key}")
    urls = sorted(item.canonical_url for item in source_items.values() if item.canonical_url)
    if not urls or not blocks:
        return None
    story_id = "kaagu:" + _sha256("\n".join(urls).encode())
    topics = [category_name]
    subcategory = raw.get("category")
    if isinstance(subcategory, str) and subcategory.strip() and subcategory.casefold() != category_name.casefold():
        topics.append(subcategory.strip())
    location = raw.get("location")
    provenance = StoryProvenance(
        "kagi-news", str(raw.get("id")) if raw.get("id") else None,
        category_id, category_name,
    )
    story = Story(
        id=story_id, title=title.strip(), source_items=tuple(source_items.values()),
        topics=tuple(topics), locations=(location.strip(),) if isinstance(location, str) and location.strip() else (),
        scope="global", public_importance=1, confidence=2,
        options=(PresentationOption("standard", 1),),
        content_blocks=tuple(blocks), provenance=(provenance,),
        image_candidates=_rank_image_candidates(
            title.strip(), " ".join(block.text for block in blocks if block.kind == "summary"),
            _image_candidates(raw),
        ),
    )
    from ..story_render import rendered_story_cost
    seconds, _ = rendered_story_cost(story)
    return replace(story, options=(PresentationOption("standard", seconds),))


def _strong_overlap(left: set[str], right: set[str]) -> bool:
    shared = len(left & right)
    smaller = min(len(left), len(right))
    return shared >= 2 and smaller > 0 and shared / smaller >= 0.5


def merge_category_duplicates(stories: tuple[Story, ...]) -> tuple[Story, ...]:
    """Merge only records with strong canonical source-URL overlap."""
    parents = list(range(len(stories)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    urls = [{item.canonical_url for item in story.source_items if item.canonical_url}
            for story in stories]
    for i in range(len(stories)):
        for j in range(i + 1, len(stories)):
            if _strong_overlap(urls[i], urls[j]):
                left, right = find(i), find(j)
                if left != right:
                    parents[right] = left
    groups: dict[int, list[Story]] = {}
    for index, story in enumerate(stories):
        groups.setdefault(find(index), []).append(story)
    result = []
    for group in groups.values():
        if len(group) == 1:
            result.append(group[0])
            continue
        representative = max(group, key=lambda s: (
            sum(block.kind != "sources" for block in s.content_blocks),
            sum(len(block.text) for block in s.content_blocks), s.id,
        ))
        source_items = {}
        for story in group:
            for item in story.source_items:
                source_items.setdefault(item.key, item)
        blocks = []
        signatures = set()
        for story in group:
            for block in story.content_blocks:
                key = (block.kind, block.heading, block.text, block.display_date,
                       block.iso_date, block.citations)
                if key not in signatures:
                    signatures.add(key)
                    blocks.append(block)
        topics = tuple(dict.fromkeys(topic for story in group for topic in story.topics))
        locations = tuple(dict.fromkeys(value for story in group for value in story.locations))
        provenance = tuple(dict.fromkeys(value for story in group for value in story.provenance))
        image_candidates = {}
        for story in group:
            for image in story.image_candidates:
                image_candidates.setdefault(image.source_url, image)
        summary = " ".join(block.text for block in blocks if block.kind == "summary")
        image_candidates = _rank_image_candidates(
            representative.title, summary, image_candidates.values(),
        )
        merged_urls = sorted({item.canonical_url for item in source_items.values()
                              if item.canonical_url})
        merged = replace(
            representative,
            id="kaagu:" + _sha256("\n".join(merged_urls).encode()),
            source_items=tuple(source_items.values()), topics=topics, locations=locations,
            content_blocks=tuple(blocks), provenance=provenance,
            image_candidates=image_candidates,
        )
        from ..story_render import rendered_story_cost
        seconds, _ = rendered_story_cost(merged)
        result.append(replace(merged, options=(PresentationOption("standard", seconds),)))
    return tuple(result)
