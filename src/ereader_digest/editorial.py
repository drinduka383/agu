"""Phase 2A.2: calibrated admission, utility, and marginal editorial assembly."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from .models import EditionItem, ReaderProfile, Story

# (parent, broad composition family, specificity). This is a small vocabulary,
# not a classifier. Unknown topics conservatively use specificity 1.
TOPICS = {
    "world": (None, "world", 1), "technology": (None, "technology", 1),
    "science": (None, "science", 1), "sport": (None, "sport", 1),
    "engineering": ("technology", "engineering", 1),
    "robotics": ("engineering", "engineering", 3),
    "prosthetics": ("engineering", "engineering", 3),
    "bci": ("engineering", "engineering", 3),
    "embedded_systems": ("engineering", "engineering", 3),
    "software_security": ("technology", "technology", 3),
    "formula_1": ("sport", "sport", 3),
    "transportation": ("world", "mobility", 3),
    "public_health": ("world", "public_health", 3),
    "disaster_response": ("world", "world", 3),
}
CONSEQUENCES = {
    "cross_border", "geopolitical_economic", "historic_scale",
    "widespread_safety", "major_science_technology",
}
DEPTH_VALUE = {"brief": 6, "standard": 10, "deep": 12}
MIN_MARGINAL = 50
OVERRUN_MIN_MARGINAL = 100
REFERENCE_BUDGET_SECONDS = 8 * 60
UTILITY_KINDS = {"practical", "professional", "intellectual"}


def validate_profile(profile: ReaderProfile) -> None:
    if type(profile.target_reading_minutes) is not int or profile.target_reading_minutes <= 0:
        raise ValueError("target_reading_minutes must be a positive integer")
    if not isinstance(profile.location, str) or not profile.location.strip():
        raise ValueError("location must be non-empty text")
    if not isinstance(profile.interests, dict) or any(
        not isinstance(topic, str) or not topic.strip()
        or type(level) is not int or level not in (1, 2, 3)
        for topic, level in profile.interests.items()
    ):
        raise ValueError("interests must map topic names to importance 1, 2, or 3")
    if len({topic.strip().casefold() for topic in profile.interests}) != len(profile.interests):
        raise ValueError("interest names must be unique ignoring case and whitespace")
    for values in (profile.preferred_sources, profile.nearby_regions, profile.tools):
        if not isinstance(values, (tuple, list)) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise ValueError("sources, nearby regions, and tools must be lists of non-empty text")


@dataclass(frozen=True, slots=True)
class Signals:
    public_importance: int
    personal_interest: int
    specificity: int
    matched_interest: str
    reader_utility: int
    geography: int
    freshness: int
    preferred_source: int
    confidence: int

    @property
    def topic_relevance(self) -> int:
        return self.personal_interest * self.specificity

    @property
    def score(self) -> int:
        return (4 * self.public_importance + 2 * self.topic_relevance
                + 3 * self.reader_utility + 2 * self.geography
                + self.freshness + self.preferred_source + self.confidence)


@dataclass(frozen=True, slots=True)
class Assessment:
    story: Story
    signals: Signals
    public_interest_priority: bool
    admission: str
    exclusion: str | None


@dataclass(frozen=True, slots=True)
class Marginal:
    story_id: str
    depth: str
    extra_seconds: int
    gross_value: int
    saturation_adjustment: int
    diversity_adjustment: int
    context_adjustment: int
    time_cost: int
    priority: bool

    @property
    def value(self) -> int:
        return (self.gross_value + self.saturation_adjustment + self.diversity_adjustment
                + self.context_adjustment - self.time_cost)


@dataclass(frozen=True, slots=True)
class EditorialResult:
    profile: ReaderProfile
    now: datetime
    ranking: tuple[Assessment, ...]
    items: tuple[EditionItem, ...]
    trace: tuple[Marginal, ...]

    @property
    def used_seconds(self) -> int:
        return sum(item.estimated_reading_seconds for item in self.items)

    @property
    def ceiling_seconds(self) -> int:
        return budget_ceiling(self.profile)


def budget_ceiling(profile: ReaderProfile) -> int:
    target = profile.target_reading_minutes * 60
    return target + min(60, target // 20)  # up to 5%, capped at one minute


def _validate_story(story: Story) -> None:
    if (not isinstance(story.id, str) or not story.id.strip()
            or not isinstance(story.title, str) or not story.title.strip() or not story.source_items):
        raise ValueError("story requires an ID, title, and source items")
    for labels in (story.topics, story.locations, story.broader_consequences,
                   story.utility_kinds, story.utility_topics, story.utility_locations, story.utility_tools, story.context_for):
        if not isinstance(labels, (tuple, list)) or any(
            not isinstance(label, str) or not label.strip() for label in labels
        ):
            raise ValueError("story annotations must be lists of non-empty labels")
    if set(story.broader_consequences) - CONSEQUENCES:
        raise ValueError("unknown broader-consequence annotation")
    if set(story.utility_kinds) - UTILITY_KINDS:
        raise ValueError("unknown utility-kind annotation")
    if story.id in story.context_for:
        raise ValueError("a story cannot provide context for itself")
    if story.scope not in {"local", "regional", "global"}:
        raise ValueError("story scope must be local, regional, or global")
    if any(type(value) is not int or value not in range(4)
           for value in (story.public_importance, story.confidence, story.utility_level)):
        raise ValueError("importance, confidence, and utility must be integers from 0 to 3")
    if not story.options or len({option.depth for option in story.options}) != len(story.options):
        raise ValueError("story must have unique presentation depths")
    for option in story.options:
        if (option.depth not in DEPTH_VALUE or type(option.reading_seconds) is not int
                or option.reading_seconds <= 0):
            raise ValueError("presentation requires a known depth and positive integer seconds")
    ordered = sorted(story.options, key=lambda option: DEPTH_VALUE[option.depth])
    if any(left.reading_seconds >= right.reading_seconds for left, right in zip(ordered, ordered[1:])):
        raise ValueError("deeper presentations must cost more reading time")
    for item in story.source_items:
        if not item.key or not item.source_id:
            raise ValueError("source document requires an item key and source ID")
        timestamp = item.published_at or item.first_seen_at
        if not isinstance(timestamp, datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("source timestamps must be timezone-aware")


def merge_stories(candidates: tuple[Story, ...]) -> tuple[Story, ...]:
    """Merge only equal, explicitly assigned event IDs; never infer topic similarity."""
    groups: dict[str, Story] = {}
    item_owners: dict[str, str] = {}
    for story in candidates:
        _validate_story(story)
        previous = groups.get(story.id)
        if previous and replace(previous, source_items=()) != replace(story, source_items=()):
            raise ValueError(f"conflicting annotations for story {story.id}")
        documents = {item.key: item for item in previous.source_items} if previous else {}
        for item in story.source_items:
            if item.key in item_owners and item_owners[item.key] != story.id:
                raise ValueError("one source document cannot belong to multiple candidate stories")
            if item.key in documents and documents[item.key] != item:
                raise ValueError("conflicting source documents with the same identity")
            item_owners[item.key] = story.id
            documents[item.key] = item
        groups[story.id] = replace(story, source_items=tuple(documents[key] for key in sorted(documents)))
    return tuple(groups[key] for key in sorted(groups))


def _labels(values) -> set[str]:
    return {value.strip().casefold() for value in values}


def family(story: Story) -> str:
    topic = story.topics[0].strip().casefold() if story.topics else "general"
    return TOPICS.get(topic, (None, topic, 1))[1]


def _geography(locations: tuple[str, ...], profile: ReaderProfile) -> int:
    places = _labels(locations)
    if profile.location.strip().casefold() in places:
        return 3
    return 2 if places.intersection(_labels(profile.nearby_regions)) else 0


def assess_story(story: Story, profile: ReaderProfile, now: datetime) -> Assessment:
    """Admission uses substantive evidence, independently of ranking bonuses."""
    interests = {key.strip().casefold(): value for key, value in profile.interests.items()}
    matches = [(0, 0, "")]
    for topic in _labels(story.topics):
        while topic:
            parent, _, specificity = TOPICS.get(topic, (None, topic, 1))
            if topic in interests:
                matches.append((interests[topic], specificity, topic))
            topic = parent
    personal, specificity, matched = min(matches, key=lambda m: (-m[0] * m[1], m[2]))
    geography = _geography(story.locations, profile)
    # Utility requires declared applicability, not just a matching article tag.
    topic_utility = max((min(interests.get(topic, 0), story.utility_level,
                             3 if TOPICS.get(topic, (None, topic, 1))[2] == 3 else 1)
                         for topic in _labels(story.utility_topics)), default=0)
    location_utility = min(story.utility_level, _geography(story.utility_locations, profile))
    if "practical" in _labels(story.utility_kinds) and story.utility_level >= 2:
        location_utility = max(
            location_utility,
            min(story.utility_level, _geography(story.locations, profile)),
        )
    utility = max(
        topic_utility,
        location_utility,
        story.utility_level if _labels(story.utility_tools).intersection(_labels(profile.tools)) else 0,
    )
    age = now - story.published_at
    freshness = (0 if age < timedelta(0) or age > timedelta(hours=24)
                 else 2 if age <= timedelta(hours=6) else 1 if age <= timedelta(hours=12) else 0)
    sources = {item.source_id for item in story.source_items}
    signals = Signals(
        story.public_importance, personal, specificity, matched, utility, geography, freshness,
        1 if sources.intersection(profile.preferred_sources) else 0, story.confidence,
    )
    broader = bool(story.broader_consequences)
    important = story.public_importance >= 2 and (broader or geography >= 2)
    strong_specific_interest = (
        signals.personal_interest == 3 and signals.specificity == 3 and story.utility_level >= 1
    )
    relevant = strong_specific_interest or (signals.topic_relevance >= 6 and utility >= 1) or utility >= 2
    contextual = bool(story.context_for) and story.utility_level >= 2
    priority = story.public_importance == 3 and (broader or (geography == 3 and utility >= 2))
    admission = "important" if important else "reader-relevant" if relevant else "context-only" if contextual else "rejected"
    exclusion = None
    if age < timedelta(0):
        exclusion = "future-dated event"
    elif age > timedelta(hours=24):
        exclusion = "outside the 24-hour candidate window"
    elif story.confidence < 2:
        exclusion = "insufficient source confidence (requires 2 or 3)"
    elif story.scope == "local" and not geography and not broader and utility < 2 and not contextual:
        exclusion = "distant local event without broader consequences or direct utility"
    elif admission == "rejected":
        exclusion = "no material importance, reader utility/relevance, or edition context"
    if exclusion:
        admission = "rejected"
        priority = False
    return Assessment(story, signals, priority, admission, exclusion)


def marginal_actions(
    row: Assessment,
    chosen: dict[str, EditionItem],
    target_seconds: int = REFERENCE_BUDGET_SECONDS,
) -> tuple[Marginal, ...]:
    """Counterfactual additions/upgrades against the actual current edition."""
    previous = chosen.get(row.story.id)
    old_depth = DEPTH_VALUE[previous.presentation_depth] if previous else 0
    old_seconds = previous.estimated_reading_seconds if previous else 0
    same_family = sum(family(item.story) == family(row.story) for key, item in chosen.items() if key != row.story.id)
    families = {family(item.story) for item in chosen.values()}
    seen_topics = set().union(*(_labels(item.story.topics) for item in chosen.values()))
    novelty = (30 if family(row.story) not in families else
               10 if row.signals.specificity == 3 and row.signals.matched_interest not in seen_topics else 0)
    contextual = bool(set(row.story.context_for).intersection(chosen))
    result = []
    for option in row.story.options:
        if DEPTH_VALUE[option.depth] <= old_depth:
            continue
        gross = row.signals.score * (DEPTH_VALUE[option.depth] - old_depth)
        extra = option.reading_seconds - old_seconds
        result.append(Marginal(
            row.story.id, option.depth, extra, gross,
            gross // (1 + same_family) - gross,
            0 if previous else novelty,
            0 if previous or not contextual else 30 * row.story.utility_level,
            extra * 2 * REFERENCE_BUDGET_SECONDS**2 // (5 * max(REFERENCE_BUDGET_SECONDS, target_seconds)**2),
            row.public_interest_priority and previous is None,
        ))
    return tuple(result)


def marginal_floor(target_seconds: int, used_seconds: int) -> int:
    """Relax composition only while a larger edition has substantial room."""
    remaining = max(0, target_seconds - used_seconds)
    if target_seconds >= 20 * 60 and remaining >= 8 * 60:
        return 30
    if target_seconds >= 12 * 60 and remaining >= 4 * 60:
        return 40
    return MIN_MARGINAL


def _marginal_order(action: Marginal) -> tuple:
    return (-action.priority, -action.value, action.extra_seconds, action.story_id, action.depth)


def _reference_value(row: Assessment, chosen: dict[str, EditionItem], action: Marginal) -> int:
    return next(
        candidate.value
        for candidate in marginal_actions(row, chosen, REFERENCE_BUDGET_SECONDS)
        if candidate.depth == action.depth
    )


def rejection_reason(row: Assessment, result: EditorialResult) -> str:
    if row.exclusion:
        return row.exclusion
    chosen = {item.story.id: item for item in result.items}
    if row.admission == "context-only" and not set(row.story.context_for).intersection(chosen):
        return "context target was not selected; context alone cannot start an edition"
    actions = marginal_actions(row, chosen, result.profile.target_reading_minutes * 60)
    if row.story.id not in chosen and actions:
        actions = (min(actions, key=lambda action: action.extra_seconds),)
    if not actions:
        return "deepest supplied treatment already selected"
    floor = marginal_floor(result.profile.target_reading_minutes * 60, result.used_seconds)
    if max(action.value for action in actions) < floor:
        return "insufficient marginal contribution at the remaining-budget quality floor; no padding"
    if all(result.used_seconds + action.extra_seconds > result.ceiling_seconds
           for action in actions if action.value >= floor):
        return "remaining treatments exceed the target plus bounded tolerance"
    return "overrun would require a stronger marginal contribution"


def select_edition(
    candidates: tuple[Story, ...], profile: ReaderProfile, *, now: datetime
) -> EditorialResult:
    """Expand a stable editorial agenda with a budget-responsive marginal floor.

    Base scoring is budget-independent. No selected story is evicted. A shorter budget may skip an unaffordable action
    and take a smaller fallback, so cross-budget continuity is soft, not a subset law.
    """
    validate_profile(profile)
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("selection clock must be timezone-aware")
    assessed = tuple(assess_story(story, profile, now) for story in merge_stories(candidates))
    ranking = tuple(sorted(assessed, key=lambda row: (
        bool(row.exclusion), -int(row.public_interest_priority), -row.signals.score,
        -row.story.published_at.timestamp(), row.story.id,
    )))
    target, ceiling = profile.target_reading_minutes * 60, budget_ceiling(profile)
    chosen: dict[str, EditionItem] = {}
    trace: list[Marginal] = []
    used = 0
    by_id = {row.story.id: row for row in assessed}
    # ponytail: small-pool greedy scan; cache family exposure if profiling warrants it.
    # Give up a global optimum for stable, inspectable expansion.
    while True:
        available = []
        for row in ranking:
            if row.exclusion or (row.admission == "context-only" and not set(row.story.context_for).intersection(chosen)):
                continue
            actions = marginal_actions(row, chosen, target)
            # A new story starts at its least-cost responsible supplied treatment;
            # depth increases then compete with adding another useful dimension.
            if row.story.id not in chosen and actions:
                actions = (min(actions, key=lambda action: action.extra_seconds),)
            for action in actions:
                if action.value < marginal_floor(target, used) or used + action.extra_seconds > ceiling:
                    continue
                if (used + action.extra_seconds > target
                        and _reference_value(row, chosen, action) < OVERRUN_MIN_MARGINAL):
                    continue
                available.append(action)
        if not available:
            break
        action = min(available, key=_marginal_order)
        story = by_id[action.story_id].story
        option = next(option for option in story.options if option.depth == action.depth)
        chosen[story.id] = EditionItem(story, story.topics[0] if story.topics else "general", option.depth, option.reading_seconds)
        used += action.extra_seconds
        trace.append(action)
    return EditorialResult(profile, now, ranking, tuple(chosen.values()), tuple(trace))
