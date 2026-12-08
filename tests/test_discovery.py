import asyncio
import base64
from dataclasses import asdict
from datetime import UTC, datetime
import json
import hashlib
from ereader_digest.discovery import (
    Budgets,
    DiscoveryPlan,
    FeedBackend,
    Request,
    Signal,
    bounded_signals,
    capture,
    compile_plan,
    normalize_snapshot,
    parse_event_date,
    profile_topic_matches,
    round_robin_requests,
)
from ereader_digest.models import ReaderProfile


def _signal(topic: str, source: str, number: int) -> Signal:
    return Signal(
        f"{topic}-{source}-{number}",
        f"{topic} {source} {number}",
        f"https://example.test/{topic}/{source}/{number}",
        source,
        "2026-09-12T00:00:00+00:00",
        "source text",
        "analysis",
        topic,
        "en",
    )



def _snapshot(request: Request, payload: bytes, enrichment_text: str | None = None) -> dict:
    budget = Budgets(queries=1)
    rows = FeedBackend().normalize(payload, request, budget.per_query)
    enrichments = []
    if enrichment_text is not None:
        enrichments.append({"identity": rows[0].identity, "text": enrichment_text,
                            "status": 200, "source": rows[0].url})
    observation = {
        "request": asdict(request),
        "status": 200,
        "content_type": "application/rss+xml",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "body": base64.b64encode(payload).decode(),
        "normalized_count": len(rows),
        "enrichments": enrichments,
        "enrichment_count": len(enrichments),
    }
    plan = DiscoveryPlan(1, "2026-09-13T08:00:00+00:00", "2026-09-06T08:00:00+00:00",
                         {}, budget, (request,))
    return {"schema": 1, "plan": asdict(plan), "captured_at": "2026-09-13T08:00:00+00:00",
            "elapsed_seconds": 0.0, "observations": [observation]}


def test_round_robin_requests_allocates_one_topic_per_pass_and_deduplicates_urls():
    requests = [
        Request("rss", "first-a", "https://example.test/a", "first", "analysis"),
        Request("rss", "first-b", "https://example.test/b", "first", "analysis"),
        Request("rss", "second-a", "https://example.test/c", "second", "analysis"),
        Request("rss", "second-duplicate", "https://example.test/b", "second", "analysis"),
        Request("rss", "third-a", "https://example.test/d", "third", "analysis"),
    ]

    selected = round_robin_requests(requests, 5)

    assert [request.topic for request in selected] == ["first", "second", "third", "first"]
    assert len({request.url for request in selected}) == len(selected)


def test_bounded_signals_caps_each_topic_provider_and_topic_fairly():
    signals = [
        _signal(topic, source, number)
        for topic in ("alpha", "beta")
        for source in ("provider-a", "provider-b")
        for number in range(5)
    ]

    selected = bounded_signals(signals, per_topic_provider=2, per_topic=3, candidates=20)

    topic_counts = {}
    bucket_counts = {}
    for signal in selected:
        topic_counts[signal.topic] = topic_counts.get(signal.topic, 0) + 1
        key = signal.topic, signal.source
        bucket_counts[key] = bucket_counts.get(key, 0) + 1
    assert len(selected) == 6
    assert max(topic_counts.values()) <= 3
    assert max(bucket_counts.values()) <= 2


def test_compile_plan_includes_explicit_breadth_requests_and_new_strategy_version():
    profile = ReaderProfile(
        target_reading_minutes=12,
        location="Prishtina, Kosovo",
        interests={},
        languages=("en",),
        broad_interests={"science": 3, "technology": 2, "culture_arts": 1},
        specific_interests={"biorobotics": 3, "prosthetics": 2},
    )

    plan = compile_plan(profile, datetime(2026, 9, 13, 8, tzinfo=UTC), budgets=Budgets(queries=12))

    assert plan.version == 7
    assert {request.topic for request in plan.requests} >= {"science", "technology", "culture_arts"}
    assert any(request.source == "Google News · breadth · science" for request in plan.requests)
    assert len(plan.requests) <= 12
    assert len({request.url for request in plan.requests}) == len(plan.requests)





def test_drins_plan_adds_domain_sources_and_domain_queries():
    profile = ReaderProfile(
        target_reading_minutes=12,
        location="Prishtina, Kosovo",
        interests={},
        languages=("en",),
        broad_interests={"science": 3, "technology": 2},
        specific_interests={
            "biorobotics": 3, "prosthetics": 3, "biomechanics": 3,
            "engineering": 3, "design": 2, "biomedical": 2,
        },
    )

    plan = compile_plan(profile, datetime(2026, 9, 14, 8, tzinfo=UTC), budgets=Budgets(queries=50))
    sources = {request.source for request in plan.requests}

    assert {"MIT News Robotics", "The Robot Report", "eLife"} <= sources
    query_by_topic = {request.topic: request.url for request in plan.requests if request.source.startswith("Google News")}
    assert "robot-assisted+rehabilitation" in query_by_topic["biorobotics"]
    assert "sensory+feedback" in query_by_topic["prosthetics"]


def test_profile_matching_accepts_specific_biomedical_engineering_vocabulary():
    assert profile_topic_matches(
        "A wearable robot provides robot-assisted rehabilitation for human-robot interaction studies.",
        "biorobotics", "Wearable robot for robot-assisted rehabilitation",
    )
    assert profile_topic_matches(
        "A myoelectric upper-limb prosthesis adds sensory feedback for amputee users.",
        "prosthetics", "Myoelectric upper-limb prosthesis with sensory feedback",
    )
    assert profile_topic_matches(
        "Motion capture and force plate measurements quantify neuromechanics and motor control.",
        "biomechanics", "Motion capture and force plate biomechanics",
    )
def test_profile_matching_uses_complete_terms_and_topic_context():
    assert not profile_topic_matches(
        "Artificial intelligence hardware uses a field-effect transistor for urease sensing.",
        "culture_arts",
        "Artificial intelligence hardware",
    )
    assert not profile_topic_matches(
        "A reduced graphene oxide field-effect transistor detects urease activity.",
        "semiconductors",
        "Urease activity sensing with a field-effect transistor",
    )
    assert profile_topic_matches(
        "The foundry uses high-NA EUV lithography for a new semiconductor process node and wafer line.",
        "semiconductors",
        "Foundry prepares high-NA EUV semiconductor manufacturing",
    )


def test_profile_matching_rejects_broad_professional_keyword_leaks():
    assert not profile_topic_matches(
        "School principals improve teacher instructional efficacy and learning outcomes.",
        "education",
        "Leadership approaches of elementary-school principals",
    )
    assert profile_topic_matches(
        "A robotics education curriculum teaches engineering students assistive-device design.",
        "education",
        "Robotics education for engineering students",
    )
    assert not profile_topic_matches(
        "Mindfulness statistically mediates job crafting and teacher work engagement.",
        "mindfulness",
        "Emotional intelligence and EFL teacher work engagement",
    )
    assert not profile_topic_matches(
        "News, links, and professional announcements for philosophers.",
        "philosophy",
        "Placement & AOS weekly update",
    )



def test_profile_matching_requires_specialist_domain_context():
    assert not profile_topic_matches(
        "Robotics companies announce revenue growth and a new market strategy.",
        "engineering", "Robotics company growth and strategy",
    )
    assert profile_topic_matches(
        "A robotics controller uses an actuator and sensor for motion control in a prototype.",
        "engineering", "Robotics controller with actuator and sensor",
    )
    assert not profile_topic_matches(
        "Clinical research reports disease prevalence and patient outcomes.",
        "biomedical", "Clinical research reports disease prevalence",
    )
    assert profile_topic_matches(
        "Biomedical engineering develops a patient-specific medical device with a biosensor.",
        "biomedical", "Biomedical engineering medical device",
    )


def test_profile_matching_rejects_domain_ontology_and_generic_research_as_philosophy_or_education():
    assert not profile_topic_matches(
        "OrthoGather supports orthology-based proteome comparison and Gene Ontology enrichment.",
        "philosophy", "OrthoGather: Gene Ontology enrichment",
    )
    assert not profile_topic_matches(
        "Researchers at the University of Sydney report findings from the Faculty of Medicine.",
        "education", "Scientists discover the human heart can regrow muscle",
    )
    assert profile_topic_matches(
        "Inquiry-based pedagogy supports student learning through a groundwater curriculum.",
        "education", "Inquiry-Based Pedagogy and Groundwater Education",
    )


def test_parse_event_date_accepts_numeric_and_named_dates():
    assert parse_event_date("2026-09-20") == "2026-09-20"
    assert parse_event_date("20 September 2026") == "2026-09-20"
    assert parse_event_date("September 20th, 2026") == "2026-09-20"
    assert parse_event_date("2026-02-30") is None


def test_feed_backend_extracts_event_date_only_for_local_requests():
    payload = b'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Local exhibition</title><link>https://local.test/event</link>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Join us on 20 September 2026.</description></item>
    </channel></rss>'''
    local = Request("rss", "Local", "https://local.test/feed", "local", "web search", True)
    remote = Request("rss", "Remote", "https://remote.test/feed", "science", "research news")

    local_signal = FeedBackend().normalize(payload, local, 5)[0]
    remote_signal = FeedBackend().normalize(payload, remote, 5)[0]

    assert local_signal.event_date == "2026-09-20"
    assert remote_signal.event_date is None


def test_normalize_snapshot_replays_bounded_page_enrichment():
    payload = b'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study</title><link>https://source.test/story</link>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Short summary.</description></item>
    </channel></rss>'''
    request = Request("rss", "Robotics", "https://source.test/feed", "biorobotics", "research news")
    enriched_text = "Soft robotics study describes a compliant actuator tested across repeated walking trials with measured force and motion results."

    signals = normalize_snapshot(_snapshot(request, payload, enriched_text))

    assert len(signals) == 1
    assert signals[0].text == enriched_text
    assert signals[0].enriched is True
    assert signals[0].title == "Soft robotics study"


def test_capture_records_normalized_feed_and_replays_cleanly(tmp_path, monkeypatch):
    feed_url = "https://source.test/feed"
    article_url = "https://source.test/story"
    payload = f'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study</title><link>{article_url}</link>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Short summary.</description></item>
    </channel></rss>'''.encode()
    request = Request("rss", "Robotics", feed_url, "biorobotics", "research news")
    budget = Budgets(queries=1, request_seconds=2, total_seconds=5, concurrency=1)
    plan = DiscoveryPlan(1, "2026-09-13T08:00:00+00:00", "2026-09-06T08:00:00+00:00",
                         {}, budget, (request,))
    calls = []

    async def fake_fetch(_client, _semaphore, url, _limit):
        calls.append(url)
        return payload, {"content-type": "application/rss+xml"}, 200

    monkeypatch.setattr("ereader_digest.discovery.fetch_bytes", fake_fetch)
    snapshot = asyncio.run(capture(plan, tmp_path / "snapshot.json"))

    assert calls == [feed_url]
    assert snapshot["observations"][0]["normalized_count"] == 1
    assert (tmp_path / "snapshot.json").exists()
    replayed = normalize_snapshot(snapshot)
    assert len(replayed) == 1 and replayed[0].title == "Soft robotics study"
