"""Bounded, credential-free discovery. Snapshots are the network/replay boundary."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import asdict, dataclass, replace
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
EDUCATION_CONTEXT = ("engineering education", "science education", "technology education", "computer science education", "robotics education", "medical education", "biomedical education", "design education", "stem education", "engineering student", "science student", "technical curriculum", "student agency", "academic model", "academic models", "academic opportunity", "academic opportunities", "curriculum design", "pedagogy", "teaching method", "learning system", "instructional design", "course design", "classroom teaching", "student learning", "educational program", "degree program", "coursework")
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
        requests.append(Request("openalex", "OpenAlex", "https://api.openalex.org/works?" + urlencode({
            "search": " OR ".join(terms(topic)[:4]),
            "filter": f"from_publication_date:{start:%Y-%m-%d},to_publication_date:{end:%Y-%m-%d}",
            "per-page": budgets.per_query, "sort": "publication_date:desc"}), topic, "research result"))
    for topic in academic_topics[:3]:
        query = f"({ACADEMIC[topic]}) AND submittedDate:[{start:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}]"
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
            identity = url.split("?")[0].rstrip("/")
            if request.backend == "arxiv":
                identity = re.sub(r"v\d+$", "", identity.replace("http:", "https:"))
            result.append(Signal(identity, title, url, request.source, published, clean_content,
                                 request.kind, request.topic, entry.get("language") or request.language,
                                 request.local, image, event_date=event_date))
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
                enrichments = []
                if request.backend == "rss":
                    # Bounded page recovery also follows Google News article links.  The
                    # feed entry is often only a title and source label, while the
                    # redirected URL carries the canonical publisher page.
                    for row in rows[:min(6, budget.per_query)]:
                        if len(row.text.split()) >= 80:
                            continue
                        try:
                            targets = [row.url]
                            page, _, page_status = await fetch_bytes(
                                client, semaphore, row.url,
                                min(budget.response_bytes, 750_000))
                            if urlsplit(row.url).hostname == "news.google.com":
                                document = html.fromstring(page)
                                targets.extend(
                                    href for href in document.xpath("//a/@href")
                                    if href.startswith(("http://", "https://"))
                                    and urlsplit(href).hostname != "news.google.com"
                                )
                            for target in targets[:3]:
                                if target != row.url:
                                    page, _, page_status = await fetch_bytes(
                                        client, semaphore, target,
                                        min(budget.response_bytes, 750_000))
                                page_text = plain(page.decode("utf-8", "ignore"))[:12_000]
                                if len(page_text.split()) > len(row.text.split()) + 20:
                                    enrichments.append({"identity": row.identity, "text": page_text,
                                                        "status": page_status, "source": target})
                                    break
                        except (httpx.HTTPError, ValueError, TimeoutError):
                            continue
                observation.update(status=status, content_type=headers.get("content-type", ""),
                                 sha256=hashlib.sha256(data).hexdigest(), body=base64.b64encode(data).decode(),
                                 normalized_count=len(rows), enrichments=enrichments,
                                 enrichment_count=len(enrichments))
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
        rows = BACKENDS[request.backend].normalize(data, request, budget.per_query)
        enrichment_map = {item["identity"]: item["text"] for item in observation.get("enrichments", [])}
        result.extend(replace(signal, text=enrichment_map[signal.identity], enriched=True)
                      if signal.identity in enrichment_map else signal for signal in rows)
    return bounded_signals(result, budget.per_topic_provider, budget.per_topic, budget.candidates)


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    temporary.replace(path)

# Versioned capture path: thin-pool priority, globally bounded attempts, and
# durable failure records.  This intentionally leaves editorial stages untouched.
ENRICHMENT_ATTEMPT_BUDGET = 24


def _pre_enrichment_priority(signal: Signal, plan: DiscoveryPlan, all_signals: list[Signal]) -> tuple[int, int, int, int, str]:
    profile = plan.profile
    text = f"{signal.title} {signal.text}".casefold()
    specific = max((weight for topic, weight in profile.get("specific_interests", {}).items()
                    if weight and profile_topic_matches(text, topic, signal.title)), default=0)
    broad = max((weight for topic, weight in profile.get("broad_interests", {}).items()
                 if weight and profile_topic_matches(text, topic, signal.title)), default=0)
    directness = 2 if signal.source and "google news" not in signal.source.casefold() else 1
    corroboration = sum(1 for other in all_signals if other.identity != signal.identity and
                        (other.title.casefold() == signal.title.casefold()))
    lure_terms = ("stock", "shares", "gains", "funding", "raises", "million", "gaming", "games")
    lure_penalty = sum(term in text for term in lure_terms)
    insufficiency = max(0, 80 - len(signal.text.split()))
    return (specific * 100 + broad * 20 + directness * 10 + corroboration * 15
            + insufficiency - lure_penalty * 12, specific, directness, corroboration, signal.identity)


async def capture(plan: DiscoveryPlan, path: Path) -> dict:
    """Capture feeds, then enrich a globally bounded pre-enrichment priority roster."""
    budget = plan.budgets
    semaphore = asyncio.Semaphore(budget.concurrency)
    started = time.monotonic()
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
        selected = _enrichment_roster(plan, fetched, all_signals)
        selected_event_groups = _event_group_keys([signal for _, signal in selected])
        selected_ids = {signal.identity for _, signal in selected}
        for index, signal in selected:
            observation = fetched[index][0]
            request = plan.requests[index]
            record = {"candidate_id": signal.identity,
                      "event_group": selected_event_groups[signal.identity],
                      "story_id": fingerprint({"title": re.sub(r"\W+", " ", signal.title.casefold()).strip()}),
                      "requested_url": signal.url, "requested_source": request.source,
                      "outcome": "failure", "status": None, "canonical_url": None,
                      "failure_category": None, "bytes_recovered": 0, "text_words": 0}
            try:
                page, _, page_status = await fetch_bytes(client, semaphore, signal.url,
                                                         min(budget.response_bytes, 750_000))
                targets = [signal.url]
                if urlsplit(signal.url).hostname == "news.google.com":
                    document = html.fromstring(page)
                    targets.extend(href for href in document.xpath("//a/@href")
                                   if href.startswith(("http://", "https://")) and
                                   urlsplit(href).hostname != "news.google.com")
                for target in targets[:3]:
                    if target != signal.url:
                        page, _, page_status = await fetch_bytes(client, semaphore, target,
                                                                 min(budget.response_bytes, 750_000))
                    page_text = plain(page.decode("utf-8", "ignore"))[:12_000]
                    words = len(page_text.split())
                    if words > len(signal.text.split()) + 20:
                        record.update(outcome="success", status=page_status, canonical_url=target,
                                      bytes_recovered=len(page), text_words=words,
                                      text_sha256=hashlib.sha256(page_text.encode()).hexdigest())
                        observation["enrichments"].append({"identity": signal.identity, "text": page_text,
                                                           "status": page_status, "source": target})
                        break
                else:
                    record.update(status=page_status, canonical_url=targets[0],
                                  failure_category="extraction_insufficient")
            except httpx.HTTPStatusError as error:
                record.update(status=error.response.status_code, failure_category="http_status")
            except httpx.HTTPError:
                record["failure_category"] = "network"
            except TimeoutError:
                record["failure_category"] = "timeout"
            except ValueError:
                record["failure_category"] = "invalid_or_oversize_response"
            except Exception:
                record["failure_category"] = "extraction_error"
            observation["enrichment_attempts"].append(record)
            observation["enrichment_attempt_count"] += 1
            observation["enrichment_count"] = len(observation["enrichments"])
        for observation, rows in fetched:
            observation.pop("_rows", None)
    snapshot = {"schema": 1, "plan": asdict(plan), "captured_at": datetime.now(UTC).isoformat(),
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "enrichment_budget": ENRICHMENT_ATTEMPT_BUDGET,
                "enrichment_roster": [signal.identity for _, signal in selected],
                "enrichment_event_roster": [selected_event_groups[signal.identity] for _, signal in selected],
                "observations": [observation for observation, _ in fetched]}
    write_json(path, snapshot)
    return snapshot


def _pre_enrichment_priority(signal: Signal, plan: DiscoveryPlan, all_signals: list[Signal]) -> tuple:
    """Rank only thin, relevant candidates before any page retrieval."""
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
    directness = 3 if "google news" not in signal.source.casefold() else 1
    corroboration = sum(1 for other in all_signals
                        if other.identity != signal.identity and
                        other.title.casefold() == signal.title.casefold())
    lure_terms = ("britannica", "how to", "driver", "stock", "shares", "gains", "finance", "gaming",
                  "games", "benchmark", "list", "history", "overview", "million", "raises", "funding")
    lure_penalty = sum(term in text for term in lure_terms)
    try:
        freshness = max(0, 30 - (datetime.fromisoformat(plan.end) -
                                 datetime.fromisoformat(signal.published or plan.start)).days)
    except (TypeError, ValueError):
        freshness = 0
    # Insufficiency is an eligibility gate, never a positive score component.
    score = specific * 100 + broad * 15 + technical * 35 + directness * 20
    score += corroboration * 30 + freshness - lure_penalty * 80
    return (score, specific, technical, directness, corroboration, freshness, -lure_penalty, signal.identity)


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
