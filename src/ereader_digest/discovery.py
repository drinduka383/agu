"""Bounded, credential-free discovery. Snapshots are the network/replay boundary."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Protocol
from urllib.parse import urlencode, urlsplit

import feedparser
import httpx
from lxml import html

from .http_client import fetch_bytes, safe_error
from .models import ReaderProfile


@dataclass(frozen=True)
class Budgets:
    queries: int = 16
    per_query: int = 20
    candidates: int = 240
    response_bytes: int = 2_000_000
    request_seconds: int = 15
    total_seconds: int = 180
    concurrency: int = 3


@dataclass(frozen=True)
class Request:
    backend: str
    source: str
    url: str
    topic: str
    kind: str
    local: bool = False
    language: str = "en"


@dataclass(frozen=True)
class DiscoveryPlan:
    version: int
    end: str
    start: str
    profile: dict
    budgets: Budgets
    requests: tuple[Request, ...]


@dataclass(frozen=True)
class Signal:
    identity: str
    title: str
    url: str
    source: str
    published: str | None
    text: str
    kind: str
    topic: str
    language: str
    local: bool = False
    image_url: str | None = None
    date_precision: str = "second"


# Topic vocabulary is explicit and inspectable, not inferred demographic data.
TERMS = {
    "computer_architecture": ("computer architecture", "processor", "cache", "memory architecture"),
    "risc_v": ("risc-v", "risc v"), "fpga": ("fpga", "field programmable"),
    "memory_systems": ("memory", "dram", "hbm", "cache"),
    "computer_engineering": ("hardware", "processor", "circuit"),
    "semiconductors": ("semiconductor", "chip", "transistor"),
    "biorobotics": ("biorobotic", "bio-inspired robot", "soft robot"),
    "prosthetics": ("prosthe", "neuroprosthe", "bionic", "amputee"),
    "biomechanics": ("biomechanic", "locomotion", "exoskeleton"),
    "engineering": ("engineering", "mechanism", "robot"),
    "design": ("design", "fabrication"),
    "philosophy": ("philosophy", "philosophical", "ethics", "consciousness"),
    "psychology": ("psychology", "cognitive", "perception", "mind"),
    "mysticism": ("mysticism", "consciousness"),
    "mindfulness": ("mindfulness", "meditation"),
    "science": ("research", "experiment", "scientific"),
    "artificial_intelligence": ("artificial intelligence", "machine learning"),
}

ACADEMIC = {
    "biorobotics": 'all:"soft robotics" OR all:biorobotics',
    "prosthetics": 'all:prosthetic OR all:neuroprosthetic',
    "biomechanics": 'all:biomechanics OR all:exoskeleton',
    "engineering": 'cat:cs.RO',
    "design": 'all:"bio-inspired"',
    "computer_architecture": 'cat:cs.AR',
    "risc_v": 'all:"RISC-V"', "fpga": 'all:FPGA',
    "memory_systems": 'all:"memory architecture" OR all:"processing in memory"',
    "semiconductors": 'all:semiconductor',
    "computer_engineering": 'cat:cs.AR',
    "philosophy": 'all:consciousness OR all:philosophy',
    "psychology": 'cat:q-bio.NC', "mysticism": 'all:consciousness',
    "mindfulness": 'all:meditation',
}


def terms(topic: str) -> tuple[str, ...]:
    return TERMS.get(topic, (topic.replace("_", " "),))


def plain(value: str) -> str:
    if not value.strip():
        return ""
    tree = html.fragment_fromstring(value, create_parent="div")
    for node in tree.xpath(".//script|.//style"):
        node.drop_tree()
    for node in tree.xpath(".//p|.//div|.//br|.//li|.//h2|.//h3"):
        node.tail = "\n" + (node.tail or "")
    return "\n".join(" ".join(line.split()) for line in tree.text_content().splitlines() if line.strip())


def fingerprint(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def compile_plan(profile: ReaderProfile, end: datetime, hours: int = 168,
                 budgets: Budgets = Budgets()) -> DiscoveryPlan:
    """Compile a small, profile-shaped plan across independent source classes."""
    if end.tzinfo is None or not 1 <= hours <= 720:
        raise ValueError("timezone-aware end and window of 1–720 hours required")
    if any(value <= 0 for value in asdict(budgets).values()):
        raise ValueError("budgets must be positive")
    end = end.astimezone(UTC)
    start = end - timedelta(hours=hours)
    interests = dict(profile.broad_interests)
    interests.update({topic: max(interests.get(topic, 0), weight)
                      for topic, weight in profile.specific_interests.items()})
    topics = sorted((topic for topic, weight in interests.items() if weight),
                    key=lambda topic: (-interests[topic], topic))

    requests: list[Request] = []
    academic_topics = [topic for topic in topics if topic in ACADEMIC][:3]
    for topic in academic_topics:
        query = f"({ACADEMIC[topic]}) AND submittedDate:[{start:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}]"
        requests.append(Request("arxiv", "arXiv", "https://export.arxiv.org/api/query?" + urlencode({
            "search_query": query, "start": 0, "max_results": budgets.per_query,
            "sortBy": "submittedDate", "sortOrder": "descending"}), topic, "research preprint"))
        requests.append(Request("openalex", "OpenAlex", "https://api.openalex.org/works?" + urlencode({
            "search": " ".join(terms(topic)[:3]), "filter": f"from_publication_date:{start:%Y-%m-%d},to_publication_date:{end:%Y-%m-%d}",
            "per-page": budgets.per_query, "sort": "publication_date:desc"}), topic, "research result"))

    repo_catalog = {
        "computer_architecture": ("llvm/llvm-project", "torvalds/linux"),
        "risc_v": ("riscv-software-src/riscv-isa-sim",),
        "fpga": ("YosysHQ/yosys", "verilator/verilator"),
        "memory_systems": ("gem5/gem5",),
        "engineering": ("ros2/ros2", "google-deepmind/mujoco"),
        "biorobotics": ("ros2/ros2", "google-deepmind/mujoco"),
        "prosthetics": ("OpenBionics/oblib",),
    }
    repositories: list[tuple[str, str]] = []
    for topic in topics:
        for repository in repo_catalog.get(topic, ()):
            pair = (repository, topic)
            if pair not in repositories:
                repositories.append(pair)
    for repository, topic in repositories[:4]:
        requests.append(Request("github", repository, f"https://api.github.com/repos/{repository}/releases?per_page={budgets.per_query}", topic, "release notes"))

    rss_catalog = {
        "science": ("ScienceDaily science", "https://www.sciencedaily.com/rss/top/science.xml", "science", "research news"),
        "biorobotics": ("ScienceDaily robotics", "https://www.sciencedaily.com/rss/computers_math/robotics.xml", "biorobotics", "research news"),
        "prosthetics": ("ScienceDaily health", "https://www.sciencedaily.com/rss/health_medicine/medical_devices.xml", "prosthetics", "research news"),
        "psychology": ("ScienceDaily psychology", "https://www.sciencedaily.com/rss/mind_brain/psychology.xml", "psychology", "research news"),
        "philosophy": ("Daily Nous", "https://dailynous.com/feed/", "philosophy", "analysis"),
        "mindfulness": ("Aeon", "https://aeon.co/feed.rss", "mindfulness", "essay"),
        "computer_architecture": ("IEEE Spectrum", "https://spectrum.ieee.org/feeds/feed.rss", "computer_architecture", "journalism"),
        "fpga": ("EE Times", "https://www.eetimes.com/feed/", "fpga", "journalism"),
        "semiconductors": ("NVIDIA Blog", "https://blogs.nvidia.com/feed/", "semiconductors", "official statement"),
        "engineering": ("LWN", "https://lwn.net/headlines/newrss", "engineering", "journalism"),
    }
    seen_rss: set[str] = set()
    for topic in topics:
        source = rss_catalog.get(topic)
        if source and source[1] not in seen_rss:
            requests.append(Request("rss", source[0], source[1], source[2], source[3]))
            seen_rss.add(source[1])
        if len(seen_rss) >= 5:
            break

    search_topics = topics[:2]
    for topic in search_topics:
        query = " OR ".join(terms(topic)[:3])
        requests.append(Request("rss", f"Google News · {topic}", "https://news.google.com/rss/search?" + urlencode({
            "q": f"({query}) when:7d", "hl": "en-US", "gl": "US", "ceid": "US:en"}), topic, "web search"))

    location = profile.location.casefold()
    if profile.local_information.policy != "none":
        if "mostar" in location:
            requests.extend((Request("rss", "Bljesak Mostar", "https://www.bljesak.info/rss", "local", "journalism", True, "hr"),
                             Request("rss", "Mostar city", "https://www.mostar.ba/feed/", "local", "official statement", True, "hr")))
        elif "kosovo" in location:
            requests.extend((Request("rss", "Prishtina Insight", "https://prishtinainsight.com/feed/", "local", "journalism", True),
                             Request("rss", "Kosovo government", "https://kryeministri.rks-gov.net/en/feed/", "local", "official statement", True)))

    unique = {request.url: request for request in requests}
    return DiscoveryPlan(2, end.isoformat(), start.isoformat(), asdict(profile), budgets,
                         tuple(unique.values())[:budgets.queries])


class Backend(Protocol):
    def normalize(self, data: bytes, request: Request, limit: int) -> list[Signal]: ...


class FeedBackend:
    def normalize(self, data: bytes, request: Request, limit: int) -> list[Signal]:
        feed = feedparser.parse(data)
        if not feed.get("version"):
            raise ValueError("response is not RSS/Atom")
        result = []
        for entry in feed.entries[:limit]:
            stamp = entry.get("published_parsed") or entry.get("updated_parsed")
            published = datetime(*stamp[:6], tzinfo=UTC).isoformat() if stamp else None
            url = entry.get("link", "")
            if urlsplit(url).scheme not in ("http", "https"):
                continue
            content = entry.get("content", [{}])[0].get("value") or entry.get("summary", "")
            image = None
            media = entry.get("media_thumbnail") or entry.get("media_content") or []
            if media:
                image = media[0].get("url")
            identity = url.split("?")[0].rstrip("/")
            if request.backend == "arxiv":
                identity = re.sub(r"v\d+$", "", identity.replace("http:", "https:"))
            result.append(Signal(identity, plain(entry.get("title", "Untitled")), url,
                                 request.source, published, plain(content), request.kind,
                                 request.topic, entry.get("language") or request.language,
                                 request.local, image))
        return result


class GitHubBackend:
    def normalize(self, data: bytes, request: Request, limit: int) -> list[Signal]:
        releases = json.loads(data)
        if not isinstance(releases, list):
            raise ValueError("expected GitHub release list")
        return [Signal(row["html_url"], f'{request.source}: {row.get("name") or row["tag_name"]}',
                       row["html_url"], request.source, row.get("published_at"),
                       plain(row.get("body") or ""), request.kind, request.topic, "en")
                for row in releases[:limit] if not row.get("draft") and not row.get("prerelease")]


class OpenAlexBackend:
    def normalize(self, data: bytes, request: Request, limit: int) -> list[Signal]:
        payload = json.loads(data)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("expected OpenAlex work list")
        result: list[Signal] = []
        for row in payload["results"][:limit]:
            if not isinstance(row, dict):
                continue
            title = plain(str(row.get("title") or "Untitled"))
            location = row.get("primary_location") or {}
            landing = location.get("landing_page_url") or row.get("doi") or row.get("id") or ""
            if not title or urlsplit(landing).scheme not in ("http", "https"):
                continue
            inverted = row.get("abstract_inverted_index") or {}
            words = [word for word, positions in inverted.items() for _ in positions]
            abstract = " ".join(words)
            identity = row.get("doi") or row.get("id") or landing
            result.append(Signal(str(identity), title, landing, "OpenAlex",
                                 row.get("publication_date"), plain(abstract), request.kind,
                                 request.topic, request.language))
        return result


BACKENDS: dict[str, Backend] = {"arxiv": FeedBackend(), "rss": FeedBackend(), "github": GitHubBackend(), "openalex": OpenAlexBackend()}


async def capture(plan: DiscoveryPlan, path: Path) -> dict:
    """Persist each exact successful response and bounded failures before editorial work."""
    budget = plan.budgets
    semaphore = asyncio.Semaphore(budget.concurrency)
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=budget.request_seconds, follow_redirects=True,
                                max_redirects=3, headers={"User-Agent": "agu/0.1 personal morning edition"}) as client:
        async def one(request: Request) -> dict:
            observation = {"request": asdict(request)}
            try:
                async with asyncio.timeout(budget.request_seconds):
                    data, headers, status = await fetch_bytes(client, semaphore, request.url, budget.response_bytes)
                # Reject malformed responses at capture time, not only on replay.
                rows = BACKENDS[request.backend].normalize(data, request, budget.per_query)
                observation.update(status=status, content_type=headers.get("content-type", ""),
                                   sha256=hashlib.sha256(data).hexdigest(), body=base64.b64encode(data).decode(),
                                   normalized_count=len(rows))
            except (httpx.HTTPError, ValueError, KeyError, TypeError, TimeoutError) as error:
                observation["error"] = safe_error(error)
            return observation
        tasks = [asyncio.create_task(one(request)) for request in plan.requests]
        done, pending = await asyncio.wait(tasks, timeout=budget.total_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        observations = [task.result() if task in done else {"request": asdict(request), "error": "total deadline"}
                        for task, request in zip(tasks, plan.requests)]
    snapshot = {"schema": 1, "plan": asdict(plan), "captured_at": datetime.now(UTC).isoformat(),
                "elapsed_seconds": round(time.monotonic() - started, 3), "observations": observations}
    write_json(path, snapshot)
    return snapshot


def normalize_snapshot(snapshot: dict) -> list[Signal]:
    if snapshot.get("schema") != 1:
        raise ValueError("unsupported snapshot schema")
    budget = Budgets(**snapshot["plan"]["budgets"])
    result: list[Signal] = []
    for observation in snapshot["observations"][:budget.queries]:
        if "body" not in observation:
            continue
        data = base64.b64decode(observation["body"], validate=True)
        if len(data) > budget.response_bytes or hashlib.sha256(data).hexdigest() != observation["sha256"]:
            raise ValueError("snapshot response checksum or size mismatch")
        request = Request(**observation["request"])
        result.extend(BACKENDS[request.backend].normalize(data, request, budget.per_query))
        if len(result) >= budget.candidates:
            return result[:budget.candidates]
    return result


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    temporary.replace(path)
