"""Bounded, credential-free discovery. Snapshots are the network/replay boundary."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Protocol
import unicodedata
from urllib.parse import urlencode, urlsplit
import xml.etree.ElementTree as ET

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
    publisher_name: str | None = None
    publisher_url: str | None = None
    author: str | None = None


# Topic vocabulary is explicit and inspectable, not inferred demographic data.
TERMS = {
    "computer_architecture": ("computer architecture", "microarchitecture", "instruction set", "cache", "memory hierarchy", "chip design", "hardware architecture", "eda", "asic", "formal verification", "hardware verification"),
    "risc_v": ("risc-v", "risc v"), "fpga": ("fpga", "field programmable", "logic synthesis", "rtl synthesis", "verilog", "vhdl", "place and route"),
    "memory_systems": ("memory system", "dram", "hbm", "cache", "memory hierarchy"),
    "computer_engineering": ("computer architecture", "processor", "cpu", "gpu", "embedded", "accelerator", "system-on-chip", "chip design", "hardware design", "asic", "eda", "formal verification", "hardware verification", "silicon"),
    "semiconductors": ("semiconductor", "chip", "transistor", "silicon", "foundry", "chip design", "asic", "eda", "lithography", "wafer", "euv", "photomask", "tsmc"),
    "nvidia": ("nvidia", "nvlink", "cuda"),
    "arm": ("arm architecture", "arm cpu", "cortex", "neoverse"),
    "intel": ("intel", "x86", "xeon", "intel foundry", "high-na euv"),
    "apple_silicon": ("apple silicon", "m-series", "neural engine"),
    "3d_technology": ("3d technology", "3d printing", "additive manufacturing"),
    "biorobotics": ("biorobotic", "bio-robot", "bio-inspired robot", "bio-inspired robotic", "biomimetic robot", "biomimetic", "soft robotics", "robot-assisted rehabilitation", "rehabilitation robotics", "assistive robotics", "wearable robot", "biohybrid robot"),
    "robotics": ("robotics", "robotic", "humanoid robot", "soft robotics", "robot locomotion", "robot manipulation", "bio-inspired robot", "robot prototype", "autonomous robot", "assistive robotics", "quadruped", "robot dog", "robot dogs", "legged robot", "mobile robot", "field robot"),
    "prosthetics": ("prosthetic limb", "prosthetic hand", "prosthetic arm", "prosthetic leg", "artificial limb", "bionic limb", "neuroprosthetic", "myoelectric", "myoelectric prosthesis", "amputee", "transfemoral", "transtibial", "prosthetic socket", "upper-limb prosthesis", "lower-limb prosthesis", "osseointegration"),
    "rehabilitation_engineering": ("rehabilitation engineering", "motor rehabilitation", "neurorehabilitation", "assistive robotics", "assistive technology", "wearable robotics", "rehabilitation robotics", "gait training"),
    "human_machine_interfaces": ("human-machine interface", "brain-computer interface", "neural interface", "myoelectric", "electromyography", "haptic", "wearable interface"),
    "wearable_assistive_systems": ("exoskeleton", "finger exoskeleton", "wearable robotics", "wearable robot", "assistive device", "assistive robotics", "soft exosuit"),
    "tendon_driven_mechanisms": ("tendon-driven", "tendon driven", "cable-driven", "series-elastic actuator", "compliant mechanism", "soft actuator"),
    "mechatronics": ("mechatronics", "mechatronic", "mechanical design", "robot mechanism", "electric drive", "embedded control", "linkage", "kinematics", "dynamics", "experimental hardware"),
    "actuators": ("actuator", "actuation", "series-elastic actuator", "soft actuator", "electric drive", "servo", "torque control", "brushless motor"),
    "control_systems": ("control system", "adaptive control", "embedded control", "closed-loop", "feedback control", "motor control", "state estimation"),
    "emg": ("electromyography", "semg", "emg", "myoelectric", "surface emg"),
    "biosignals": ("biosignal", "electromyography", "eeg", "electroencephalography", "neural signal", "brain-computer interface", "biomedical sensor"),
    "haptics": ("haptics", "haptic", "tactile feedback", "force feedback", "tactile interface", "sensory feedback"),
    "biomechanics": ("biomechanic", "locomotion", "gait", "musculoskeletal", "exoskeleton", "kinematic", "kinetic", "motion capture", "force plate", "neuromechanics", "motor control", "joint angle", "plantar pressure", "human movement"),
    "engineering": ("mechanical engineering", "engineering design", "mechanism", "robotics", "rehabilitation engineering", "assistive technology", "experimental hardware"),
    "design": ("industrial design", "product design", "human-centered design", "interaction design", "material design", "fabrication", "prototype", "bio-inspired design", "assistive design"),
    "architecture": ("architecture", "architectural", "urban design", "built environment", "structural design", "islamic architecture", "civic architecture"),
    "interfaces": ("human-computer interaction", "hci", "interface design", "interaction design", "tangible computing", "physical computing", "tactile interface", "experimental interface", "typography"),
    "tactile_computing": ("tangible computing", "tactile interface", "physical computing", "haptic interface", "tactile feedback"),
    "physical_computing": ("physical computing", "interactive installation", "creative electronics", "microcontroller", "tangible computing", "experimental hardware"),
    "technical_art": ("technical art", "creative technology", "generative art", "interactive installation", "digital art", "creative coding", "artistic engineering"),
    "craftsmanship": ("craftsmanship", "handmade", "artisan", "experimental fabrication", "maker project", "creative electronics", "weaving", "loom", "knitting", "textile", "beadwork", "restoration", "right to repair", "watchmaking", "woodworking", "metalworking", "machining", "ceramics", "bookbinding", "handcrafted", "mechanical invention"),
    "culture_arts": ("culture", "cultural", "arts", "visual art", "fine art", "literature", "book", "books", "poetry", "poem", "music", "film", "theater", "theatre", "exhibition", "museum", "cultural heritage"),
    "education": ("education", "educational", "teaching", "learning", "school", "university", "curriculum", "pedagogy", "learning science"),
    "pedagogy": ("pedagogy", "learning science", "evidence-based education", "experiential education", "inquiry-based learning", "project-based learning", "hands-on learning", "educational intervention", "teaching method", "university teaching"),
    "engineering_education": ("engineering education", "stem education", "engineering curriculum", "engineering laboratory", "robotics education", "medical education"),
    "student_agency": ("student autonomy", "learner agency", "student agency", "self-directed learning", "independent learning", "curiosity-driven learning", "intrinsic motivation", "critical thinking"),
    "child_development": ("child development", "children and technology", "screen exposure", "screen time", "physical-world learning", "early learning"),
    "biomedical": ("biomedical", "biomedicine", "medical device", "health technology", "medical engineering", "clinical research", "rehabilitation engineering", "assistive technology", "medical robotics", "biomaterials", "physiology", "human anatomy"),
    "neuroscience": ("neuroscience", "neural engineering", "neurorehabilitation", "motor control", "brain-computer interface", "neural interface"),
    "bioinformatics": ("bioinformatics", "computational biology", "genomics", "genome", "proteomics", "sequence analysis", "computational medicine", "transcriptomics", "single-cell", "aging biology"),
    "unusual_science": ("materials science", "complex systems", "unexpected finding", "scientific instrument", "natural phenomenon", "astronomy", "astrophysics", "exoplanet", "black hole", "solar system", "space science", "quantum", "entanglement", "entangle", "superconductor", "condensed matter", "evolutionary biology", "archaeology", "paleontology", "fossil", "pure mathematics", "mathematical proof", "physics", "laboratory experiment"),
    "open_source": ("open source", "open-source", "opensource", "linux", "kernel", "free software", "public repository", "github", "self-hosted", "freebsd", "nixos", "alpine linux", "package manager", "gnu/linux", "open-source implementation"),
    "software_projects": ("systems programming", "programming language", "reverse engineering", "developer tools", "cli tool", "creative coding", "software architecture", "compiler", "independent developer", "self-hosted"),
    "philosophy": ("philosophy", "philosophical", "ontology", "epistemology", "metaphysics", "phenomenology", "ethics", "philosophy of mind", "philosophy of science", "intellectual history"),
    "psychology": ("psychology", "psychological", "cognitive", "perception", "behavior", "mental model", "human motivation", "decision-making", "imagination"),
    "cognitive_science": ("cognitive science", "consciousness", "human cognition", "philosophy of mind", "mental model", "working memory", "cognitive load", "metacognition", "cognitive psychology", "embodied cognition", "cognitive neuroscience"),
    "religious_philosophy": ("philosophy of religion", "islamic philosophy", "islamic intellectual history", "sufi", "sufism", "metaphysics", "religious thought", "religious scholarship", "islamic art", "cultural history"),
    "mysticism": ("mysticism", "mystical", "spirituality", "spiritual", "contemplative", "meditation", "esoteric", "gnostic", "transcendence", "sufi"),
    "mindfulness": ("mindfulness", "meditation", "contemplative"),
    "science": ("research", "researchers", "experiment", "scientific", "physics", "quantum", "astronomy", "mathematics", "biology", "chemistry", "materials science", "geology", "archaeology"),
    "artificial_intelligence": ("artificial intelligence", "machine learning", "neural network", "deep learning", "open-weight", "open weight", "reasoning model", "ai agent", "agentic", "embodied ai", "robot learning", "interpretability", "inference"),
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
CONSUMER_LURE_TERMS = ("gaming", "video game", "video games", "gamescom", "geforce now", "game launch", "gamers", "play games", "battle royale", "esports", "steam deck", "anti-cheat")
HARDWARE_EVIDENCE = ("nvlink", "xpu", "cuda", "tensor", "hbm", "rack-scale", "data center", "inference", "accelerator", "semiconductor", "chip", "silicon", "microarchitecture", "instruction set", "processor", "cpu")
SPECIALIST_HARDWARE = ("nvlink", "xpu", "cuda", "tensor", "hbm", "rack-scale", "data center", "inference", "accelerator", "semiconductor", "microarchitecture", "instruction set")
BIOMECHANICS_CONTEXT = ("biomechanic", "gait", "locomotion", "kinematic", "kinetic", "force", "motion", "movement", "walking", "running", "swimming", "joint angle", "plantar pressure")
BIOMECHANICS_CORE_CONTEXT = ("biomechanic", "gait", "gait training", "locomotion", "kinematic", "kinetic", "motion capture", "force plate", "neuromechanics", "motor control", "joint angle", "joint kinematics", "plantar pressure", "movement analysis", "walking function", "walking speed", "stride length", "cadence", "neuromuscular control", "range of motion", "balance", "musculoskeletal", "exoskeleton")
BIOROBOTICS_CONTEXT = ("soft robotics", "bio-inspired", "biohybrid", "biomimetic", "robot-assisted rehabilitation", "rehabilitation robotics", "assistive robotics", "wearable robot", "prosthetic", "exoskeleton", "human-robot interaction")
PROSTHETICS_CONTEXT = ("prosthetic limb", "prosthetic hand", "prosthetic arm", "prosthetic leg", "artificial limb", "bionic limb", "neuroprosthetic", "myoelectric", "myoelectric prosthesis", "prosthetic socket", "upper-limb prosthesis", "lower-limb prosthesis", "osseointegration", "amputee", "transfemoral", "transtibial")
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

_WORD_TOKEN_RE = re.compile(r"\w+")
_PURE_WORD_RE = re.compile(r"\w+")
_ARCH_CONTEXT = (
    "building", "architect", "architects", "architectural", "pavilion",
    "museum", "urban", "facade", "timber", "concrete", "masonry",
    "housing", "courtyard", "mosque", "civic", "bridge", "bathhouse",
    "campus", "built environment", "urban design",
)
_OSS_CONTEXT = (
    "kernel", "compiler", "open source", "open-source", "source code",
    "free software", "gnu", "bsd", "nixos", "package manager",
)
_HARDWARE_TOPICS = BRANDED_TOPICS | {"computer_engineering", "computer_architecture", "semiconductors"}
_SEMI_HW_CONTEXT = SEMICONDUCTOR_CONTEXT + HARDWARE_DESIGN_CONTEXT


@dataclass(frozen=True, slots=True)
class TextIndex:
    """Pre-folded text + maximal \\w+ token set for O(1) exact word-boundary matching."""

    folded: str
    words: frozenset[str]

    @classmethod
    def from_text(cls, text: str) -> TextIndex:
        if not text:
            return cls("", frozenset())
        folded = text.lower() if text.isascii() else text.casefold()
        return cls(folded, frozenset(_WORD_TOKEN_RE.findall(folded)))


@lru_cache(maxsize=2048)
def _single_term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)")


@lru_cache(maxsize=1024)
def _compiled_vocab(vocabulary: tuple[str, ...]) -> tuple[frozenset[str], tuple[str, ...]]:
    single: set[str] = set()
    multi: list[str] = []
    seen_multi: set[str] = set()
    for raw in vocabulary:
        if not raw:
            continue
        folded = raw.lower() if raw.isascii() else raw.casefold()
        if _PURE_WORD_RE.fullmatch(folded):
            single.add(folded)
        elif folded not in seen_multi:
            seen_multi.add(folded)
            multi.append(folded)
    return frozenset(single), tuple(multi)


def has_term_indexed(index: TextIndex, vocabulary: tuple[str, ...]) -> bool:
    if not index.folded or not vocabulary:
        return False
    single, multi = _compiled_vocab(vocabulary)
    if single and not index.words.isdisjoint(single):
        return True
    folded = index.folded
    for term in multi:
        if term in folded and _single_term_pattern(term).search(folded):
            return True
    return False


def count_terms_indexed(index: TextIndex, vocabulary: tuple[str, ...], *, limit: int = 2) -> int:
    if not index.folded or not vocabulary or limit <= 0:
        return 0
    single, multi = _compiled_vocab(vocabulary)
    hits = len(index.words & single) if single else 0
    if hits >= limit:
        return limit
    folded = index.folded
    for term in multi:
        if term in folded and _single_term_pattern(term).search(folded):
            hits += 1
            if hits >= limit:
                return limit
    return hits


def has_term(text: str, vocabulary: tuple[str, ...]) -> bool:
    if not text or not vocabulary:
        return False
    return has_term_indexed(TextIndex.from_text(text), tuple(vocabulary))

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


def _topic_matches_indexed(index: TextIndex, topic: str) -> bool:
    if not has_term_indexed(index, terms(topic)):
        return False
    if topic == "prosthetics" and has_term_indexed(index, ORTHOPEDIC_IMPLANT_LURES):
        return False
    if topic in BRANDED_TOPICS:
        return has_term_indexed(index, BRAND_CONTEXT[topic])
    return True


def profile_topic_matches(
    text: str,
    topic: str,
    title: str | None = None,
    *,
    text_index: TextIndex | None = None,
    title_index: TextIndex | None = None,
) -> bool:
    """Require profile-topic meaning, not merely a discovery-query keyword."""
    t_idx = text_index if text_index is not None else TextIndex.from_text(text)
    if title_index is not None:
        h_idx = title_index
    elif title is not None:
        h_idx = TextIndex.from_text(title)
    else:
        h_idx = t_idx

    if not _topic_matches_indexed(t_idx, topic):
        return False
    if (title is not None or title_index is not None) and has_term_indexed(h_idx, PHILOSOPHY_HOUSEKEEPING):
        return False
    title_matches = _topic_matches_indexed(h_idx, topic)
    if (title is not None or title_index is not None) and not title_matches:
        if count_terms_indexed(t_idx, terms(topic), limit=2) < 2:
            return False
    if topic == "education":
        return has_term_indexed(t_idx, EDUCATION_CONTEXT)
    if topic == "biomedical":
        if not has_term_indexed(t_idx, BIOMEDICAL_ENGINEERING_CONTEXT):
            return False
    if topic == "biorobotics":
        if not has_term_indexed(t_idx, BIOROBOTICS_CONTEXT):
            return False
    if topic == "prosthetics":
        if not has_term_indexed(t_idx, PROSTHETICS_CONTEXT):
            return False
    if topic == "engineering":
        if not has_term_indexed(t_idx, ENGINEERING_CONTEXT):
            return False
    if topic == "psychology":
        if not has_term_indexed(t_idx, PSYCHOLOGY_CONCEPT_TERMS):
            return False
        if has_term_indexed(t_idx, PSYCHOLOGY_CLINICAL_LURES):
            if not has_term_indexed(h_idx, ("psychology", "psychological")):
                return False
    if topic in {"semiconductors", "computer_architecture", "computer_engineering", "fpga"}:
        if not has_term_indexed(h_idx, _SEMI_HW_CONTEXT) and count_terms_indexed(t_idx, _SEMI_HW_CONTEXT, limit=2) < 2:
            return False
    if topic == "mindfulness":
        if has_term_indexed(h_idx, PHILOSOPHY_HOUSEKEEPING):
            return False
        if has_term_indexed(t_idx, MINDFULNESS_LURES) and not has_term_indexed(t_idx, MINDFULNESS_CONTEXT):
            return False
        if not has_term_indexed(t_idx, MINDFULNESS_CONTEXT):
            return False
    if topic == "philosophy":
        if has_term_indexed(h_idx, PHILOSOPHY_HOUSEKEEPING):
            return False
        if has_term_indexed(t_idx, TECHNICAL_ONTOLOGY_LURES) and not has_term_indexed(t_idx, PHILOSOPHY_CONCEPTS):
            return False
    if topic == "biomechanics":
        if not has_term_indexed(h_idx, BIOMECHANICS_CORE_CONTEXT) and count_terms_indexed(t_idx, BIOMECHANICS_CORE_CONTEXT, limit=2) < 2:
            return False
    if topic == "design":
        if not has_term_indexed(h_idx, DESIGN_CONTEXT) and count_terms_indexed(t_idx, DESIGN_CONTEXT, limit=2) < 2:
            return False
    if topic == "architecture":
        if not has_term_indexed(t_idx, _ARCH_CONTEXT):
            return False
    if topic == "open_source":
        if has_term_indexed(h_idx, CONSUMER_LURE_TERMS):
            return False
        if has_term_indexed(t_idx, CONSUMER_LURE_TERMS) and not has_term_indexed(t_idx, _OSS_CONTEXT):
            return False
    if has_term_indexed(t_idx, AUTOMOTIVE_LURES) and not has_term_indexed(t_idx, HARDWARE_DESIGN_CONTEXT):
        return False
    if topic in _HARDWARE_TOPICS:
        if has_term_indexed(t_idx, COMPANY_EXPLAINER_LURES) and not (
            has_term_indexed(t_idx, SPECIALIST_HARDWARE) or has_term_indexed(t_idx, HARDWARE_DESIGN_CONTEXT)
        ):
            return False
        if has_term_indexed(t_idx, CONSUMER_LURE_TERMS) and not (
            has_term_indexed(t_idx, SPECIALIST_HARDWARE) or has_term_indexed(t_idx, HARDWARE_DESIGN_CONTEXT)
        ):
            return False
    return True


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

    biomed_topics = [t for t in focused_topics if t in {"biomedical", "prosthetics", "biomechanics", "biorobotics", "neuroscience", "bioinformatics", "health_medicine"}]
    if biomed_topics:
        pm_terms = " OR ".join(f'"{t}"[Title/Abstract]' for topic in biomed_topics[:3] for t in terms(topic)[:3])
        requests.append(Request("pubmed", "PubMed", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urlencode({
            "db": "pubmed", "term": f"({pm_terms})", "retmode": "json", "retmax": budgets.per_query,
            "datetype": "pdat", "mindate": f"{start:%Y/%m/%d}", "maxdate": f"{end:%Y/%m/%d}", "tool": "agu",
        }), biomed_topics[0], "research result"))

    edu_topics = [t for t in topics if t in {"education", "pedagogy", "engineering_education", "learner_autonomy", "critical_thinking", "student_agency"}]
    if edu_topics:
        edu_terms = " OR ".join(f'"{t}"' for topic in edu_topics[:2] for t in terms(topic)[:3])
        requests.append(Request("eric", "ERIC", "https://api.ies.ed.gov/eric/?" + urlencode({
            "search": f"({edu_terms}) AND publicationdateyear:[{end.year - 1} TO {end.year}]",
            "format": "json", "rows": budgets.per_query, "start": 0,
        }), edu_topics[0], "research result"))

    plos_feeds = (
        ("PLOS ONE", "https://journals.plos.org/plosone/feed/atom", "science"),
        ("PLOS Digital Health", "https://journals.plos.org/digitalhealth/feed/atom", "biomedical"),
    )
    for plos_name, plos_url, plos_topic in plos_feeds:
        if plos_topic in interests or "science" in interests:
            requests.append(Request("plos", plos_name, plos_url, plos_topic, "research result"))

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


class PubMedBackend:
    def normalize(self, data: bytes, request: Request, limit: int) -> list[Signal]:
        root = ET.fromstring(data)
        result: list[Signal] = []
        for article in root.findall(".//PubmedArticle")[:limit]:
            pmid = plain(article.findtext(".//PMID") or "")
            node = article.find(".//Article")
            if not pmid or node is None:
                continue
            title_el = node.find("ArticleTitle")
            title = plain("".join(title_el.itertext()) if title_el is not None else "")
            if not title:
                continue
            abstract = " ".join(
                plain("".join(part.itertext())) for part in node.findall("./Abstract/AbstractText")
            ).strip()
            authors = "; ".join(
                name for author in node.findall("./AuthorList/Author")
                if (name := plain(author.findtext("CollectiveName") or " ".join(filter(None, (author.findtext("ForeName"), author.findtext("LastName"))))))
            ) or None
            pub_date = node.find("./Journal/JournalIssue/PubDate")
            year_match = re.search(r"\b(19|20)\d{2}\b", plain((pub_date.findtext("Year") or pub_date.findtext("MedlineDate")) if pub_date is not None else ""))
            published, prec = (f"{year_match.group()}-01-01", "year") if year_match else (None, "unknown")
            journal = plain(node.findtext("./Journal/Title") or "") or "PubMed"
            result.append(Signal(
                f"pmid:{pmid}", title, f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "PubMed",
                published, abstract, request.kind, request.topic, "en",
                date_precision=prec, publisher_name=journal, author=authors,
            ))
        return result


class EricBackend:
    def normalize(self, data: bytes, request: Request, limit: int) -> list[Signal]:
        payload = json.loads(data)
        resp = payload.get("response", payload) if isinstance(payload, dict) else {}
        docs = resp.get("docs", resp.get("records", [])) if isinstance(resp, dict) else []
        if not isinstance(docs, list):
            raise ValueError("ERIC response has no records list")
        result: list[Signal] = []
        for row in docs[:limit]:
            if not isinstance(row, dict):
                continue
            rid = plain(str(row.get("id") or ""))
            title = plain(str(row.get("title") or ""))
            if not rid or not title:
                continue
            raw_years = row.get("publicationdateyear")
            years = raw_years if isinstance(raw_years, list) else [raw_years]
            year = next((str(y)[:4] for y in years if y and re.match(r"^(19|20)\d{2}", str(y))), None)
            raw_authors = row.get("author")
            authors = "; ".join(plain(str(a)) for a in (raw_authors if isinstance(raw_authors, list) else ([raw_authors] if raw_authors else [])) if a) or None
            result.append(Signal(
                f"eric:{rid}", title, f"https://eric.ed.gov/?id={rid}", "ERIC",
                f"{year}-01-01" if year else None, plain(str(row.get("description") or "")),
                request.kind, request.topic, "en", date_precision="year" if year else "unknown",
                publisher_name="ERIC", author=authors,
            ))
        return result


class PlosBackend(FeedBackend):
    def normalize(self, data: bytes, request: Request, limit: int) -> list[Signal]:
        rows = super().normalize(data, request, limit)
        cleaned: list[Signal] = []
        for sig in rows:
            text = sig.text
            if sig.author:
                byline = "by " + sig.author.replace("; ", ", ")
                if text.casefold().startswith(byline.casefold()):
                    text = text[len(byline):].lstrip(" .:;\t")
            cleaned.append(replace(sig, text=text, publisher_name=sig.publisher_name or request.source))
        return cleaned


BACKENDS: dict[str, Backend] = {
    "arxiv": FeedBackend(),
    "rss": FeedBackend(),
    "github": GitHubBackend(),
    "openalex": OpenAlexBackend(),
    "pubmed": PubMedBackend(),
    "eric": EricBackend(),
    "plos": PlosBackend(),
}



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
    if request.backend in ("pubmed", "eric", "plos"):
        return 5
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
async def capture(plan: DiscoveryPlan, path: Path, *, enrich_pages: bool = False) -> dict:
    """Capture a bounded, replayable discovery snapshot for OpenAlex, GitHub, arXiv, and RSS."""
    del enrich_pages  # Direct linked-page extraction lives in extract.py for opted-in feeds.
    budget = plan.budgets
    semaphore = asyncio.Semaphore(budget.concurrency)
    started = time.monotonic()
    async with httpx.AsyncClient(
        timeout=budget.request_seconds,
        follow_redirects=True,
        max_redirects=3,
        headers={"User-Agent": "agu/0.1 personal morning edition"},
    ) as client:
        async def fetch_one(request: Request) -> tuple[dict, list[Signal]]:
            observation: dict[str, object] = {"request": asdict(request)}
            try:
                async with asyncio.timeout(budget.request_seconds):
                    data, headers, status = await fetch_bytes(
                        client, semaphore, request.url, budget.response_bytes
                    )
                    if request.backend == "pubmed" and "esearch.fcgi" in request.url:
                        ids = json.loads(data).get("esearchresult", {}).get("idlist", [])
                        if not ids:
                            observation.update(status=status, normalized_count=0, enrichments=[])
                            return observation, []
                        efetch_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?" + urlencode({
                            "db": "pubmed", "id": ",".join(str(i) for i in ids[:budget.per_query]), "retmode": "xml", "tool": "agu",
                        })
                        data, headers, status = await fetch_bytes(client, semaphore, efetch_url, budget.response_bytes)
                rows = BACKENDS[request.backend].normalize(data, request, budget.per_query)
                observation.update(
                    status=status,
                    content_type=headers.get("content-type", ""),
                    sha256=hashlib.sha256(data).hexdigest(),
                    body=base64.b64encode(data).decode(),
                    normalized_count=len(rows),
                    enrichments=[],
                )
                return observation, rows
            except (httpx.HTTPError, ValueError, KeyError, TypeError, TimeoutError) as error:
                observation["error"] = safe_error(error)
                return observation, []

        tasks = [asyncio.create_task(fetch_one(request)) for request in plan.requests]
        done, pending = await asyncio.wait(tasks, timeout=budget.total_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        fetched = [
            task.result() if task in done else ({"request": asdict(request), "error": "total deadline"}, [])
            for task, request in zip(tasks, plan.requests)
        ]

    snapshot = {
        "schema": 1,
        "plan": asdict(plan),
        "captured_at": datetime.now(UTC).isoformat(),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "observations": [observation for observation, _ in fetched],
    }
    write_json(path, snapshot)
    return snapshot
