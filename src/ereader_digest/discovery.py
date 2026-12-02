"""Bounded, credential-free discovery. Snapshots are the network/replay boundary."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Protocol
import unicodedata
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit

import feedparser
import httpx
from lxml import etree, html

from .http_client import fetch_bytes, safe_error
from .models import ReaderProfile


@dataclass(frozen=True)
class Budgets:
    queries: int = 24
    per_query: int = 20
    candidates: int = 240
    response_bytes: int = 2_000_000
    request_seconds: int = 15
    total_seconds: int = 180
    concurrency: int = 3
    per_topic_provider: int = 8
    per_topic: int = 24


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
    event_date: str | None = None
    enriched: bool = False
    publisher_name: str | None = None
    publisher_url: str | None = None
    author: str | None = None


# Topic vocabulary is explicit and inspectable, not inferred demographic data.
TERMS = {
    "computer_architecture": ("computer architecture", "microarchitecture", "instruction set", "cache", "memory hierarchy", "chip design", "hardware architecture", "eda", "asic", "verification"),
    "risc_v": ("risc-v", "risc v"), "fpga": ("fpga", "field programmable", "synthesis", "verilog", "vhdl", "place and route"),
    "memory_systems": ("memory system", "dram", "hbm", "cache", "memory hierarchy"),
    "computer_engineering": ("computer architecture", "processor", "cpu", "gpu", "embedded", "accelerator", "system-on-chip", "chip design", "hardware design", "asic", "eda", "verification", "silicon"),
    "semiconductors": ("semiconductor", "chip", "transistor", "silicon", "foundry", "chip design", "asic", "eda", "lithography", "wafer", "euv", "photomask", "tsmc"),
    "nvidia": ("nvidia", "nvlink", "cuda"),
    "arm": ("arm architecture", "arm cpu", "cortex", "neoverse"),
    "intel": ("intel", "x86", "foundry", "xeon", "high-na euv", "euv", "lithography", "wafer", "photomask", "semiconductor manufacturing"),
    "apple_silicon": ("apple silicon", "m-series", "neural engine"),
    "3d_technology": ("3d technology", "3d printing", "additive manufacturing"),
    "biorobotics": ("biorobotic", "bio-robot", "bio-inspired robot", "biomimetic robot", "soft robotics", "robot-assisted rehabilitation", "rehabilitation robotics", "assistive robotics", "wearable robot", "biohybrid robot"),
    "prosthetics": ("prosthetic limb", "prosthetic hand", "prosthetic arm", "prosthetic leg", "artificial limb", "bionic limb", "neuroprosthetic", "myoelectric", "myoelectric prosthesis", "amputee", "prosthetic socket", "upper-limb prosthesis", "lower-limb prosthesis", "assistive device", "sensory feedback", "tactile feedback", "osseointegration"),
    "biomechanics": ("biomechanic", "locomotion", "gait", "musculoskeletal", "exoskeleton", "kinematic", "kinetic", "motion capture", "force plate", "neuromechanics", "motor control", "joint angle", "plantar pressure"),
    "engineering": ("mechanical engineering", "engineering design", "mechanism", "robotics", "rehabilitation engineering", "assistive technology"),
    "design": ("design", "fabrication", "manufactur", "prototype", "bio-inspired design", "assistive design", "human-centered design"),
    "culture_arts": ("culture", "cultural", "arts", "visual art", "fine art", "literature", "book", "books", "poetry", "poem", "music", "film", "theater", "theatre", "exhibition", "museum"),
    "education": ("education", "educational", "teaching", "learning", "school", "university", "curriculum", "pedagogy"),
    "biomedical": ("biomedical", "biomedicine", "medical device", "health technology", "medical engineering", "clinical research", "rehabilitation engineering", "assistive technology", "medical robotics"),
    "bioinformatics": ("bioinformatics", "computational biology", "genomics", "genome", "proteomics", "sequence analysis"),
    "open_source": ("open source", "opensource", "linux", "free software", "public repository", "github"),
    "philosophy": ("philosophy", "philosophical", "ontology", "epistemology", "metaphysics", "phenomenology", "ethics"),
    "psychology": ("psychology", "psychological", "cognitive", "perception", "behavior", "mental"),
    "mysticism": ("mysticism", "mystical", "spirituality", "spiritual", "contemplative", "meditation", "esoteric", "gnostic", "transcendence"),
    "mindfulness": ("mindfulness", "meditation", "contemplative"),
    "science": ("research", "experiment", "scientific"),
    "artificial_intelligence": ("artificial intelligence", "machine learning", "neural network", "deep learning"),
}

GENERIC_TOPICS = frozenset({"science", "technology"})
SUPPORTED_PROVIDERS = frozenset({"openalex", "arxiv", "github", "rss", "pubmed", "eric", "mit_news", "plos"})
BRANDED_TOPICS = frozenset({"nvidia", "arm", "intel", "apple_silicon"})
BRAND_CONTEXT = {
    "nvidia": ("nvlink", "cuda", "xpu", "gpu accelerator", "tensor", "hbm", "rack-scale", "data center", "inference"),
    "arm": ("arm architecture", "arm cpu", "cortex", "neoverse", "instruction set", "processor", "chip", "silicon"),
    "intel": ("x86", "processor", "cpu", "gpu", "chip", "silicon", "semiconductor", "foundry", "accelerator", "high-na euv", "euv", "lithography", "wafer", "photomask", "semiconductor manufacturing"),
    "apple_silicon": ("apple silicon", "m-series", "neural engine", "processor", "gpu", "chip", "architecture"),
}
CONSUMER_LURE_TERMS = ("gaming", "video game", "gamescom", "geforce now", "game launch", "gamers", "play games")
HARDWARE_EVIDENCE = ("nvlink", "xpu", "cuda", "tensor", "hbm", "rack-scale", "data center", "inference", "accelerator", "semiconductor", "chip", "silicon", "microarchitecture", "instruction set", "processor", "cpu")
SPECIALIST_HARDWARE = ("nvlink", "xpu", "cuda", "tensor", "hbm", "rack-scale", "data center", "inference", "accelerator", "semiconductor", "microarchitecture", "instruction set")
BIOMECHANICS_CONTEXT = ("biomechanic", "gait", "locomotion", "kinematic", "kinetic", "force", "motion", "movement", "walking", "running", "swimming", "joint angle", "plantar pressure")
BIOMECHANICS_CORE_CONTEXT = ("biomechanic", "gait", "gait training", "locomotion", "kinematic", "kinetic", "motion capture", "force plate", "neuromechanics", "motor control", "joint angle", "joint kinematics", "plantar pressure", "movement analysis", "walking function", "walking speed", "stride length", "cadence", "neuromuscular control", "range of motion", "balance", "musculoskeletal", "exoskeleton")
BIOROBOTICS_CONTEXT = ("soft robotics", "bio-inspired", "biohybrid", "biomimetic", "robot-assisted rehabilitation", "rehabilitation robotics", "assistive robotics", "wearable robot", "prosthetic", "exoskeleton", "human-robot interaction")
PROSTHETICS_CONTEXT = ("prosthetic limb", "prosthetic hand", "prosthetic arm", "prosthetic leg", "artificial limb", "bionic limb", "neuroprosthetic", "myoelectric", "myoelectric prosthesis", "prosthetic socket", "upper-limb prosthesis", "lower-limb prosthesis", "sensory feedback", "tactile feedback", "osseointegration", "amputee")
ENGINEERING_CONTEXT = ("mechanical engineering", "engineering design", "mechanism", "actuator", "automation", "control system", "controller", "motion control", "manipulator", "end effector", "robot arm", "sensor", "navigation", "localization", "motor", "torque", "force", "prototype", "fabrication", "manufacturing", "construction", "assembly", "industrial robot", "robot deployment", "robot setup", "software-defined", "hardware-enabled", "system integration", "embedded system", "engine", "simulation", "performance test", "rehabilitation engineering", "assistive technology")
BIOMEDICAL_ENGINEERING_CONTEXT = ("biomedical engineering", "medical engineering", "medical device", "clinical engineering", "diagnostic device", "biosensor", "implant", "prosthetic", "rehabilitation engineering", "assistive technology", "medical robotics", "patient-specific device")
PSYCHOLOGY_CLINICAL_LURES = ("clinical", "forensic", "sleep apnea", "prevalence", "patient", "disease", "driving", "assessment")
PSYCHOLOGY_CONCEPT_TERMS = ("psychology", "psychological", "cognitive", "behavior", "perception", "emotion", "memory", "attention", "identity", "social")
COMPANY_EXPLAINER_LURES = ("explained", "what the company does", "why it matters", "company history", "company overview")
DESIGN_CONTEXT = ("fabrication", "manufactur", "prototype", "3d print", "mechanical", "structural", "robot", "robotics", "material", "topological", "adhesive", "actuat")
PHILOSOPHY_CONCEPTS = ("philosophy", "philosophical", "metaphysics", "epistemology", "phenomenology", "ethics", "meaning", "existence", "consciousness", "mind", "value", "normative", "moral", "argument")
TECHNICAL_ONTOLOGY_LURES = ("domain ontology", "biomedical ontology", "gene ontology", "gene ontology enrichment", "ontology enrichment", "ontology annotation", "ontology-based", "ontology normalization", "retrieval", "data catalog", "magnetic materials")
SEMICONDUCTOR_CONTEXT = ("chip architecture", "processor", "cpu", "gpu", "accelerator", "integrated circuit", "microelectronics", "fabrication", "foundry", "process node", "lithography", "wafer", "packaging", "memory device")


# Shared low-level hardware vocabulary for semantic matching across profiles.
HARDWARE_DESIGN_CONTEXT = (
    "chip design", "hardware design", "asic", "fpga", "eda",
    "electronic design automation", "design automation", "rtl", "verilog", "vhdl",
    "synthesis", "place and route", "verification", "formal verification", "silicon",
    "tsmc", "wafer", "mask set", "lithography", "high-na euv", "euv",
    "photomask", "process node", "packaging", "microarchitecture",
)
EDUCATION_CONTEXT = ("engineering education", "science education", "technology education", "computer science education", "robotics education", "medical education", "biomedical education", "design education", "stem education", "engineering student", "science student", "technical curriculum", "student agency", "learner autonomy", "self-directed learning", "project-based learning", "hands-on learning", "curiosity-driven learning", "intrinsic motivation", "academic model", "academic models", "academic opportunity", "academic opportunities", "curriculum design", "pedagogy", "teaching method", "learning system", "instructional design", "course design", "classroom teaching", "student learning", "educational program", "degree program", "coursework")
MINDFULNESS_CONTEXT = ("mindfulness practice", "mindfulness intervention", "mindfulness training", "meditation practice", "meditation intervention", "meditation training", "present-moment awareness", "contemplative practice")
MINDFULNESS_LURES = ("mediating role", "mediator", "work engagement", "job crafting", "employee engagement")
PHILOSOPHY_HOUSEKEEPING = ("placement & aos", "mini-heap", "weekly update", "open thread", "job market", "appointments", "site update", "resources update")
BIOMEDICAL_CONTEXT = ("medical device", "diagnostic", "biosensor", "prosthetic", "implant", "clinical trial", "patient-specific", "biomedical engineering", "medical engineering")
AUTOMOTIVE_LURES = ("car", "vehicle", "automotive", "prototype drive", "suv", "sedan")
RELEASE_SUBSTANCE = {
    "computer_architecture": ("compiler", "backend", "instruction", "optimization", "kernel", "scheduler", "microarchitecture"),
    "risc_v": ("risc-v", "instruction set", "isa", "cpu", "core", "privileged"),
    "fpga": ("fpga", "synthesis", "verilog", "vhdl", "lut", "place and route"),
    "semiconductors": ("semiconductor", "chip", "transistor", "silicon", "process node", "fabrication"),
    "computer_engineering": ("processor", "cpu", "gpu", "accelerator", "embedded", "hardware", "architecture"),
    "memory_systems": ("dram", "hbm", "cache", "memory hierarchy", "processing in memory"),
    "biorobotics": ("robot", "robotics", "simulation", "locomotion", "actuator", "rehabilitation", "wearable robot", "assistive robotics"),
    "prosthetics": ("prosthetic limb", "prosthetic hand", "prosthetic arm", "prosthetic leg", "bionic limb", "neuroprosthetic", "myoelectric", "prosthetic socket", "sensory feedback", "tactile feedback"),
    "biomechanics": ("biomechanic", "gait", "locomotion", "kinematic", "kinetic", "motion capture", "force plate", "motor control"),
    "engineering": ("engineering", "mechanism", "robotics", "rehabilitation engineering", "assistive technology"),
    "design": ("design", "fabrication", "prototype", "bio-inspired design", "assistive design"),
    "open_source": ("open source", "opensource", "linux", "release", "repository"),
    "artificial_intelligence": ("artificial intelligence", "machine learning", "neural network", "model", "inference"),
    "bioinformatics": ("bioinformatics", "genomics", "genome", "proteomics", "sequence"),
}


ORTHOPEDIC_IMPLANT_LURES = ("prosthetic joint", "joint replacement", "knee arthroplasty", "hip replacement", "tibial", "bone defect", "orthopedic reconstruction", "orthopaedic reconstruction", "implant")
ACADEMIC_METHOD_TERMS = ("study", "research", "method", "methodology", "sample", "participant", "data", "analysis", "result", "finding", "survey", "interview", "experiment", "trial", "review", "meta-analysis", "validation", "model")
ACADEMIC_FRINGE_MARKERS = ("multiverse", "universal invariant", "meaning-first", "primordial", "dna-preinstalled", "resistance-anchored realism", "archetypal entropy", "energetic neglect", "permanent integration", "cosmological framework")

def has_term(text: str, vocabulary: tuple[str, ...]) -> bool:
    folded = text.casefold()
    return any(re.search(r"(?<!\w)" + re.escape(term.casefold()) + r"(?!\w)", folded)
               for term in vocabulary)

ACADEMIC = {
    "biorobotics": 'all:"soft robotics" OR all:biorobotics OR all:"bio-inspired robot" OR all:"robot-assisted rehabilitation"',
    "prosthetics": 'all:"prosthetic hand" OR all:"prosthetic limb" OR all:neuroprosthetic OR all:"bionic limb" OR all:myoelectric',
    "biomechanics": 'all:biomechanics OR all:exoskeleton OR all:locomotion OR all:"motion capture" OR all:neuromechanics',
    "engineering": 'cat:cs.RO',
    "design": 'all:"bio-inspired" OR all:robotics OR all:design',
    "education": 'all:education OR all:pedagogy OR all:learning',
    "biomedical": 'all:biomedical OR all:"medical device" OR all:"health technology" OR all:"rehabilitation engineering" OR all:"medical robotics"',
    "bioinformatics": 'all:bioinformatics OR all:"computational biology" OR all:genomics',
    "open_source": 'all:"open source" OR all:opensource OR all:linux',
    "artificial_intelligence": 'all:"artificial intelligence" OR all:"machine learning" OR all:"neural network"',
    "computer_architecture": 'cat:cs.AR',
    "risc_v": 'all:"RISC-V"', "fpga": 'all:FPGA',
    "memory_systems": 'all:"memory architecture" OR all:"processing in memory"',
    "semiconductors": 'all:semiconductor OR all:chip',
    "computer_engineering": 'cat:cs.AR',
    "philosophy": 'all:philosophy OR all:ontology OR all:epistemology OR all:metaphysics',
    "psychology": 'all:psychology OR all:cognitive OR cat:q-bio.NC',
    "mysticism": 'all:mysticism OR all:spirituality OR all:contemplative OR all:meditation',
    "mindfulness": 'all:mindfulness OR all:meditation',
}


BREADTH_QUERIES = {
    "science": "science OR research OR discovery OR experiment",
    "technology": "technology OR engineering OR computing OR software OR hardware",
    "culture_arts": "culture OR arts OR design OR literature OR books OR poetry OR music OR exhibition",
    "education": "education OR university OR school OR teaching OR curriculum",
}
FOCUSED_QUERIES = {
    "biorobotics": '"biorobotics" OR "bio-inspired robotics" OR "soft robotics" OR "robot-assisted rehabilitation" OR "rehabilitation robotics" OR "wearable robot"',
    "prosthetics": '"prosthetic limb" OR neuroprosthetic OR bionic OR myoelectric OR "prosthetic socket" OR "sensory feedback"',
    "biomechanics": '"gait analysis" OR biomechanics OR locomotion OR "motion capture" OR neuromechanics OR "force plate"',
    "biomedical": '"biomedical engineering" OR "medical device" OR "clinical engineering" OR "rehabilitation engineering" OR "medical robotics"',
    "bioinformatics": 'bioinformatics OR genomics OR "computational biology"',
    "engineering": '"engineering education" OR "robotics education" OR "computer engineering" OR "rehabilitation engineering"',
    "design": '"bio-inspired design" OR "assistive design" OR "human-centered design" OR robotics OR fabrication',
    "philosophy": 'philosophy OR metaphysics OR epistemology OR ethics OR argument',
    "mysticism": 'mysticism OR spirituality OR contemplative OR meditation',
    "mindfulness": '"mindfulness practice" OR "meditation practice" OR contemplative',
    "culture_arts": 'books OR literature OR poetry OR exhibition OR museum OR culture',
}


def terms(topic: str) -> tuple[str, ...]:
    return TERMS.get(topic, (topic.replace("_", " "),))


def topic_matches(text: str, topic: str) -> bool:
    """Match complete topic terms with narrow assistive-prosthetics semantics."""
    folded = text.casefold()
    if not has_term(folded, terms(topic)):
        return False
    if topic == "prosthetics" and has_term(folded, ORTHOPEDIC_IMPLANT_LURES):
        return False
    if topic in BRANDED_TOPICS:
        return has_term(folded, BRAND_CONTEXT[topic])
    return True


def profile_topic_matches(text: str, topic: str, title: str | None = None) -> bool:
    """Require profile-topic meaning, not merely a discovery-query keyword."""
    if title is not None and has_term(title, PHILOSOPHY_HOUSEKEEPING):
        return False
    if not topic_matches(text, topic):
        return False
    title_text = title or text
    title_matches = topic_matches(title_text, topic)
    body_hits = sum(has_term(text, (term,)) for term in terms(topic))
    if title is not None and not title_matches and body_hits < 2:
        return False
    if topic == "education":
        return has_term(text, EDUCATION_CONTEXT)
    if topic == "biomedical":
        if not has_term(text, BIOMEDICAL_ENGINEERING_CONTEXT):
            return False
    if topic == "biorobotics":
        if not has_term(text, BIOROBOTICS_CONTEXT):
            return False
    if topic == "prosthetics":
        if not has_term(text, PROSTHETICS_CONTEXT):
            return False
    if topic == "engineering":
        if not has_term(text, ENGINEERING_CONTEXT):
            return False
    if topic == "psychology":
        if not has_term(text, PSYCHOLOGY_CONCEPT_TERMS):
            return False
        if has_term(text, PSYCHOLOGY_CLINICAL_LURES):
            if not has_term(title_text, ("psychology", "psychological")):
                return False
    if topic in {"semiconductors", "computer_architecture", "computer_engineering", "fpga"}:
        context_vocabulary = SEMICONDUCTOR_CONTEXT + HARDWARE_DESIGN_CONTEXT
        title_context = has_term(title_text, context_vocabulary)
        context_hits = sum(has_term(text, (term,)) for term in context_vocabulary)
        if not title_context and context_hits < 2:
            return False
    if topic == "mindfulness":
        if has_term(title_text, PHILOSOPHY_HOUSEKEEPING):
            return False
        if has_term(text, MINDFULNESS_LURES) and not has_term(text, MINDFULNESS_CONTEXT):
            return False
        if not has_term(text, MINDFULNESS_CONTEXT):
            return False
    if topic == "philosophy":
        if has_term(title_text, PHILOSOPHY_HOUSEKEEPING):
            return False
        if has_term(text, TECHNICAL_ONTOLOGY_LURES) and not has_term(text, PHILOSOPHY_CONCEPTS):
            return False
    if topic == "biomechanics":
        context_hits = sum(has_term(text, (term,)) for term in BIOMECHANICS_CORE_CONTEXT)
        if not has_term(title_text, BIOMECHANICS_CORE_CONTEXT) and context_hits < 2:
            return False
    if topic == "design":
        context_hits = sum(has_term(text, (term,)) for term in DESIGN_CONTEXT)
        if not has_term(title_text, DESIGN_CONTEXT) and context_hits < 2:
            return False
    if has_term(text, AUTOMOTIVE_LURES) and not has_term(text, HARDWARE_DESIGN_CONTEXT):
        return False
    hardware_topics = BRANDED_TOPICS | {"computer_engineering", "computer_architecture", "semiconductors"}
    if topic in hardware_topics:
        if has_term(text, COMPANY_EXPLAINER_LURES) and not (has_term(text, SPECIALIST_HARDWARE) or has_term(text, HARDWARE_DESIGN_CONTEXT)):
            return False
        if has_term(text, CONSUMER_LURE_TERMS) and not (has_term(text, SPECIALIST_HARDWARE) or has_term(text, HARDWARE_DESIGN_CONTEXT)):
            return False
    return True


def release_has_substance(text: str, topic: str) -> bool:
    return has_term(text, RELEASE_SUBSTANCE.get(topic, terms(topic)))



def academic_quality(signal: Signal) -> int:
    """Score research records for concrete method substance over speculative framing."""
    if signal.kind not in ("research preprint", "research result"):
        return 0
    text = signal.title + " " + signal.text
    if not signal.text.strip():
        return -8
    method_hits = sum(has_term(text, (term,)) for term in ACADEMIC_METHOD_TERMS)
    fringe_hits = sum(has_term(text, (term,)) for term in ACADEMIC_FRINGE_MARKERS)
    quality = 2 if method_hits >= 3 else 0
    if len(signal.text.split()) < 40:
        quality -= 4
    if fringe_hits >= 2 and method_hits < 4:
        quality -= 10
    elif fringe_hits and method_hits < 2:
        quality -= 6
    return quality


def plain(value: str) -> str:
    if not value.strip():
        return ""
    tree = html.fragment_fromstring(value, create_parent="div")
    for node in tree.xpath(".//script|.//style"):
        node.drop_tree()
    for node in tree.xpath(".//p|.//div|.//br|.//li|.//h2|.//h3"):
        node.tail = "\n" + (node.tail or "")
    return "\n".join(" ".join(line.split()) for line in tree.text_content().splitlines() if line.strip())


MONTHS = {name: index for index, name in enumerate((
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december"
), 1)}
MONTHS.update({name[:3]: index for name, index in list(MONTHS.items()) if len(name) > 3})
EVENT_MARKERS = ("event", "festival", "concert", "workshop", "exhibition", "lecture", "conference", "opening", "poetry", "book fair")


def parse_event_date(value: object) -> str | None:
    text = str(value or "").casefold()
    patterns = (
        r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b",
        r"\b(\d{1,2})[./-](\d{1,2})[./-](20\d{2})\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        values = tuple(int(value) for value in match.groups())
        year, month, day = values if values[0] > 1900 else (values[2], values[1], values[0])
        try:
            return datetime(year, month, day, tzinfo=UTC).date().isoformat()
        except ValueError:
            pass
    month_names = "|".join(sorted(MONTHS, key=len, reverse=True))
    for pattern, order in (
        (rf"\b({month_names})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,|\s)+((?:20)\d{{2}})\b", (2, 1, 3)),
        (rf"\b(\d{{1,2}})\s+({month_names})\s+((?:20)\d{{2}})\b", (1, 2, 3)),
    ):
        match = re.search(pattern, text)
        if not match:
            continue
        day = int(match.group(order[0]))
        month_value = match.group(order[1])
        year = int(match.group(order[2]))
        try:
            return datetime(year, MONTHS[month_value], day, tzinfo=UTC).date().isoformat()
        except ValueError:
            pass
    return None


def extract_event_date(entry: object, title: str, content: str, request: Request) -> str | None:
    if not request.local:
        return None
    for key in ("event_date", "event_start", "start_date", "startDate", "eventStartDate", "dtstart"):
        value = entry.get(key) if hasattr(entry, "get") else None
        parsed = parse_event_date(value)
        if parsed:
            return parsed
    combined = title + " " + content
    if any(marker in combined.casefold() for marker in EVENT_MARKERS):
        return parse_event_date(combined)
    return None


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
    specific_order = {topic: index for index, topic in enumerate(profile.specific_interests)}
    specific_topics = [topic for topic, weight in profile.specific_interests.items() if weight]
    specific_topics.sort(key=lambda topic: (-profile.specific_interests[topic], specific_order[topic]))
    broad_topics = sorted((topic for topic, weight in profile.broad_interests.items() if weight),
                          key=lambda topic: (-profile.broad_interests[topic], topic))
    topics = specific_topics + [topic for topic in broad_topics if topic not in specific_topics]
    breadth_topics = [topic for topic, weight in profile.broad_interests.items() if weight]
    focused_topics = [topic for topic in specific_topics if topic not in GENERIC_TOPICS]

    requests: list[Request] = []
    academic_topics = [topic for topic in focused_topics if topic in ACADEMIC]
    academic_topics.sort(key=lambda topic: (topic == "psychology", specific_order[topic]))
    for topic in academic_topics:
        query_terms = tuple(dict.fromkeys((*terms(topic)[:4], *profile.contextual_interests.get(topic, ()))))
        requests.append(Request("openalex", "OpenAlex", "https://api.openalex.org/works?" + urlencode({
            "search": " OR ".join(query_terms),
            "filter": f"from_publication_date:{start:%Y-%m-%d},to_publication_date:{end:%Y-%m-%d}",
            "per-page": budgets.per_query, "sort": "publication_date:desc"}), topic, "research result"))
    for topic in academic_topics[:3]:
        context = profile.contextual_interests.get(topic, ())
        context_query = (" AND (" + " OR ".join(f'all:"{term}"' for term in context) + ")") if context else ""
        query = f"({ACADEMIC[topic]}){context_query} AND submittedDate:[{start:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}]"
        requests.append(Request("arxiv", "arXiv", "https://export.arxiv.org/api/query?" + urlencode({
            "search_query": query, "start": 0, "max_results": budgets.per_query,
            "sortBy": "submittedDate", "sortOrder": "descending"}), topic, "research preprint"))

    repo_catalog = {
        "computer_architecture": ("llvm/llvm-project", "torvalds/linux"),
        "risc_v": ("riscv-software-src/riscv-isa-sim",),
        "fpga": ("YosysHQ/yosys", "verilator/verilator"),
        "memory_systems": ("gem5/gem5",),
        "engineering": ("ros2/ros2", "google-deepmind/mujoco"),
        "biorobotics": ("ros2/ros2", "google-deepmind/mujoco"),
        "prosthetics": ("OpenBionics/oblib",),
        "open_source": ("python/cpython", "rust-lang/rust", "torvalds/linux"),
        "artificial_intelligence": ("pytorch/pytorch", "huggingface/transformers"),
        "bioinformatics": ("biopython/biopython", "scverse/scanpy"),
    }
    repositories: list[tuple[str, str]] = []
    for topic in focused_topics:
        for repository in repo_catalog.get(topic, ()):
            pair = (repository, topic)
            if pair not in repositories:
                repositories.append(pair)
    for repository, topic in repositories:
        requests.append(Request("github", repository, f"https://api.github.com/repos/{repository}/releases?per_page={budgets.per_query}", topic, "release notes"))

    rss_catalog = {
        "science": ("ScienceDaily science", "https://www.sciencedaily.com/rss/top/science.xml", "science", "research news"),
        "biorobotics": ("ScienceDaily robotics", "https://www.sciencedaily.com/rss/computers_math/robotics.xml", "biorobotics", "research news"),
        "prosthetics": ("ScienceDaily health", "https://www.sciencedaily.com/rss/health_medicine/medical_devices.xml", "prosthetics", "research news"),
        "biomechanics": ("ScienceDaily biomechanics", "https://www.sciencedaily.com/rss/health_medicine/medical_devices.xml", "biomechanics", "research news"),
        "biomedical": ("ScienceDaily biomedical", "https://www.sciencedaily.com/rss/health_medicine/medical_devices.xml", "biomedical", "research news"),
        "bioinformatics": ("ScienceDaily bioinformatics", "https://www.sciencedaily.com/rss/computers_math/bioinformatics.xml", "bioinformatics", "research news"),
        "education": ("ScienceDaily education", "https://www.sciencedaily.com/rss/education_learning.xml", "education", "research news"),
        "culture_arts": ("Literary Hub", "https://lithub.com/feed/", "culture_arts", "journalism"),
        "psychology": ("ScienceDaily psychology", "https://www.sciencedaily.com/rss/mind_brain/psychology.xml", "psychology", "research news"),
        "philosophy": ("Daily Nous", "https://dailynous.com/feed/", "philosophy", "analysis"),
        "mindfulness": ("Aeon", "https://aeon.co/feed.rss", "mindfulness", "essay"),
        "mysticism": ("Aeon", "https://aeon.co/feed.rss", "mysticism", "essay"),
        "computer_architecture": ("IEEE Spectrum", "https://spectrum.ieee.org/feeds/feed.rss", "computer_architecture", "journalism"),
        "fpga": ("EE Times", "https://www.eetimes.com/feed/", "fpga", "journalism"),
        "nvidia": ("NVIDIA Blog", "https://blogs.nvidia.com/feed/", "nvidia", "official statement"),
        "semiconductors": ("NVIDIA Blog", "https://blogs.nvidia.com/feed/", "semiconductors", "official statement"),
        "engineering": ("LWN", "https://lwn.net/headlines/newrss", "engineering", "journalism"),
    }
    domain_rss_catalog = {
        "biorobotics": ("MIT News Robotics", "https://news.mit.edu/topic/mitrobotics-rss.xml", "biorobotics", "research news"),
        "engineering": ("The Robot Report", "https://www.therobotreport.com/feed/", "engineering", "journalism"),
        "biomedical": ("eLife", "https://elifesciences.org/rss/recent.xml", "biomedical", "research result"),
    }
    seen_rss: set[str] = set()
    rss_topics = [topic for topic in focused_topics if topic != "psychology"]
    rss_topics.extend(topic for topic in focused_topics if topic == "psychology")
    rss_topics.extend(topic for topic in broad_topics if topic not in rss_topics)
    for topic in rss_topics:
        source = rss_catalog.get(topic)
        if source and source[1] not in seen_rss:
            requests.append(Request("rss", source[0], source[1], source[2], source[3]))
            seen_rss.add(source[1])

    for topic in focused_topics:
        source = domain_rss_catalog.get(topic)
        if source and source[1] not in seen_rss:
            requests.append(Request("rss", source[0], source[1], source[2], source[3]))
            seen_rss.add(source[1])
    for topic in focused_topics:
        query = FOCUSED_QUERIES.get(topic, " OR ".join(terms(topic)[:6]))
        requests.append(Request("rss", f"Google News · {topic}", "https://news.google.com/rss/search?" + urlencode({
            "q": f"({query}) when:7d", "hl": "en-US", "gl": "US", "ceid": "US:en"}), topic, "web search"))

    for topic in breadth_topics:
        query = BREADTH_QUERIES.get(topic)
        if query:
            requests.append(Request("rss", f"Google News · breadth · {topic}", "https://news.google.com/rss/search?" + urlencode({
                "q": f"({query}) when:7d", "hl": "en-US", "gl": "US", "ceid": "US:en"}), topic, "web search"))

    location = profile.location.casefold()
    if profile.local_information.policy != "none" and profile.local_information.appetite > 0:
        if "mostar" in location:
            requests.extend((
                Request("rss", "Google News · Mostar culture", "https://news.google.com/rss/search?" + urlencode({"q": 'Mostar (knjiga OR book OR poetry OR poezija OR exhibition OR izložba OR festival OR event)', "hl": "en-US", "gl": "BA", "ceid": "BA:en"}), "local", "web search", True),
                Request("rss", "Google News · Mostar events", "https://news.google.com/rss/search?" + urlencode({"q": 'Mostar (događaj OR event OR izložba OR exhibition OR concert OR workshop)', "hl": "en-US", "gl": "BA", "ceid": "BA:en"}), "local", "web search", True),
                Request("rss", "Google News · Mostar books and education", "https://news.google.com/rss/search?" + urlencode({"q": 'Mostar (book OR books OR library OR school OR university OR lecture OR poetry)', "hl": "en-US", "gl": "BA", "ceid": "BA:en"}), "local", "web search", True),
                Request("rss", "Mostar city", "https://www.mostar.ba/feed/", "local", "official statement", True, "hr"),
                Request("rss", "Bljesak Mostar", "https://www.bljesak.info/rss", "local", "journalism", True, "hr"),
            ))
        elif "kosovo" in location:
            requests.extend((
                Request("rss", "Google News · Prishtina education and culture", "https://news.google.com/rss/search?" + urlencode({"q": "Prishtina (education OR university OR science OR research OR culture OR design OR art)", "hl": "en-US", "gl": "XK", "ceid": "XK:en"}), "local", "web search", True),
                Request("rss", "Google News · Kosovo technology", "https://news.google.com/rss/search?" + urlencode({"q": "Kosovo (technology OR open source OR software OR artificial intelligence OR biomedical)", "hl": "en-US", "gl": "XK", "ceid": "XK:en"}), "local", "web search", True),
                Request("rss", "Google News · Prishtina", "https://news.google.com/rss/search?" + urlencode({"q": "Prishtina OR Kosovo (event OR festival OR exhibition OR lecture OR conference OR opening) when:30d", "hl": "en-US", "gl": "XK", "ceid": "XK:en"}), "local", "web search", True),
                Request("rss", "Google News · Kosovo opportunities", "https://news.google.com/rss/search?" + urlencode({"q": "Kosovo (scholarship OR application OR outage OR public service) when:30d", "hl": "en-US", "gl": "XK", "ceid": "XK:en"}), "local", "web search", True),
                Request("rss", "Prishtina Insight", "https://prishtinainsight.com/feed/", "local", "journalism", True),
                Request("rss", "Kosovo government", "https://kryeministri.rks-gov.net/en/feed/", "local", "official statement", True),
            ))
        else:
            place = profile.city or profile.country_region or profile.location
            categories = tuple(
                category.replace("_", " ")
                for category in profile.local_information.useful_categories[:6]
            ) or ("civic", "education", "science", "technology", "culture", "public services")
            query_terms = " OR ".join(f'"{term}"' if " " in term else term for term in categories)
            primary_lang = profile.languages[0] if profile.languages else "en"
            requests.extend((
                Request(
                    "rss",
                    f"Google News · {place} local",
                    "https://news.google.com/rss/search?" + urlencode({
                        "q": f'"{place}" ({query_terms}) when:14d',
                        "hl": "en-US",
                        "gl": "US",
                        "ceid": "US:en",
                    }),
                    "local",
                    "web search",
                    True,
                    primary_lang,
                ),
                Request(
                    "rss",
                    f"Google News · {place} events",
                    "https://news.google.com/rss/search?" + urlencode({
                        "q": f'"{place}" (event OR festival OR exhibition OR lecture OR conference OR public service) when:30d',
                        "hl": "en-US",
                        "gl": "US",
                        "ceid": "US:en",
                    }),
                    "local",
                    "web search",
                    True,
                    primary_lang,
                ),
            ))

    enabled = set(profile.enabled_providers) or SUPPORTED_PROVIDERS
    unknown = enabled - SUPPORTED_PROVIDERS
    if unknown:
        raise ValueError("unknown enabled provider(s): " + ", ".join(sorted(unknown)))
    requests = [request for request in requests if request.backend in enabled]
    return DiscoveryPlan(7, end.isoformat(), start.isoformat(), asdict(profile), budgets,
                          round_robin_requests(requests, budgets.queries))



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
            title = plain(entry.get("title", "Untitled"))
            clean_content = plain(content)
            event_date = extract_event_date(entry, title, clean_content, request)
            image = None
            media = entry.get("media_thumbnail") or entry.get("media_content") or []
            if media:
                image = media[0].get("url")
            source = entry.get("source") or {}
            publisher_name = source.get("title") or None
            publisher_url = _http_url(source.get("href")) if source.get("href") else None
            author = "; ".join(
                plain(value.get("name", "")) for value in entry.get("authors", [])
                if isinstance(value, dict) and value.get("name")
            ) or plain(entry.get("author", "")) or None
            identity = url.split("?")[0].rstrip("/")
            if request.backend == "arxiv":
                identity = re.sub(r"v\d+$", "", identity.replace("http:", "https:"))
            result.append(Signal(identity, title, url, request.source, published, clean_content,
                                  request.kind, request.topic, entry.get("language") or request.language,
                                  request.local, image, event_date=event_date,
                                  publisher_name=publisher_name, publisher_url=publisher_url,
                                  author=author))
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


def _date_precision(value: object) -> str:
    if not isinstance(value, str):
        return "unknown"
    if re.fullmatch(r"\d{4}", value):
        return "year"
    if re.fullmatch(r"\d{4}-\d{2}", value):
        return "month"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "day"
    return "second" if re.fullmatch(r"\d{4}-\d{2}-\d{2}T.*", value) else "unknown"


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
            abstract = " ".join(
                word for _, word in sorted(
                    (position, word)
                    for word, positions in inverted.items()
                    for position in positions
                )
            )
            identity = row.get("doi") or row.get("id") or landing
            authors = "; ".join(
                plain(author.get("author", {}).get("display_name", ""))
                for author in row.get("authorships", [])
                if isinstance(author, dict) and isinstance(author.get("author"), dict)
                and author["author"].get("display_name")
            ) or None
            source = location.get("source") or row.get("host_venue") or {}
            publisher_name = source.get("display_name") if isinstance(source, dict) else None
            result.append(Signal(str(identity), title, landing, "OpenAlex",
                                 row.get("publication_date"), plain(abstract), request.kind,
                                 request.topic, request.language,
                                 date_precision=_date_precision(row.get("publication_date")),
                                 publisher_name=publisher_name, author=authors))
        return result


BACKENDS: dict[str, Backend] = {"arxiv": FeedBackend(), "rss": FeedBackend(), "github": GitHubBackend(), "openalex": OpenAlexBackend()}



def request_priority(request: Request) -> int:
    if request.local:
        return -1
    if request.backend == "rss" and request.kind != "web search":
        return 0
    if request.backend == "github":
        return 1
    if request.backend == "openalex":
        return 2
    if request.backend == "arxiv":
        return 3
    return 4



def round_robin_requests(requests: list[Request], limit: int) -> tuple[Request, ...]:
    """Allocate request slots fairly across topics in deterministic passes."""
    if limit <= 0:
        return ()
    queues: dict[str, list[Request]] = {}
    topic_order: list[str] = []
    seen_urls: set[str] = set()
    for request in requests:
        if request.url in seen_urls:
            continue
        seen_urls.add(request.url)
        if request.topic not in queues:
            queues[request.topic] = []
            topic_order.append(request.topic)
        queues[request.topic].append(request)
    for queue in queues.values():
        queue.sort(key=request_priority)
    selected: list[Request] = []
    while len(selected) < limit:
        added = False
        for topic in topic_order:
            queue = queues[topic]
            if not queue:
                continue
            selected.append(queue.pop(0))
            added = True
            if len(selected) >= limit:
                break
        if not added:
            break
    return tuple(selected)


def bounded_signals(signals: list[Signal], per_topic_provider: int,
                    per_topic: int, candidates: int) -> list[Signal]:
    """Bound replay candidates fairly across topic/provider buckets."""
    buckets: dict[tuple[str, str], list[Signal]] = {}
    for signal in signals:
        buckets.setdefault((signal.topic, signal.source), []).append(signal)
    selected: list[Signal] = []
    topic_counts: dict[str, int] = {}
    for offset in range(per_topic_provider):
        for topic, source in sorted(buckets):
            bucket = buckets[(topic, source)]
            if offset >= len(bucket) or topic_counts.get(topic, 0) >= per_topic:
                continue
            selected.append(bucket[offset])
            topic_counts[topic] = topic_counts.get(topic, 0) + 1
            if len(selected) >= candidates:
                return selected
    return selected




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
        rows = BACKENDS[request.backend].normalize(data, request, budget.per_query)
        enrichment_map = {item["identity"]: item["text"] for item in observation.get("enrichments", [])}
        result.extend(replace(signal, text=enrichment_map[signal.identity], enriched=True)
                      if signal.identity in enrichment_map else signal for signal in rows)
    return bounded_signals(result, budget.per_topic_provider, budget.per_topic, budget.candidates)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)

# Versioned capture path: thin-pool priority, globally bounded attempts, and
# durable failure records.  This intentionally leaves editorial stages untouched.
ENRICHMENT_ATTEMPT_BUDGET = 24




def _http_url(value: object, *, relative_to: str | None = None) -> str | None:
    if not isinstance(value, str):
        return None
    value = unquote(value).strip()
    if relative_to:
        value = urljoin(relative_to, value)
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return value


GOOGLE_NEWS_RPC_URL = "https://news.google.com/_/DotsSplashUi/data/batchexecute"


def _google_news_parameters(page: bytes) -> tuple[str, str, int] | None:
    """Read the live article parameters used by Google's redirect RPC."""
    try:
        document = html.fromstring(page)
    except (TypeError, ValueError):
        return None
    for node in document.xpath("//*[@data-n-a-id and @data-n-a-sg and @data-n-a-ts]"):
        article_id = (node.get("data-n-a-id") or "").strip()
        signature = (node.get("data-n-a-sg") or "").strip()
        timestamp = (node.get("data-n-a-ts") or "").strip()
        if not article_id or not signature:
            continue
        try:
            return article_id, signature, int(timestamp)
        except ValueError:
            continue
    return None


def _google_news_rpc_payload(page: bytes) -> str | None:
    parameters = _google_news_parameters(page)
    if parameters is None:
        return None
    article_id, signature, timestamp = parameters
    request = [
        "garturlreq",
        [["en-US", "US", ["FINANCE_TOP_INDICES", "WEB_TEST_1_0_0"],
          None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
         article_id, timestamp, signature],
    ]
    return json.dumps([[['Fbv4je', json.dumps(request, separators=(",", ":")), None, "generic"]]],
                      separators=(",", ":"))


def _google_news_rpc_urls(payload: bytes) -> list[str]:
    """Extract publisher URLs from the nested JSON returned by batchexecute."""
    text = payload.decode("utf-8", "ignore")
    values: list[object] = []
    fragments = [text, *re.split(r"\n\n+", text)]
    for fragment in fragments:
        fragment = re.sub(r"^\s*\)\]\}'\s*", "", fragment)
        try:
            values.append(json.loads(fragment))
        except (TypeError, ValueError):
            continue

    urls: list[str] = []
    seen: set[str] = set()

    def visit(value: object) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            for item in value.values():
                visit(item)
        elif isinstance(value, str):
            nested = value.strip()
            if nested.startswith(("[", "{")):
                try:
                    visit(json.loads(nested))
                except (TypeError, ValueError):
                    pass
            for candidate in re.findall(r"https?://[^\s\"'<>]+", value):
                normalized = _http_url(candidate)
                host = (urlsplit(normalized).hostname or "").casefold() if normalized else ""
                if normalized and host != "news.google.com" and normalized not in seen:
                    seen.add(normalized)
                    urls.append(normalized)

    for value in values:
        visit(value)
    for candidate in re.findall(
            r"https?://[A-Za-z0-9][A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*", text):
        normalized = _http_url(candidate)
        host = (urlsplit(normalized).hostname or "").casefold() if normalized else ""
        if normalized and host != "news.google.com" and normalized not in seen:
            seen.add(normalized)
            urls.append(normalized)
    return urls


async def _google_news_rpc_targets(client: httpx.AsyncClient, semaphore: asyncio.Semaphore,
                                   page: bytes, max_bytes: int) -> list[tuple[str, str]]:
    request = _google_news_rpc_payload(page)
    if request is None:
        return []
    async with semaphore, client.stream(
            "POST", GOOGLE_NEWS_RPC_URL,
            data={"f.req": request},
            headers={"content-type": "application/x-www-form-urlencoded;charset=UTF-8"}) as response:
        response.raise_for_status()
        content_length = response.headers.get("content-length")
        if content_length and content_length.isdigit() and int(content_length) > max_bytes:
            raise ValueError(f"response exceeded {max_bytes} bytes")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > max_bytes:
                raise ValueError(f"response exceeded {max_bytes} bytes")
    return [(url, "rpc") for url in _google_news_rpc_urls(bytes(body))]


def _decoded_google_news_urls(url: str) -> list[str]:
    """Extract publisher URLs embedded in Google News article identifiers."""
    parts = urlsplit(url)
    values: list[str] = []
    query = parse_qs(parts.query)
    for key in ("url", "u"):
        values.extend(query.get(key, ()))
    match = re.search(r"/(?:rss/)?articles/([^/?]+)", parts.path)
    if match:
        token = unquote(match.group(1))
        try:
            padding = "=" * (-len(token) % 4)
            decoded = base64.urlsafe_b64decode(token + padding).decode("utf-8", "ignore")
        except (ValueError, UnicodeError):
            decoded = ""
        values.extend(re.findall(r"https?://[A-Za-z0-9][A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*", decoded))
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        candidate = _http_url(value)
        host = (urlsplit(candidate).hostname or "").casefold() if candidate else ""
        if candidate and host != "news.google.com" and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)
    return result


def _page_google_news_urls(page: bytes, base_url: str) -> list[str]:
    """Find canonical or linked publisher URLs in a Google News response page."""
    values: list[str] = []
    try:
        document = html.fromstring(page)
    except (TypeError, ValueError):
        document = None
    if document is not None:
        for node in document.xpath("//link[@href] | //meta[@content] | //a[@href]"):
            tag = str(node.tag).casefold()
            if tag == "link" and "canonical" not in node.get("rel", "").casefold():
                continue
            if tag == "meta" and node.get("property", "").casefold() not in {"og:url", "twitter:url"}:
                continue
            values.append(node.get("href") or node.get("content") or "")
    values.extend(re.findall(r"https?://[^\s\"'<>\\]+", page.decode("utf-8", "ignore")))
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        candidate = _http_url(value, relative_to=base_url)
        host = (urlsplit(candidate).hostname or "").casefold() if candidate else ""
        if candidate and host != "news.google.com" and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)
    return result


def _google_news_targets(url: str, page: bytes, headers: httpx.Headers | None = None) -> list[tuple[str, str]]:
    candidates: list[tuple[str, str]] = []
    if headers:
        redirect = _http_url(headers.get("location"), relative_to=url)
        host = (urlsplit(redirect).hostname or "").casefold() if redirect else ""
        if redirect and host != "news.google.com":
            candidates.append((redirect, "redirect"))
    candidates.extend((candidate, "payload") for candidate in _decoded_google_news_urls(url))
    candidates.extend((candidate, "page") for candidate in _page_google_news_urls(page, url))
    result: list[tuple[str, str]] = []
    seen: set[str] = set()
    for candidate, method in candidates:
        if candidate not in seen:
            seen.add(candidate)
            result.append((candidate, method))
    return result


@dataclass(frozen=True)
class PublisherResolverBudgets:
    requests: int = 10
    response_bytes: int = 750_000
    total_seconds: int = 30
    feed_entries: int = 60
    sitemap_documents: int = 4
    sitemap_entries: int = 200
    alternate_feeds: int = 4


@dataclass
class _PublisherResolverState:
    budgets: PublisherResolverBudgets
    started: float = field(default_factory=time.monotonic)
    requests: int = 0
    attempts: list[dict] = field(default_factory=list)


TITLE_STOPWORDS = frozenset(
    "a an and are as at be by for from has in into is it its of on or the this to with"
    .split()
)
TITLE_STRONG_THRESHOLD = 0.78


def _publisher_cache_key(title: str, publisher_url: str) -> str:
    host = (urlsplit(publisher_url).hostname or "").casefold()
    labels = host.rstrip(".").split(".")
    publisher = ".".join(labels[-2:]) if len(labels) >= 2 else host
    return f"{publisher}|{_normalized_title(title)}"


def _normalized_title(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    tokens = re.findall(r"[^\W_]+", value, flags=re.UNICODE)
    return " ".join(token for token in tokens if token not in TITLE_STOPWORDS)


def _title_score(reference: str, candidate: str) -> tuple[float, int]:
    left = _normalized_title(reference)
    right = _normalized_title(candidate)
    if not left or not right:
        return 0.0, 0
    left_tokens = set(left.split())
    right_tokens = set(right.split())
    shared = len(left_tokens & right_tokens)
    containment = shared / max(1, min(len(left_tokens), len(right_tokens)))
    jaccard = shared / max(1, len(left_tokens | right_tokens))
    sequence = SequenceMatcher(None, left, right).ratio()
    return max(sequence, containment * 0.75 + jaccard * 0.25), shared


def _strong_title_match(reference: str, candidate: str) -> tuple[bool, float, int]:
    score, shared = _title_score(reference, candidate)
    needed = max(2, min(4, len(_normalized_title(reference).split())))
    return score >= TITLE_STRONG_THRESHOLD and shared >= needed, score, shared


def _publisher_title(signal: Signal) -> str:
    title = signal.title.strip()
    if signal.publisher_name:
        suffix = " - " + signal.publisher_name.strip()
        if title.casefold().endswith(suffix.casefold()):
            return title[:-len(suffix)].rstrip()
    if signal.publisher_url and " - " in title:
        return title.rsplit(" - ", 1)[0].rstrip()
    return title


_MULTI_LABEL_PUBLIC_SUFFIXES = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "net.uk",
    "com.au", "org.au", "net.au", "edu.au", "gov.au",
    "co.nz", "org.nz", "govt.nz",
    "co.jp", "ne.jp", "or.jp", "ac.jp", "go.jp",
    "com.br", "org.br", "gov.br",
    "co.in", "org.in", "gov.in", "ac.in",
    "co.za", "org.za", "gov.za",
    "com.cn", "org.cn", "gov.cn", "edu.cn",
    "rks-gov.net", "gov.xk",
})


def _domain_root(host: str) -> str:
    clean = host.casefold().rstrip(".")
    labels = clean.split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in _MULTI_LABEL_PUBLIC_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else clean


def _publisher_domain_consistent(url: str | None, publisher_url: str) -> bool:
    candidate = _http_url(url)
    expected = _http_url(publisher_url)
    if not candidate or not expected:
        return False
    candidate_host = (urlsplit(candidate).hostname or "").casefold()
    expected_host = (urlsplit(expected).hostname or "").casefold()
    if not candidate_host or not expected_host:
        return False
    return (_domain_root(candidate_host) == _domain_root(expected_host)
            or candidate_host == expected_host
            or candidate_host.endswith("." + expected_host)
            or expected_host.endswith("." + candidate_host))


def _publisher_root(url: str) -> str | None:
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}/"


def _resolution_note(state: _PublisherResolverState, role: str, url: str | None,
                     outcome: str, **details: object) -> None:
    state.attempts.append({"role": role, "url": url, "outcome": outcome, **details})


async def _publisher_fetch(client: httpx.AsyncClient, semaphore: asyncio.Semaphore,
                           state: _PublisherResolverState, url: str, role: str) -> dict | None:
    if state.requests >= state.budgets.requests:
        _resolution_note(state, role, url, "failure", failure_category="request_budget_exhausted")
        return None
    remaining = state.budgets.total_seconds - (time.monotonic() - state.started)
    if remaining <= 0:
        _resolution_note(state, role, url, "failure", failure_category="time_budget_exhausted")
        return None
    state.requests += 1
    try:
        async with asyncio.timeout(max(0.1, remaining)):
            async with semaphore, client.stream("GET", url) as response:
                content_length = response.headers.get("content-length")
                if content_length and content_length.isdigit() and int(content_length) > state.budgets.response_bytes:
                    raise ValueError(f"response exceeded {state.budgets.response_bytes} bytes")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > state.budgets.response_bytes:
                        raise ValueError(f"response exceeded {state.budgets.response_bytes} bytes")
                result = {
                    "url": str(response.url),
                    "status": response.status_code,
                    "content_type": response.headers.get("content-type", ""),
                    "headers": response.headers,
                    "body": bytes(body),
                }
                _resolution_note(state, role, url, "success", status=response.status_code,
                                 final_url=result["url"], bytes=len(body),
                                 content_type=result["content_type"])
                return result
    except Exception as error:
        category, status = _enrichment_error(error)
        _resolution_note(state, role, url, "failure", failure_category=category,
                         **({"status": status} if status is not None else {}))
        return None


def _publisher_feed_links(page: bytes, base_url: str, publisher_url: str) -> list[str]:
    try:
        document = html.fromstring(page)
    except (TypeError, ValueError):
        return []
    result: list[str] = []
    seen: set[str] = set()
    feed_types = {"application/rss+xml", "application/atom+xml", "application/xml", "text/xml", "application/rdf+xml"}
    for node in document.xpath("//link[@href and @rel]"):
        rel = {part.casefold() for part in node.get("rel", "").split()}
        kind = node.get("type", "").split(";", 1)[0].casefold()
        if "alternate" not in rel or kind not in feed_types:
            continue
        candidate = _http_url(node.get("href"), relative_to=base_url)
        if candidate and _publisher_domain_consistent(candidate, publisher_url) and candidate not in seen:
            seen.add(candidate)
            result.append(candidate)
    return result[:4]


def _feed_entries(data: bytes, limit: int) -> list[dict]:
    feed = feedparser.parse(data)
    if not feed.get("version"):
        return []
    return list(feed.entries[:limit])


def _feed_matches(data: bytes, signal: Signal, publisher_url: str, limit: int) -> list[dict]:
    matches: list[dict] = []
    title = _publisher_title(signal)
    for entry in _feed_entries(data, limit):
        link = _http_url(entry.get("link"))
        entry_title = plain(entry.get("title", ""))
        strong, score, shared = _strong_title_match(title, entry_title)
        if strong and link and _publisher_domain_consistent(link, publisher_url):
            matches.append({"url": link, "score": score, "shared": shared,
                            "title": entry_title, "method": "rss"})
    return matches


def _standard_feed_urls(publisher_url: str) -> list[str]:
    root = _publisher_root(publisher_url)
    if not root:
        return []
    return [urljoin(root, path) for path in ("feed", "feed.xml", "rss.xml", "atom.xml", "rss")]


def _unique_candidates(candidates: list[dict]) -> list[dict]:
    best: dict[str, dict] = {}
    for candidate in candidates:
        old = best.get(candidate["url"])
        if old is None or candidate["score"] > old["score"]:
            best[candidate["url"]] = candidate
    return sorted(best.values(), key=lambda item: (-item["score"], item["url"]))


def _choose_candidate(candidates: list[dict]) -> tuple[dict | None, str | None]:
    ordered = _unique_candidates(candidates)
    if not ordered:
        return None, "no_match"
    if len(ordered) > 1 and ordered[0]["score"] - ordered[1]["score"] < 0.04:
        return None, "ambiguous_match"
    return ordered[0], None


async def _resolve_from_feeds(client: httpx.AsyncClient, semaphore: asyncio.Semaphore,
                              state: _PublisherResolverState, signal: Signal,
                              publisher_url: str) -> tuple[dict | None, str | None]:
    root = _publisher_root(publisher_url)
    if not root:
        return None, "publisher_domain_invalid"
    home = await _publisher_fetch(client, semaphore, state, root, "publisher-home")
    if home is None or not 200 <= home["status"] < 300:
        return None, None
    direct = _feed_matches(home["body"], signal, publisher_url, state.budgets.feed_entries)
    if direct:
        selected, failure = _choose_candidate(direct)
        _resolution_note(state, "feed-match", home["url"], "success" if selected else "failure",
                         candidates=[item["url"] for item in direct],
                         **({"failure_category": failure} if failure else {}))
        return selected, failure
    feed_urls = _publisher_feed_links(home["body"], home["url"], publisher_url)
    if not feed_urls:
        feed_urls = _standard_feed_urls(publisher_url)
    matches: list[dict] = []
    for feed_url in feed_urls[:state.budgets.alternate_feeds]:
        feed = await _publisher_fetch(client, semaphore, state, feed_url, "publisher-feed")
        if feed is None or not 200 <= feed["status"] < 300:
            continue
        found = _feed_matches(feed["body"], signal, publisher_url, state.budgets.feed_entries)
        matches.extend(found)
        _resolution_note(state, "feed-match", feed_url, "success" if found else "no-match",
                         candidates=[item["url"] for item in found])
        if found:
            selected, failure = _choose_candidate(matches)
            return selected, failure
    return None, None


def _xml_local_name(node: object) -> str:
    try:
        return etree.QName(node).localname.casefold()
    except (TypeError, ValueError):
        return ""


def _sitemap_records(data: bytes) -> tuple[str, list[dict]]:
    try:
        root = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
    except (TypeError, ValueError, etree.XMLSyntaxError):
        return "", []
    kind = _xml_local_name(root)
    if kind == "sitemapindex":
        return "index", [{"url": child.text.strip()} for child in root.iter()
                          if _xml_local_name(child) == "loc" and child.text and child.text.strip()]
    if kind != "urlset":
        return "", []
    records: list[dict] = []
    for node in root.iter():
        if _xml_local_name(node) != "url":
            continue
        loc = next((child.text.strip() for child in node if _xml_local_name(child) == "loc"
                    and child.text and child.text.strip()), None)
        if not loc:
            continue
        news_title = None
        for child in node.iter():
            if _xml_local_name(child) == "title" and "news" in str(child.tag).casefold():
                news_title = (child.text or "").strip()
                break
        records.append({"url": loc, "news_title": news_title})
    return "urlset", records


def _robots_sitemaps(data: bytes, base_url: str, publisher_url: str) -> list[str]:
    result: list[str] = []
    for line in data.decode("utf-8", "ignore").splitlines():
        if ":" not in line or line.split(":", 1)[0].casefold().strip() != "sitemap":
            continue
        candidate = _http_url(line.split(":", 1)[1].strip(), relative_to=base_url)
        if candidate and _publisher_domain_consistent(candidate, publisher_url):
            result.append(candidate)
    return list(dict.fromkeys(result))


def _sitemap_slug(url: str) -> str:
    path = urlsplit(url).path.rstrip("/")
    return re.sub(r"[-_/]+", " ", path.rsplit("/", 1)[-1])


def _sitemap_matches(records: list[dict], signal: Signal, publisher_url: str, limit: int) -> list[dict]:
    matches: list[dict] = []
    title = _publisher_title(signal)
    for record in records[:limit]:
        url = _http_url(record.get("url"))
        if not url or not _publisher_domain_consistent(url, publisher_url):
            continue
        display = record.get("news_title") or _sitemap_slug(url)
        strong, score, shared = _strong_title_match(title, display)
        if strong:
            matches.append({"url": url, "score": score, "shared": shared,
                            "title": display, "method": "news-sitemap" if record.get("news_title") else "sitemap"})
    return matches


async def _resolve_from_sitemaps(client: httpx.AsyncClient, semaphore: asyncio.Semaphore,
                                  state: _PublisherResolverState, signal: Signal,
                                  publisher_url: str) -> tuple[dict | None, str | None]:
    root = _publisher_root(publisher_url)
    if not root:
        return None, "publisher_domain_invalid"
    robots_url = urljoin(root, "robots.txt")
    robots = await _publisher_fetch(client, semaphore, state, robots_url, "robots")
    sitemap_urls = _robots_sitemaps(robots["body"], robots["url"], publisher_url) if robots and 200 <= robots["status"] < 300 else []
    if not sitemap_urls:
        sitemap_urls = [urljoin(root, path) for path in ("sitemap.xml", "sitemap_index.xml", "sitemap-news.xml", "news-sitemap.xml")]
    sitemap_urls.sort(key=lambda url: (0 if any(word in url.casefold() for word in ("news", "recent")) else 1, url))
    queue = list(sitemap_urls)
    seen: set[str] = set()
    matches: list[dict] = []
    documents = 0
    while queue and documents < state.budgets.sitemap_documents:
        sitemap_url = queue.pop(0)
        if sitemap_url in seen:
            continue
        seen.add(sitemap_url)
        document = await _publisher_fetch(client, semaphore, state, sitemap_url, "sitemap")
        documents += 1
        if document is None or not 200 <= document["status"] < 300:
            continue
        kind, records = _sitemap_records(document["body"])
        if kind == "index":
            children = [record["url"] for record in records
                        if _publisher_domain_consistent(record["url"], publisher_url)]
            children.sort(key=lambda url: (0 if any(word in url.casefold() for word in ("news", "recent")) else 1, url))
            queue.extend(children)
            _resolution_note(state, "sitemap-index", sitemap_url, "success", entries=len(children))
            continue
        found = _sitemap_matches(records, signal, publisher_url, state.budgets.sitemap_entries)
        matches.extend(found)
        _resolution_note(state, "sitemap-match", sitemap_url, "success" if found else "no-match",
                         candidates=[item["url"] for item in found], entries=len(records))
        if found:
            selected, failure = _choose_candidate(matches)
            return selected, failure
    return None, None


def _article_metadata(page: bytes, base_url: str) -> dict:
    try:
        document = html.fromstring(page)
    except (TypeError, ValueError):
        return {"canonical": None, "titles": []}
    canonical = None
    for node in document.xpath("//link[@href and @rel]"):
        if "canonical" in node.get("rel", "").casefold():
            canonical = _http_url(node.get("href"), relative_to=base_url)
            break
    titles: list[tuple[str, str]] = []
    for node in document.xpath("//meta[@content]"):
        prop = (node.get("property") or node.get("name") or "").casefold()
        if prop in {"og:title", "twitter:title"}:
            titles.append((prop, plain(node.get("content", ""))))
    titles.append(("document-title", plain(" ".join(document.xpath("//title//text()")))))
    titles.append(("h1", plain(" ".join(document.xpath("//h1//text()")))))
    return {"canonical": canonical, "titles": [(source, title) for source, title in titles if title]}


def _validate_article_page(page: bytes, response_url: str, candidate_url: str,
                           signal: Signal, publisher_url: str) -> tuple[bool, dict]:
    if not _publisher_domain_consistent(candidate_url, publisher_url):
        return False, {"failure_category": "candidate_domain_mismatch"}
    if not _publisher_domain_consistent(response_url, publisher_url):
        return False, {"failure_category": "final_domain_mismatch", "final_url": response_url}
    metadata = _article_metadata(page, response_url)
    canonical = metadata["canonical"]
    if canonical and not _publisher_domain_consistent(canonical, publisher_url):
        return False, {"failure_category": "canonical_domain_mismatch", "canonical_url": canonical}
    reference = _publisher_title(signal)
    title_matches = [(source, _title_score(reference, title)[0], title)
                     for source, title in metadata["titles"]]
    title_matches.sort(key=lambda item: -item[1])
    if not title_matches or title_matches[0][1] < TITLE_STRONG_THRESHOLD:
        return False, {"failure_category": "article_title_mismatch", "canonical_url": canonical,
                       "title_matches": title_matches}
    return True, {"canonical_url": canonical, "title_source": title_matches[0][0],
                  "title_score": title_matches[0][1], "title_matches": title_matches}


async def _resolve_publisher_article(client: httpx.AsyncClient, semaphore: asyncio.Semaphore,
                                     signal: Signal, cache: dict[str, str] | None = None,
                                     budgets: PublisherResolverBudgets | None = None) -> dict:
    budgets = budgets or PublisherResolverBudgets()
    state = _PublisherResolverState(budgets)
    publisher_url = signal.publisher_url
    base = {"url": None, "method": None, "page": None, "status": None,
            "content_type": None, "response_url": None, "canonical_url": None,
            "failure_category": None, "attempts": state.attempts,
            "publisher_domain": None, "cache_key": None}
    if not publisher_url or not _http_url(publisher_url):
        base["failure_category"] = "publisher_domain_missing"
        return base
    publisher_url = _http_url(publisher_url)
    base["publisher_domain"] = urlsplit(publisher_url).hostname
    key = _publisher_cache_key(_publisher_title(signal), publisher_url)
    base["cache_key"] = key

    async def validate_candidate(candidate_url: str, method: str) -> dict:
        page = await _publisher_fetch(client, semaphore, state, candidate_url, "publisher-article")
        if page is None:
            return {"failure_category": "publisher_fetch_failed", "candidate_url": candidate_url}
        valid, details = _validate_article_page(page["body"], page["url"], candidate_url, signal, publisher_url)
        if not valid:
            _resolution_note(state, "article-validation", candidate_url, "failure", **details)
            return {"failure_category": details.get("failure_category", "article_validation_failed"),
                    "candidate_url": candidate_url, **details}
        _resolution_note(state, "article-validation", candidate_url, "success", **details)
        return {"url": page["url"], "method": method, "page": page["body"],
                "status": page["status"], "content_type": page["content_type"],
                "response_url": page["url"], **details}

    if cache and cache.get(key):
        cached = cache[key]
        _resolution_note(state, "cache", cached, "hit")
        checked = await validate_candidate(cached, "cache")
        if checked.get("url"):
            base.update(checked, attempts=state.attempts)
            return base
        _resolution_note(state, "cache", cached, "failure",
                         failure_category=checked.get("failure_category", "cache_invalid"))

    selected, failure = await _resolve_from_feeds(client, semaphore, state, signal, publisher_url)
    if failure == "ambiguous_match":
        base["failure_category"] = "ambiguous_feed_match"
        return base
    if selected is None:
        selected, failure = await _resolve_from_sitemaps(client, semaphore, state, signal, publisher_url)
    if failure == "ambiguous_match":
        base["failure_category"] = "ambiguous_sitemap_match"
        return base
    if selected is None:
        base["failure_category"] = "no_feed_or_sitemap_match"
        return base
    checked = await validate_candidate(selected["url"], selected["method"])
    if not checked.get("url"):
        base.update(checked)
        return base
    base.update(checked, attempts=state.attempts)
    if cache is not None:
        cache[key] = checked["url"]
    return base


def _enrichment_error(error: Exception) -> tuple[str, int | None]:
    if isinstance(error, httpx.HTTPStatusError):
        return "http_status", error.response.status_code
    if isinstance(error, httpx.HTTPError):
        return "network", None
    if isinstance(error, TimeoutError):
        return "timeout", None
    if isinstance(error, ValueError):
        return "invalid_or_oversize_response", None
    return "extraction_error", None


async def capture(plan: DiscoveryPlan, path: Path, *, enrich_pages: bool = True) -> dict:
    """Capture the bounded plan; optionally fetch linked pages for legacy use."""
    budget = plan.budgets
    semaphore = asyncio.Semaphore(budget.concurrency)
    started = time.monotonic()
    resolver_cache: dict[str, str] = {}
    resolver_budgets = PublisherResolverBudgets(
        response_bytes=min(budget.response_bytes, 750_000),
        total_seconds=min(30, max(1, budget.total_seconds)),
    )
    async with httpx.AsyncClient(timeout=budget.request_seconds, follow_redirects=True,
                                max_redirects=3, headers={"User-Agent": "agu/0.1 personal morning edition"}) as client:
        async def fetch_one(request: Request) -> tuple[dict, list[Signal]]:
            observation = {"request": asdict(request)}
            try:
                async with asyncio.timeout(budget.request_seconds):
                    data, headers, status = await fetch_bytes(client, semaphore, request.url, budget.response_bytes)
                rows = BACKENDS[request.backend].normalize(data, request, budget.per_query)
                observation.update(status=status, content_type=headers.get("content-type", ""),
                                   sha256=hashlib.sha256(data).hexdigest(), body=base64.b64encode(data).decode(),
                                   normalized_count=len(rows), enrichments=[], enrichment_attempts=[],
                                   enrichment_count=0, enrichment_attempt_count=0)
                return observation, rows
            except (httpx.HTTPError, ValueError, KeyError, TypeError, TimeoutError) as error:
                observation["error"] = safe_error(error)
                return observation, []

        tasks = [asyncio.create_task(fetch_one(request)) for request in plan.requests]
        done, pending = await asyncio.wait(tasks, timeout=budget.total_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        fetched = [task.result() if task in done else ({"request": asdict(request), "error": "total deadline"}, [])
                   for task, request in zip(tasks, plan.requests)]
        all_signals = [signal for _, rows in fetched for signal in rows]
        selected = _enrichment_roster(plan, fetched, all_signals) if enrich_pages else []
        selected_event_groups = _event_group_keys([signal for _, signal in selected])
        for index, signal in selected:
            observation = fetched[index][0]
            request = plan.requests[index]
            is_google_news = (urlsplit(signal.url).hostname or "").casefold() == "news.google.com"
            record = {"candidate_id": signal.identity,
                      "event_group": selected_event_groups[signal.identity],
                      "story_id": fingerprint({"title": re.sub(r"\W+", " ", signal.title.casefold()).strip()}),
                      "requested_url": signal.url, "requested_source": request.source,
                      "outcome": "failure", "status": None, "canonical_url": None,
                      "failure_category": None, "bytes_recovered": 0, "text_words": 0,
                      "resolution": None, "steps": []}

            def step(name: str, outcome: str, **details: object) -> None:
                record["steps"].append({"step": name, "outcome": outcome, **details})

            try:
                if is_google_news:
                    resolved = await _resolve_publisher_article(
                        client, semaphore, signal, resolver_cache, resolver_budgets)
                    record["publisher_domain"] = resolved.get("publisher_domain")
                    record["cache_key"] = resolved.get("cache_key")
                    record["resolver_attempts"] = list(resolved.get("attempts", []))
                    resolution_success = bool(resolved.get("url"))
                    step("resolve", "success" if resolution_success else "failure",
                         role="publisher", publisher_domain=resolved.get("publisher_domain"),
                         method=resolved.get("method"),
                         failure_category=resolved.get("failure_category"),
                         attempts=len(record["resolver_attempts"]))
                    if not resolution_success:
                        record.update(
                            status=resolved.get("status"),
                            canonical_url=resolved.get("canonical_url"),
                            failure_category=resolved.get("failure_category") or "publisher_resolution_failed",
                            resolution=resolved.get("method"),
                        )
                        observation["enrichment_attempts"].append(record)
                        observation["enrichment_attempt_count"] += 1
                        observation["enrichment_count"] = len(observation["enrichments"])
                        continue
                    pages = [(resolved["url"], resolved.get("method") or "publisher",
                              resolved["page"], resolved.get("status"))]
                else:
                    page, _, page_status = await fetch_bytes(
                        client, semaphore, signal.url, min(budget.response_bytes, 750_000))
                    step("resolve", "not-needed", role="source", candidates=[signal.url])
                    pages = [(signal.url, "original", page, page_status)]

                for target, method, candidate_page, candidate_status in pages:
                    page_text = plain(candidate_page.decode("utf-8", "ignore"))[:12_000]
                    words = len(page_text.split())
                    sufficient = words > len(signal.text.split()) + 20
                    step("extract", "success" if sufficient else "insufficient",
                         role="publisher" if is_google_news else "source",
                         url=target, method=method, status=candidate_status,
                         bytes=len(candidate_page), text_words=words)
                    if not sufficient:
                        continue
                    record.update(outcome="success", status=candidate_status,
                                  canonical_url=((resolved.get("canonical_url") or target)
                                                if is_google_news else target),
                                  bytes_recovered=len(candidate_page), text_words=words,
                                  text_sha256=hashlib.sha256(page_text.encode()).hexdigest(),
                                  resolution=method)
                    observation["enrichments"].append({"identity": signal.identity, "text": page_text,
                                                       "status": candidate_status, "source": target})
                    break
                else:
                    record["failure_category"] = "extraction_insufficient"
                    if pages:
                        record["status"] = pages[-1][3]
                        record["canonical_url"] = pages[-1][0]
            except Exception as error:
                category, status = _enrichment_error(error)
                record.update(failure_category=category)
                if status is not None:
                    record["status"] = status
                step("fetch", "failure", role="publisher" if is_google_news else "source",
                     url=signal.url, failure_category=category,
                     **({"status": status} if status is not None else {}))
            observation["enrichment_attempts"].append(record)
            observation["enrichment_attempt_count"] += 1
            observation["enrichment_count"] = len(observation["enrichments"])
    snapshot = {"schema": 1, "plan": asdict(plan), "captured_at": datetime.now(UTC).isoformat(),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "enrichment_enabled": enrich_pages,
                "enrichment_budget": ENRICHMENT_ATTEMPT_BUDGET,
                "enrichment_roster": [signal.identity for _, signal in selected],
                "enrichment_event_roster": [selected_event_groups[signal.identity] for _, signal in selected],
                "observations": [observation for observation, _ in fetched]}
    write_json(path, snapshot)
    return snapshot


def _underlying_source_key(signal: Signal) -> str:
    host = urlsplit(signal.url).hostname
    if host and host != "news.google.com":
        return host.casefold()
    # A radar label is never direct source quality. The publisher suffix is
    # retained only as a distinct-evidence key when no domain is available.
    return signal.title.rsplit(" - ", 1)[-1].casefold().strip() if " - " in signal.title else "unknown"


def _story_key(signal: Signal) -> str:
    title = signal.title.casefold().replace("’", "'")
    title = re.sub(r"\s+-\s+[^-]+$", "", title)
    tokens = [token for token in re.findall(r"[a-z0-9]+", title)
              if token not in {"the", "a", "an", "and", "of", "for", "with", "in", "to", "from", "on", "is", "at"}]
    return " ".join(sorted(set(tokens)))


# Event grouping is structural, not a list of known stories.  Reports join when
# their titles share at least two informative event tokens, or one distinctive
# product/event token such as a model code or hyphenated technical name.
EVENT_GROUP_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "by", "for", "from", "has", "in", "is", "it", "its", "of", "on", "or", "the", "to", "with",
    "new", "first", "next", "officially", "brings", "open", "hardware", "board", "system", "systems", "report", "study",
    "announces", "announce", "expands", "expand", "expanded", "launches", "launch", "debuts", "debut", "collaborate", "collaboration",
    "accelerate", "accelerated", "industry", "generation", "platform", "infrastructure", "technology", "technical", "chip", "chips",
    "cpu", "gpu", "processor", "processors", "ai", "artificial", "intelligence", "memory", "engine", "neural", "manufacturing",
    "design", "supply", "chain", "expertise", "token", "event", "details", "accelerator", "distinct", "unveils", "3d", "printing", "additive", "inside", "what", "how", "why",
})
SOURCE_AGGREGATOR_HOSTS = frozenset({"news.google.com"})
GENERIC_PUBLICATION_MARKERS = ("britannica", "wion", "yahoo", "msn", "wikipedia", "daily mail", "daily express")
PRIMARY_PUBLISHER_MARKERS = ("newsroom", "developer", "official", "press", "global news")


def _event_title_tokens(signal: Signal) -> set[str]:
    title = signal.title.casefold().replace("’", "'")
    title = re.sub(r"\s+-\s+[^-]+$", "", title)
    return {token for token in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", title)
            if token not in EVENT_GROUP_STOPWORDS}


def _distinctive_event_token(token: str) -> bool:
    if token.isdigit() or re.fullmatch(r"(?:19|20)\d{2}", token):
        return False
    return any(character.isdigit() for character in token) or "-" in token


def _same_underlying_event(left: Signal, right: Signal) -> bool:
    if _story_key(left) == _story_key(right):
        return True
    left_tokens = _event_title_tokens(left)
    right_tokens = _event_title_tokens(right)
    shared = left_tokens & right_tokens
    distinctive = {token for token in shared if _distinctive_event_token(token)}
    if distinctive:
        return True
    return len(shared) >= 2 and len(shared) / min(len(left_tokens), len(right_tokens)) >= 0.5


def _event_groups(signals: list[Signal]) -> list[list[Signal]]:
    groups: list[list[Signal]] = []
    for signal in sorted(signals, key=lambda item: (item.identity, item.source, item.title)):
        matching = [group for group in groups
                    if any(_same_underlying_event(signal, other) for other in group)]
        if matching:
            merged = [signal]
            for group in matching:
                merged.extend(group)
                groups.remove(group)
            groups.append(merged)
        else:
            groups.append([signal])
    return groups


def _event_group_keys(signals: list[Signal]) -> dict[str, str]:
    keys: dict[str, str] = {}
    for group in _event_groups(signals):
        canonical = min((_story_key(signal) or signal.identity) for signal in group)
        for signal in group:
            keys[signal.identity] = "event:" + canonical
    return keys


def _event_group_key(signal: Signal, peers: list[Signal] | None = None) -> str:
    return _event_group_keys(peers or [signal])[signal.identity]


def _publisher_label(signal: Signal) -> str | None:
    host = (urlsplit(signal.url).hostname or "").casefold()
    if host in SOURCE_AGGREGATOR_HOSTS:
        if " - " in signal.title:
            return signal.title.rsplit(" - ", 1)[-1].strip() or None
        return None
    return host or signal.source.strip() or None


def _source_directness(signal: Signal) -> int:
    """Classify the underlying publisher, not the discovery transport."""
    publisher = _publisher_label(signal)
    if not publisher:
        return 0
    label = publisher.casefold()
    if any(marker in label for marker in GENERIC_PUBLICATION_MARKERS):
        return 1
    if signal.kind in ("official statement", "release notes"):
        return 3
    if any(marker in label for marker in PRIMARY_PUBLISHER_MARKERS):
        return 3
    title = re.sub(r"\s+-\s+[^-]+$", "", signal.title.casefold())
    publisher_tokens = [token for token in re.findall(r"[a-z0-9]+", label)
                        if token not in {"www", "com", "org", "net", "news", "blog", "developer", "global"}]
    if any(len(token) >= 4 and token in title for token in publisher_tokens):
        return 3
    return 2


def _enrichment_roster(plan: DiscoveryPlan, fetched: list[tuple[dict, list[Signal]]],
                       all_signals: list[Signal]) -> list[tuple[int, Signal]]:
    candidates = [(index, signal) for index, (_, rows) in enumerate(fetched)
                  for signal in rows if plan.requests[index].backend == "rss"
                  and not signal.enriched and len(signal.text.split()) < 80
                  and (not plan.profile or _pre_enrichment_priority(signal, plan, all_signals)[1] > 0)]
    group_keys = _event_group_keys([signal for _, signal in candidates])
    representatives = {}
    for pair in candidates:
        key = group_keys[pair[1].identity]
        previous = representatives.get(key)
        if previous is None or _pre_enrichment_priority(pair[1], plan, all_signals) > _pre_enrichment_priority(previous[1], plan, all_signals):
            representatives[key] = pair
    candidates = sorted(representatives.values(),
                        key=lambda pair: tuple(-value if isinstance(value, int) else value
                                               for value in _pre_enrichment_priority(pair[1], plan, all_signals)))
    return candidates[:min(ENRICHMENT_ATTEMPT_BUDGET, len(candidates))]


def _pre_enrichment_priority(signal: Signal, plan: DiscoveryPlan, all_signals: list[Signal]) -> tuple:
    profile = plan.profile
    text = f"{signal.title} {signal.text}".casefold()
    specific = max((weight for topic, weight in profile.get("specific_interests", {}).items()
                    if weight and profile_topic_matches(text, topic, signal.title)), default=0)
    broad = max((weight for topic, weight in profile.get("broad_interests", {}).items()
                 if weight and profile_topic_matches(text, topic, signal.title)), default=0)
    technical_terms = ("architecture", "processor", "cpu", "gpu", "chip", "semiconductor", "foundry",
                       "euv", "lithography", "wafer", "memory", "neural", "nvlink", "n4", "platform",
                       "infrastructure", "printing", "manufacturing", "fabrication", "research", "study",
                       "design", "system", "pulses", "inference", "accelerator")
    technical = sum(term in text for term in technical_terms)
    directness = _source_directness(signal)
    event = _story_key(signal)
    corroboration = len({_underlying_source_key(other) for other in all_signals
                          if _story_key(other) == event}) - 1
    lure_terms = ("britannica", "how to", "driver", "stock", "shares", "gains", "finance", "gaming",
                  "games", "benchmark", "list", "history", "overview", "million", "raises", "funding")
    lure_penalty = sum(term in text for term in lure_terms)
    try:
        freshness = max(0, 30 - (datetime.fromisoformat(plan.end) -
                                 datetime.fromisoformat(signal.published or plan.start)).days)
    except (TypeError, ValueError):
        freshness = 0
    score = specific * 100 + broad * 15 + technical * 35 + directness * 20
    score += max(0, corroboration) * 30 + freshness - lure_penalty * 100
    return (score, specific, technical, directness, max(0, corroboration), freshness, -lure_penalty, signal.identity)
