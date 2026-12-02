"""Bounded direct-source capture and offline replay for Ka’agu."""
from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
import feedparser
import hashlib
import html
import json
from pathlib import Path
import re
import shutil
import tomllib
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

import httpx

from ..http_client import fetch_bytes, safe_error
from ..models import Item, PresentationOption, Story, StoryContentBlock, StoryProvenance
from .adapter import KagiCorpus, canonical_source_url, load_snapshot, merge_category_duplicates

SNAPSHOT_SCHEMA = 1
COMBINED_SCHEMA = 1
_REPO_CONFIG = Path(__file__).resolve().parents[3] / "config" / "kaagu-supplemental.toml"
_PACKAGED_CONFIG = Path(__file__).resolve().with_name("default_supplemental.toml")
DEFAULT_CONFIG = _REPO_CONFIG if _REPO_CONFIG.is_file() else _PACKAGED_CONFIG
PROVIDERS = ("arxiv", "pubmed", "eric", "mit_news", "plos")
_DOI = re.compile(r"10\.\d{4,9}/[^\s<>\"']+", re.I)


@dataclass(frozen=True, slots=True)
class SupplementalSnapshot:
    stories: tuple[Story, ...]
    diagnostics: dict[str, object]


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _normalize_doi(value: object) -> str | None:
    match = _DOI.search(_plain(value))
    return match.group(0).rstrip(".,;:").casefold() if match else None


def _plain(value: object) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"<[^>]*>", " ", text)
    return " ".join(text.split())


def _values(value: object) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        values = value
    elif value is None:
        values = ()
    else:
        values = (value,)
    return tuple(dict.fromkeys(text for item in values if (text := _plain(item))))


def _stable_story_id(provider: str, record_id: str) -> str:
    key = hashlib.sha256(f"{provider}\n{record_id}".encode()).hexdigest()
    return f"kaagu:{provider}:{key}"


def _story(
    provider: str, source_name: str, record_id: str, title: str, url: str,
    captured_at: datetime, *, summary: str = "", published_at: datetime | None = None,
    author: str | None = None, group_id: str, group_label: str,
    record_type: str, metadata: tuple[tuple[str, str], ...] = (),
    topics: tuple[str, ...] = (),
    summary_blocks: tuple[StoryContentBlock, ...] | None = None,
    publication_date_display: str | None = None,
) -> Story | None:
    title = _plain(title)
    canonical = canonical_source_url(url)
    if not record_id or not title or not canonical:
        return None
    source = Item(
        key=f"{provider}:{hashlib.sha256(record_id.encode()).hexdigest()}",
        source_id=provider, source_name=source_name, source_priority=0,
        source_item_id=record_id, canonical_url=canonical, title=title,
        author=_plain(author) or None, published_at=published_at,
        first_seen_at=captured_at, body_xhtml="", has_full_feed_content=False,
        estimated_reading_minutes=1, section=group_label,
        publication_date_display=publication_date_display,
    )
    blocks = summary_blocks if summary_blocks is not None else (
        (StoryContentBlock("summary", _plain(summary)),) if _plain(summary) else ()
    )
    provenance = StoryProvenance(
        provider, record_id, group_id, group_label, canonical, None, captured_at,
        record_type, metadata,
    )
    story = Story(
        _stable_story_id(provider, record_id), title, (source,), topics, (), "global", 1,
        2 if blocks else 1, (PresentationOption("standard", 1),),
        content_blocks=blocks, provenance=(provenance,),
    )
    from ..story_render import rendered_story_cost
    seconds, _ = rendered_story_cost(story)
    return replace(story, options=(PresentationOption("standard", seconds),))


def normalize_arxiv_records(raw: bytes, query_id: str, captured_at: datetime) -> tuple[Story, ...]:
    parsed = feedparser.parse(raw)
    if parsed.bozo and not parsed.entries:
        raise ValueError("arXiv Atom response could not be parsed")
    result = []
    for entry in parsed.entries:
        raw_id = _plain(entry.get("id"))
        match = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#]+)", raw_id, re.I)
        paper_id = re.sub(r"v\d+$", "", match.group(1)) if match else ""
        published = _parse_time(entry.get("published"))
        updated = _parse_time(entry.get("updated"))
        categories = tuple(dict.fromkeys(
            tag.get("term", "") for tag in entry.get("tags", []) if tag.get("term")
        ))
        story = _story(
            "arxiv", "arXiv", paper_id, entry.get("title", ""),
            f"https://arxiv.org/abs/{paper_id}" if paper_id else "", captured_at,
            summary=entry.get("summary", ""), published_at=published,
            author="; ".join(_plain(author.get("name")) for author in entry.get("authors", [])
                              if author.get("name")) or None,
            group_id=query_id, group_label="arXiv preprints", record_type="preprint",
            metadata=tuple((key, value) for key, value in (
                ("categories", ", ".join(categories)),
                ("updated_at", updated.isoformat() if updated else ""),
                ("license_identity", "CC0 1.0"),
                ("license_url", "https://creativecommons.org/publicdomain/zero/1.0/"),
                ("license_status", "arXiv descriptive metadata; abstract included"),
            ) if value), topics=categories,
        )
        if story:
            result.append(story)
    return tuple(result)


def _pubmed_date(node: ET.Element | None) -> datetime | None:
    if node is None:
        return None
    year = _plain(node.findtext("Year") or node.findtext("MedlineDate"))
    match = re.search(r"\b(19|20)\d{2}\b", year)
    if not match:
        return None
    month = _plain(node.findtext("Month"))
    day = _plain(node.findtext("Day"))
    month_number = 1
    if month:
        try:
            month_number = int(month)
        except ValueError:
            try:
                month_number = datetime.strptime(month[:3], "%b").month
            except ValueError:
                month_number = 1
    try:
        return datetime(int(match.group()), month_number, int(day or 1), tzinfo=UTC)
    except ValueError:
        return datetime(int(match.group()), 1, 1, tzinfo=UTC)


def _pubmed_date_display(node: ET.Element | None) -> str | None:
    if node is None:
        return None
    year_text = _plain(node.findtext("Year") or node.findtext("MedlineDate"))
    match = re.search(r"\b(19|20)\d{2}\b", year_text)
    if not match:
        return None
    year = int(match.group())
    month_text = _plain(node.findtext("Month"))
    if month_text:
        try:
            month = int(month_text)
        except ValueError:
            try:
                month = datetime.strptime(month_text[:3], "%b").month
            except ValueError:
                return str(year)
        if not 1 <= month <= 12:
            return str(year)
        months = ("January", "February", "March", "April", "May", "June",
                  "July", "August", "September", "October", "November", "December")
        day_text = _plain(node.findtext("Day"))
        if day_text:
            try:
                day = int(day_text)
                datetime(year, month, day)
            except ValueError:
                return f"{months[month - 1]} {year}"
            return f"{day} {months[month - 1]} {year}"
        return f"{months[month - 1]} {year}"
    return str(year)


_ABSTRACT_LABELS = (
    "Background", "Objective", "Purpose", "Importance", "Methods", "Design",
    "Participants", "Intervention", "Results", "Findings", "Conclusions",
)
_ABSTRACT_LABEL = re.compile(r"(" + "|".join(_ABSTRACT_LABELS) + r")\s*:", re.I)


def _pubmed_abstract_sections(text: str) -> tuple[tuple[str | None, str], ...]:
    """Split only explicit PubMed structured-abstract labels; leave prose intact otherwise."""
    matches = []
    for match in _ABSTRACT_LABEL.finditer(text):
        label = match.group(1)
        if not (label.isupper() or label[0].isupper()):
            continue
        prefix = text[:match.start()].rstrip()
        if prefix and prefix[-1] not in ".!?":
            continue
        matches.append(match)
    if not matches or matches[0].start() != 0:
        return ((None, text),) if text else ()
    sections = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end():end].strip()
        if body:
            sections.append((match.group(1), body))
    return tuple(sections) or ((None, text),)


def normalize_pubmed_records(raw: bytes, captured_at: datetime) -> tuple[Story, ...]:
    root = ET.fromstring(raw)
    result = []
    for article in root.findall(".//PubmedArticle"):
        pmid = _plain(article.findtext(".//PMID"))
        article_node = article.find(".//Article")
        if article_node is None:
            continue
        title = _plain("".join(article_node.find("ArticleTitle").itertext())
                       if article_node.find("ArticleTitle") is not None else "")
        abstract_blocks = []
        for part in article_node.findall("./Abstract/AbstractText"):
            text = _plain("".join(part.itertext()))
            label = _plain(part.get("Label"))
            if text:
                if label:
                    text = re.sub(r"^" + re.escape(label) + r"\s*:\s*", "", text, count=1, flags=re.I)
                    abstract_blocks.append(StoryContentBlock("summary", text, heading=label))
                else:
                    abstract_blocks.extend(
                        StoryContentBlock("summary", body, heading=section)
                        for section, body in _pubmed_abstract_sections(text)
                    )
        author_names = []
        for author in article_node.findall("./AuthorList/Author"):
            name = _plain(author.findtext("CollectiveName") or " ".join(filter(None, (
                author.findtext("ForeName"), author.findtext("LastName"),
            ))))
            if name:
                author_names.append(name)
        journal = _plain(article_node.findtext("./Journal/Title"))
        types = tuple(_plain(node.text) for node in article_node.findall("./PublicationTypeList/PublicationType")
                      if _plain(node.text))
        pub_date = article_node.find("./Journal/JournalIssue/PubDate")
        published = _pubmed_date(pub_date)
        publication_date_display = (
            _pubmed_date_display(article_node.find("./ArticleDate"))
            or _pubmed_date_display(pub_date)
        )
        doi = next((normalized for node in article_node.findall("./ELocationID")
                    if node.get("EIdType", "").casefold() == "doi"
                    if (normalized := _normalize_doi("".join(node.itertext())))), None)
        if not doi:
            doi = next((normalized for node in article.findall(".//ArticleId")
                        if node.get("IdType", "").casefold() == "doi"
                        if (normalized := _normalize_doi("".join(node.itertext())))), None)
        record_type = "; ".join(types) or "PubMed record"
        story = _story(
            "pubmed", "PubMed", pmid, title, f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
            captured_at, published_at=published,
            author="; ".join(author_names) or None, group_id="pubmed", group_label="PubMed",
            record_type=record_type,
            metadata=tuple((key, value) for key, value in (
                ("journal", journal), ("publication_types", "; ".join(types)),
                ("publication_date_display", publication_date_display or ""),
                ("doi", doi or ""),
            ) if value),
            summary_blocks=tuple(abstract_blocks),
            publication_date_display=publication_date_display,
        )
        if story:
            result.append(story)
    return tuple(result)


def normalize_eric_records(raw: bytes, query_id: str, captured_at: datetime) -> tuple[Story, ...]:
    payload = json.loads(raw)
    response = payload.get("response", payload) if isinstance(payload, dict) else {}
    docs = response.get("docs", response.get("records", [])) if isinstance(response, dict) else []
    if not isinstance(docs, list):
        raise ValueError("ERIC response has no records list")
    result = []
    for record in docs:
        if not isinstance(record, dict):
            continue
        record_id = _plain(record.get("id"))
        title = _plain(record.get("title"))
        url = f"https://eric.ed.gov/?id={record_id}" if record_id else ""
        year_text = _values(record.get("publicationdateyear"))
        year = next((int(value[:4]) for value in year_text if re.match(r"^(19|20)\d{2}", value)), None)
        peer = record.get("peerreviewed")
        peer_value = _plain(peer) if peer is not None else ""
        publication_types = _values(record.get("publicationtype"))
        subjects = _values(record.get("subject"))
        publication_display = str(year) if year else None
        record_created = _plain(record.get("datecreated")) or None
        indexing_date = next((_plain(record.get(key)) for key in ("dateadded", "indexdate")
                              if _plain(record.get(key))), None)
        abstractor = "; ".join(_values(record.get("abstractor")))
        rights = "; ".join(_values(record.get("rights")))
        copyright_notice = "; ".join(_values(record.get("copyright")))
        license = "; ".join(_values(record.get("license")))
        story = _story(
            "eric", "ERIC", record_id, title, url, captured_at,
            summary=record.get("description", ""),
            author="; ".join(_values(record.get("author"))) or None,
            group_id=query_id, group_label="ERIC education research",
            record_type="; ".join(publication_types) or "ERIC record",
            metadata=tuple((key, value) for key, value in (
                ("peerreviewed", peer_value), ("publication_types", "; ".join(publication_types)),
                ("subjects", "; ".join(subjects)), ("supplied_url", _plain(record.get("url"))),
                ("publication_date_display", publication_display or ""),
                ("publication_date_precision", "year" if year else ""),
                ("indexing_date", indexing_date or ""),
                ("record_created_date", record_created or ""), ("abstractor", abstractor),
                ("record_rights", rights), ("record_copyright_notice", copyright_notice),
                ("record_license", license),
                ("abstract_reuse_status", "license_metadata_present" if license else "not_established"),
            ) if value), topics=subjects,
            publication_date_display=publication_display,
        )
        if story:
            result.append(story)
    return tuple(result)


def normalize_mit_rss(raw: bytes, captured_at: datetime) -> tuple[Story, ...]:
    parsed = feedparser.parse(raw)
    if parsed.bozo and not parsed.entries:
        raise ValueError("MIT Robotics RSS could not be parsed")
    result = []
    for entry in parsed.entries:
        url = _plain(entry.get("link"))
        record_id = _plain(entry.get("id") or entry.get("guid") or url)
        raw_date = entry.get("published") or entry.get("updated")
        published = _parse_time(raw_date)
        parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
        if published is None and parsed_time:
            published = datetime(*parsed_time[:6], tzinfo=UTC)
        authors = tuple(_plain(author.get("name")) for author in entry.get("authors", [])
                        if isinstance(author, dict) and author.get("name"))
        authors = authors or _values(entry.get("author"))
        categories = tuple(dict.fromkeys(
            _plain(tag.get("term")) for tag in entry.get("tags", []) if tag.get("term")
        ))
        story = _story(
            "mit_news", "MIT News", record_id, entry.get("title", ""), url, captured_at,
            summary=entry.get("summary", ""), published_at=published,
            author="; ".join(authors) or None, group_id="robotics", group_label="MIT News · Robotics",
            record_type="institutional_news",
            metadata=(tuple(("feed_category", category) for category in categories)),
            topics=categories or ("Robotics",),
        )
        if story:
            result.append(story)
    return tuple(result)


def _date_precision(value: str) -> str | None:
    value = value.strip()
    if re.fullmatch(r"\d{4}", value):
        return "year"
    if re.fullmatch(r"\d{4}-\d{2}", value):
        return "month"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "day"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T.*", value):
        return "second"
    return None


def _date_label(value: str, precision: str | None) -> str | None:
    if not precision:
        return None
    if precision == "year":
        return value[:4]
    if precision == "month":
        try:
            return datetime.strptime(value, "%Y-%m").strftime("%B %Y")
        except ValueError:
            return value
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value[:10]
    return f"{parsed.day} {parsed.strftime('%B %Y')}"


def _plos_abstract(value: object, authors: tuple[str, ...]) -> str:
    abstract = _plain(value)
    byline = "by " + ", ".join(authors)
    if authors and abstract.casefold().startswith(byline.casefold()):
        return abstract[len(byline):].lstrip(" .:;\t")
    return abstract


def normalize_plos_records(
    raw: bytes, source_id: str, journal: str, captured_at: datetime, max_entries: int,
) -> tuple[Story, ...]:
    parsed = feedparser.parse(raw)
    if parsed.bozo and not parsed.entries:
        raise ValueError("PLOS Atom response could not be parsed")
    result = []
    for entry in parsed.entries[:max_entries]:
        links = entry.get("links", [])
        article_url = next((_plain(link.get("href")) for link in links
                            if link.get("rel") == "alternate" and link.get("href")), "")
        article_url = article_url or _plain(entry.get("link"))
        doi = _normalize_doi(entry.get("prism_doi") or entry.get("doi") or entry.get("id"))
        if not article_url and doi:
            article_url = f"https://doi.org/{doi}"
        record_id = doi or canonical_source_url(article_url) or ""
        publication_raw = _plain(entry.get("published"))
        publication_precision = _date_precision(publication_raw)
        published = _parse_time(publication_raw)
        updated = _parse_time(entry.get("updated"))
        authors = tuple(_plain(author.get("name")) for author in entry.get("authors", [])
                        if isinstance(author, dict) and author.get("name"))
        categories = tuple(dict.fromkeys(
            _plain(tag.get("term")) for tag in entry.get("tags", [])
            if isinstance(tag, dict) and tag.get("term")
        ))
        rights = _plain(entry.get("rights"))
        license_link = next((_plain(link.get("href")) for link in links
                             if link.get("rel") == "license" and link.get("href")), "")
        if rights or license_link:
            license_identity = rights or license_link
            license_url = license_link or ""
            license_status = "record_metadata"
        else:
            # shortcut: Atom may omit article-specific exceptions; recheck a source record if the publisher policy changes.
            license_identity = "CC BY 4.0 (PLOS publisher default; no exception supplied in feed)"
            license_url = "https://creativecommons.org/licenses/by/4.0/"
            license_status = "publisher_default_record_exception_unchecked"
        record_type = "; ".join(categories) or "PLOS journal article"
        metadata = tuple((key, value) for key, value in (
            ("doi", doi or ""), ("journal", journal),
            ("publication_date_display", _date_label(publication_raw, publication_precision) or ""),
            ("publication_date_precision", publication_precision or ""),
            ("publication_date_source", "Atom published" if published else ""),
            ("publication_date_raw", publication_raw),
            ("updated_at", updated.isoformat() if updated else ""),
            ("license_identity", license_identity), ("license_url", license_url),
            ("license_status", license_status),
            ("feed_categories", "; ".join(categories)),
        ) if value)
        story = _story(
            "plos", journal, record_id, entry.get("title", ""), article_url, captured_at,
            summary=_plos_abstract(entry.get("summary", ""), authors), published_at=published,
            author="; ".join(authors) or None, group_id=source_id, group_label=journal,
            record_type=record_type, metadata=metadata, topics=categories,
            publication_date_display=_date_label(publication_raw, publication_precision),
        )
        if story:
            result.append(story)
    return tuple(result)


def _count_records(provider: str, kind: str, raw: bytes) -> int:
    try:
        if provider == "arxiv":
            return len(feedparser.parse(raw).entries)
        if provider == "pubmed":
            return len(ET.fromstring(raw).findall(".//PubmedArticle")) if kind == "efetch" else 0
        if provider == "eric":
            payload = json.loads(raw)
            response = payload.get("response", payload)
            return len(response.get("docs", response.get("records", [])))
        if provider == "mit_news":
            return len(feedparser.parse(raw).entries)
        if provider == "plos":
            return len(feedparser.parse(raw).entries)
    except (ET.ParseError, ValueError, TypeError, AttributeError):
        return 0
    return 0


def _load_config(path: Path) -> dict:
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    days = int(config.get("date_window_days", 0))
    size = int(config.get("max_response_bytes", 0))
    arxiv = config.get("arxiv", {})
    pubmed = config.get("pubmed", {})
    eric = config.get("eric", {})
    plos = config.get("plos", {})
    if not 1 <= days <= 90 or not 1024 <= size <= 10_000_000:
        raise ValueError("supplemental capture window/response size is outside bounds")
    if not 1 <= int(arxiv.get("max_results_per_query", 0)) <= 50 or len(arxiv.get("queries", [])) > 5:
        raise ValueError("arXiv query count/result limit is outside bounds")
    if not 1 <= int(pubmed.get("max_results", 0)) <= 100:
        raise ValueError("PubMed result limit is outside bounds")
    if not 1 <= int(eric.get("max_results_per_query", 0)) <= 50 or len(eric.get("queries", [])) > 5:
        raise ValueError("ERIC query count/result limit is outside bounds")
    if not 1 <= int(eric.get("publication_years", 0)) <= 5:
        raise ValueError("ERIC publication-year window is outside bounds")
    if (not 1 <= int(plos.get("max_entries_per_source", 0)) <= 50
            or not 1 <= len(plos.get("sources", [])) <= 5):
        raise ValueError("PLOS feed count/entry limit is outside bounds")
    if any(not source.get("id") or not source.get("name") or not source.get("feed_url", "").startswith("https://")
           for source in plos["sources"]):
        raise ValueError("PLOS sources require an ID, name and HTTPS Atom feed URL")
    return config


def _request_url(endpoint: str, params: dict[str, object]) -> str:
    return endpoint + "?" + urlencode(params)


async def _fetch(
    client: httpx.AsyncClient, sem: asyncio.Semaphore, root: Path,
    responses: list[dict[str, object]], provider: str, query_id: str, kind: str,
    endpoint: str, params: dict[str, object], limit: int, *, record_limit: int | None = None,
    source_name: str | None = None,
) -> bytes | None:
    url = _request_url(endpoint, params)
    request: dict[str, object] = {"provider": provider, "query_id": query_id, "kind": kind, "url": url}
    if record_limit is not None:
        request["record_limit"] = record_limit
    if source_name is not None:
        request["source_name"] = source_name
    try:
        raw, headers, status = await fetch_bytes(client, sem, url, limit)
        index = len(responses)
        relative = Path("raw") / f"{index:03d}-{provider}-{query_id}-{kind}.dat"
        (root / relative).write_bytes(raw)
        request.update({
            "path": relative.as_posix(), "sha256": _sha256(raw), "status": status,
            "content_type": headers.get("content-type", ""),
            "raw_record_count": _count_records(provider, kind, raw),
        })
        responses.append(request)
        return raw
    except (httpx.HTTPError, OSError, ValueError) as error:
        request["error"] = safe_error(error)
        request["raw_record_count"] = 0
        responses.append(request)
        return None


async def _capture(
    destination: Path, config: dict, captured_at: datetime, request_delay: float,
    providers: tuple[str, ...] = PROVIDERS,
) -> None:
    staging = destination.with_name(destination.name + ".tmp")
    staging.mkdir(parents=True)
    (staging / "raw").mkdir()
    responses: list[dict[str, object]] = []
    limit = int(config["max_response_bytes"])
    start_day = (captured_at.date() - timedelta(days=int(config["date_window_days"]))).strftime("%Y%m%d")
    end_day = captured_at.date().strftime("%Y%m%d")
    timeout = httpx.Timeout(30.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                 headers={"User-Agent": "kaagu/0.1 (personal research digest)"}) as client:
        sem = asyncio.Semaphore(1)
        arxiv = config["arxiv"]
        for index, query in enumerate(arxiv["queries"] if "arxiv" in providers else ()):
            if index and request_delay:
                await asyncio.sleep(request_delay)
            search = f"({query['search']}) AND submittedDate:[{start_day}0000 TO {end_day}2359]"
            await _fetch(client, sem, staging, responses, "arxiv", query["id"], "query",
                         arxiv["endpoint"], {
                             "search_query": search,
                             "start": 0,
                             "max_results": int(arxiv["max_results_per_query"]),
                             "sortBy": "submittedDate", "sortOrder": "descending",
                         }, limit)

        pubmed = config["pubmed"]
        search_raw = None
        if "pubmed" in providers:
            search_raw = await _fetch(client, sem, staging, responses, "pubmed", "research", "esearch",
                                      pubmed["endpoint"] + "/esearch.fcgi", {
                                          "db": "pubmed", "term": pubmed["search"], "retmode": "json",
                                          "retmax": int(pubmed["max_results"]), "datetype": "pdat",
                                          "mindate": start_day[:4] + "/" + start_day[4:6] + "/" + start_day[6:],
                                          "maxdate": end_day[:4] + "/" + end_day[4:6] + "/" + end_day[6:],
                                          "tool": "kaagu",
                                      }, limit)
        if search_raw:
            try:
                identifiers = json.loads(search_raw).get("esearchresult", {}).get("idlist", [])
            except (json.JSONDecodeError, AttributeError):
                identifiers = []
            if identifiers:
                await _fetch(client, sem, staging, responses, "pubmed", "research", "efetch",
                             pubmed["endpoint"] + "/efetch.fcgi", {
                                 "db": "pubmed", "id": ",".join(str(value) for value in identifiers),
                                 "retmode": "xml", "tool": "kaagu",
                             }, limit)

        eric = config["eric"]
        for query in (eric["queries"] if "eric" in providers else ()):
            first_year = captured_at.year - int(eric["publication_years"]) + 1
            search = f'({query["search"]}) AND publicationdateyear:[{first_year} TO {captured_at.year}]'
            await _fetch(client, sem, staging, responses, "eric", query["id"], "query",
                         eric["endpoint"], {
                             "search": search, "format": "json", "rows": int(eric["max_results_per_query"]),
                             "start": 0,
                         }, limit)

        if "mit_news" in providers:
            await _fetch(client, sem, staging, responses, "mit_news", "robotics", "feed",
                         config["mit_news"]["feed_url"], {}, limit)
        plos = config["plos"]
        for index, source in enumerate(plos["sources"] if "plos" in providers else ()):
            if index and request_delay:
                await asyncio.sleep(request_delay)
            await _fetch(client, sem, staging, responses, "plos", source["id"], "feed",
                         source["feed_url"], {}, limit,
                         record_limit=int(plos["max_entries_per_source"]), source_name=source["name"])

    stories: list[Story] = []
    for response in responses:
        path = response.get("path")
        if not path:
            continue
        raw = (staging / str(path)).read_bytes()
        provider, kind, query_id = str(response["provider"]), str(response["kind"]), str(response["query_id"])
        if provider == "arxiv":
            stories.extend(normalize_arxiv_records(raw, query_id, captured_at))
        elif provider == "pubmed" and kind == "efetch":
            stories.extend(normalize_pubmed_records(raw, captured_at))
        elif provider == "eric":
            stories.extend(normalize_eric_records(raw, query_id, captured_at))
        elif provider == "mit_news":
            stories.extend(normalize_mit_rss(raw, captured_at))
        elif provider == "plos":
            source = next(row for row in config["plos"]["sources"] if row["id"] == query_id)
            stories.extend(normalize_plos_records(
                raw, query_id, source["name"], captured_at,
                int(config["plos"]["max_entries_per_source"]),
            ))
    unique = _deduplicate_provider_records(tuple(stories))
    raw_counts = Counter()
    for response in responses:
        raw_counts[str(response["provider"])] += int(response.get("raw_record_count", 0))
    unique_counts = Counter(
        provider for story in unique for provider in
        {provenance.source_system for provenance in story.provenance}
    )
    request_counts = Counter(str(response["provider"]) for response in responses)
    provider_stats = {
        provider: {
            "requests": request_counts[provider],
            "raw_records": raw_counts[provider],
            "records_after_provider_dedupe": unique_counts[provider],
            "failed_requests": sum(1 for row in responses
                                   if row["provider"] == provider and row.get("error")),
            "request_errors": [row["error"] for row in responses
                               if row["provider"] == provider and row.get("error")],
        }
        for provider in providers
    }
    manifest = {
        "schema": SNAPSHOT_SCHEMA, "kind": "kaagu-supplemental-sources",
        "captured_at": captured_at.isoformat(), "date_window_days": int(config["date_window_days"]),
        "config_sha256": _sha256(_json_bytes(config)), "responses": responses,
        "providers": provider_stats,
        "configured_providers": list(providers),
    }
    (staging / "manifest.json").write_bytes(_json_bytes(manifest))
    staging.rename(destination)


def capture_supplemental_snapshot(
    kagi_snapshot: Path, *, config_path: Path = DEFAULT_CONFIG,
    captured_at: datetime | None = None, request_delay: float = 3.0,
) -> Path:
    """Capture configured direct sources beside one Kagi snapshot."""
    root = Path(kagi_snapshot)
    destination = root / "supplemental"
    combined_manifest = root / "combined_manifest.json"
    if not (root / "manifest.json").is_file():
        raise ValueError("capture Kagi before adding supplemental source responses")
    if destination.exists() or combined_manifest.exists():
        raise FileExistsError(f"combined snapshot already exists: {root}")
    captured = captured_at or datetime.now(UTC)
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=UTC)
    config = _load_config(Path(config_path))
    root.mkdir(parents=True, exist_ok=True)
    staging = destination.with_name(destination.name + ".tmp")
    try:
        asyncio.run(_capture(destination, config, captured.astimezone(UTC), request_delay))
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    direct_manifest = destination / "manifest.json"
    combined = {
        "schema": COMBINED_SCHEMA, "kind": "kaagu-combined-corpus",
        "kagi_manifest_sha256": _sha256((root / "manifest.json").read_bytes()),
        "supplemental_path": "supplemental",
        "supplemental_manifest_sha256": _sha256(direct_manifest.read_bytes()),
        "providers": list(PROVIDERS),
    }
    manifest_tmp = combined_manifest.with_suffix(".json.tmp")
    manifest_tmp.write_bytes(_json_bytes(combined))
    manifest_tmp.replace(combined_manifest)
    return root


def capture_standalone_supplemental_snapshot(
    destination: Path, *, config_path: Path = DEFAULT_CONFIG,
    captured_at: datetime | None = None, request_delay: float = 3.0,
    providers: tuple[str, ...] = PROVIDERS,
) -> Path:
    """Capture direct providers without requiring a Kagi snapshot."""
    if not providers or len(set(providers)) != len(providers) or set(providers) - set(PROVIDERS):
        raise ValueError("standalone capture needs unique supported providers")
    if destination.exists():
        raise FileExistsError(f"snapshot destination already exists: {destination}")
    captured = captured_at or datetime.now(UTC)
    if captured.tzinfo is None:
        captured = captured.replace(tzinfo=UTC)
    config = _load_config(Path(config_path))
    try:
        asyncio.run(_capture(destination, config, captured.astimezone(UTC), request_delay, providers))
    except BaseException:
        staging = destination.with_name(destination.name + ".tmp")
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return destination


def _deduplicate_provider_records(stories: tuple[Story, ...]) -> tuple[Story, ...]:
    unique: dict[tuple[str, str], Story] = {}
    order: list[tuple[str, str]] = []
    for story in stories:
        provenance = story.provenance[0]
        key = (provenance.source_system, provenance.record_id or story.id)
        previous = unique.get(key)
        if previous is None:
            unique[key] = story
            order.append(key)
        else:
            prov = tuple(dict.fromkeys((*previous.provenance, *story.provenance)))
            unique[key] = replace(previous, provenance=prov)
    return tuple(unique[key] for key in order)


def load_supplemental_snapshot(path: Path) -> SupplementalSnapshot:
    root = Path(path)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != SNAPSHOT_SCHEMA or manifest.get("kind") != "kaagu-supplemental-sources":
        raise ValueError("unsupported Ka’agu supplemental snapshot")
    captured_at = _parse_time(manifest.get("captured_at"))
    if captured_at is None:
        raise ValueError("supplemental snapshot has no capture timestamp")
    stories: list[Story] = []
    for response in manifest.get("responses", []):
        relative = Path(str(response.get("path") or ""))
        if not response.get("path"):
            continue
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("supplemental response path is unsafe")
        raw = (root / relative).read_bytes()
        if _sha256(raw) != response.get("sha256"):
            raise ValueError(f"supplemental checksum mismatch: {relative}")
        provider, kind, query_id = str(response["provider"]), str(response["kind"]), str(response["query_id"])
        if provider == "arxiv":
            stories.extend(normalize_arxiv_records(raw, query_id, captured_at))
        elif provider == "pubmed" and kind == "efetch":
            stories.extend(normalize_pubmed_records(raw, captured_at))
        elif provider == "eric":
            stories.extend(normalize_eric_records(raw, query_id, captured_at))
        elif provider == "mit_news":
            stories.extend(normalize_mit_rss(raw, captured_at))
        elif provider == "plos":
            stories.extend(normalize_plos_records(
                raw, query_id, str(response.get("source_name") or query_id), captured_at,
                int(response.get("record_limit", 50)),
            ))
    unique = _deduplicate_provider_records(tuple(stories))
    diagnostics = {
        "captured_at": captured_at.isoformat(),
        "providers": manifest.get("providers", {}),
        "story_counts_after_dedupe": dict(Counter(
            provider for story in unique for provider in
            {provenance.source_system for provenance in story.provenance}
        )),
        "requests": manifest.get("responses", []),
    }
    return SupplementalSnapshot(unique, diagnostics)


def _provider_and_urls(story: Story) -> tuple[set[str], set[str]]:
    providers = {entry.source_system for entry in story.provenance}
    urls = {url for item in story.source_items if (url := canonical_source_url(item.canonical_url))}
    return providers, urls


def _story_doi(story: Story) -> str | None:
    for provenance in story.provenance:
        doi = _normalize_doi(dict(provenance.record_metadata).get("doi"))
        if doi:
            return doi
    return None


def _merge_exact_doi_duplicates(stories: tuple[Story, ...]) -> tuple[tuple[Story, ...], list[dict[str, object]]]:
    groups: dict[str, list[Story]] = {}
    for story in stories:
        doi = _story_doi(story)
        if doi:
            groups.setdefault(doi, []).append(story)

    replaced_ids: set[str] = set()
    replacements: dict[str, Story] = {}
    decisions = []
    for doi, group in groups.items():
        providers = {entry.source_system for story in group for entry in story.provenance}
        if len(group) < 2 or not {"plos", "pubmed"}.issubset(providers):
            continue
        plos = next((story for story in group if any(
            entry.source_system == "plos" for entry in story.provenance)), None)
        pubmed = next((story for story in group if any(
            entry.source_system == "pubmed" for entry in story.provenance)), None)
        if plos is None or pubmed is None:
            continue
        # Keep one source's complete abstract; never concatenate alternate copies.
        primary = plos if plos.content_blocks else pubmed
        ordered = sorted(group, key=lambda story: (story.id != primary.id, story.id))
        source_items = tuple({item.key: item for story in ordered for item in story.source_items}.values())
        provenance = tuple({
            (entry.source_system, entry.record_id): entry
            for story in ordered for entry in story.provenance
        }.values())
        merged = replace(
            primary, source_items=source_items,
            provenance=provenance,
            topics=tuple(dict.fromkeys(topic for story in ordered for topic in story.topics)),
        )
        for story in group:
            replaced_ids.add(story.id)
        replacements[primary.id] = merged
        decisions.append({
            "doi": doi, "basis": "exact normalized DOI",
            "story_ids": sorted(story.id for story in group),
            "providers": sorted(providers), "merged": True,
            "retained_story_id": primary.id,
            "abstract_provider": "plos" if primary is plos else "pubmed",
            "abstracts_combined": False,
        })
    result = []
    for story in stories:
        if story.id in replacements:
            result.append(replacements[story.id])
        elif story.id not in replaced_ids:
            result.append(story)
    return tuple(result), decisions


def _possible_duplicates(stories: tuple[Story, ...]) -> list[dict[str, object]]:
    found = []
    for index, left in enumerate(stories):
        left_providers, left_urls = _provider_and_urls(left)
        for right in stories[index + 1:]:
            right_providers, right_urls = _provider_and_urls(right)
            shared = sorted(left_urls & right_urls)
            left_doi, right_doi = _story_doi(left), _story_doi(right)
            same_doi = left_doi is not None and left_doi == right_doi
            cross_provider = left_providers != right_providers and not (left_providers & right_providers)
            if cross_provider and (shared or same_doi):
                exact_paper_duplicate = same_doi and {"plos", "pubmed"}.issubset(
                    left_providers | right_providers
                )
                found.append({
                    "left_title": left.title, "left_providers": sorted(left_providers),
                    "right_title": right.title, "right_providers": sorted(right_providers),
                    "shared_source_urls": shared, "shared_dois": [left_doi] if same_doi else [],
                    "merged": exact_paper_duplicate,
                    "reason": ("exact DOI merged without combining abstracts" if exact_paper_duplicate
                               else "same canonical source evidence; existing merge requires two shared URLs"),
                })
    return found


def load_combined_snapshot(path: Path) -> tuple[KagiCorpus, dict[str, object]]:
    """Load Kagi and optional direct records from checksummed data only."""
    root = Path(path)
    corpus = load_snapshot(root)
    kagi_manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    kagi_capture = _parse_time(kagi_manifest.get("captured_at"))
    kagi_diagnostics = {
        "kagi_batch_id": corpus.batch_id,
        "kagi_batch_created_at": corpus.created_at.isoformat(),
        "kagi_captured_at": kagi_capture.isoformat() if kagi_capture else None,
    }
    combined_path = root / "combined_manifest.json"
    if not combined_path.is_file():
        return corpus, kagi_diagnostics
    combined = json.loads(combined_path.read_text(encoding="utf-8"))
    if combined.get("schema") != COMBINED_SCHEMA or combined.get("kind") != "kaagu-combined-corpus":
        raise ValueError("unsupported combined Ka’agu snapshot")
    if _sha256((root / "manifest.json").read_bytes()) != combined.get("kagi_manifest_sha256"):
        raise ValueError("combined snapshot Kagi manifest checksum mismatch")
    relative = Path(str(combined.get("supplemental_path", "")))
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("combined snapshot supplemental path is unsafe")
    direct_root = root / relative
    direct_manifest = direct_root / "manifest.json"
    if _sha256(direct_manifest.read_bytes()) != combined.get("supplemental_manifest_sha256"):
        raise ValueError("combined snapshot supplemental manifest checksum mismatch")
    direct = load_supplemental_snapshot(direct_root)
    combined_stories = (*corpus.stories, *direct.stories)
    possible = _possible_duplicates(combined_stories)
    deduplicated, duplicate_decisions = _merge_exact_doi_duplicates(combined_stories)
    merged = merge_category_duplicates(deduplicated)
    from ..story_render import rendered_story_cost
    merged = tuple(replace(story, options=(PresentationOption("standard", rendered_story_cost(story)[0]),))
                   for story in merged)
    counts = Counter()
    for story in merged:
        for provider in {entry.source_system for entry in story.provenance}:
            counts[provider] += 1
    diagnostics = {
        **direct.diagnostics,
        **kagi_diagnostics,
        "configured_providers": combined.get("providers", []),
        "kagi_story_count": len(corpus.stories),
        "combined_normalized_story_count": len(merged),
        "stories_by_provider_after_cross_source_merge": dict(counts),
        "probable_cross_provider_duplicates": possible,
        "publication_duplicate_decisions": duplicate_decisions,
    }
    return replace(corpus, stories=merged), diagnostics
