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
    PublisherResolverBudgets,
    Request,
    Signal,
    _decoded_google_news_urls,
    _enrichment_roster,
    _event_group_key,
    _event_group_keys,
    _google_news_parameters,
    _google_news_rpc_payload,
    _google_news_rpc_urls,
    _pre_enrichment_priority,
    _resolve_publisher_article,
    _source_directness,
    bounded_signals,
    capture,
    compile_plan,
    normalize_snapshot,
    parse_event_date,
    profile_topic_matches,
    round_robin_requests,
)
from ereader_digest.models import ReaderProfile
from ereader_digest.morning import _publisher, compose, story_topic_score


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


def test_capture_records_short_feed_page_enrichment_and_its_diagnostics(tmp_path, monkeypatch):
    feed_url = "https://source.test/feed"
    article_url = "https://source.test/story"
    payload = f'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study</title><link>{article_url}</link>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Short summary.</description></item>
    </channel></rss>'''.encode()
    page = ("<html><body><p>" + " ".join(f"detail-{i}" for i in range(30))
            + "</p></body></html>").encode()
    request = Request("rss", "Robotics", feed_url, "biorobotics", "research news")
    budget = Budgets(queries=1, request_seconds=2, total_seconds=5, concurrency=1)
    plan = DiscoveryPlan(1, "2026-09-13T08:00:00+00:00", "2026-09-06T08:00:00+00:00",
                         {}, budget, (request,))
    calls = []

    async def fake_fetch(_client, _semaphore, url, _limit):
        calls.append(url)
        if url == feed_url:
            return payload, {"content-type": "application/rss+xml"}, 200
        assert url == article_url
        return page, {"content-type": "text/html"}, 200

    monkeypatch.setattr("ereader_digest.discovery.fetch_bytes", fake_fetch)
    snapshot = asyncio.run(capture(plan, tmp_path / "snapshot.json"))

    observation = snapshot["observations"][0]
    assert calls == [feed_url, article_url]
    assert observation["enrichment_count"] == 1
    assert observation["enrichments"][0]["identity"] == article_url
    assert observation["enrichments"][0]["status"] == 200
    assert (tmp_path / "snapshot.json").exists()


def test_google_news_identifier_resolution_is_deterministic():
    publisher_url = "https://publisher.test/story?id=42"
    token = base64.urlsafe_b64encode(b"\x12" + publisher_url.encode() + b"\x12\x03").decode().rstrip("=")
    google_url = f"https://news.google.com/rss/articles/{token}"

    first = _decoded_google_news_urls(google_url)
    second = _decoded_google_news_urls(google_url)
    assert first == second == [publisher_url]



def test_google_news_rpc_payload_uses_live_article_parameters():
    page = (b'<c-wiz><div data-n-a-id="article-id" data-n-a-sg="signature" '
            b'data-n-a-ts="1726312345"></div></c-wiz>')

    assert _google_news_parameters(page) == ("article-id", "signature", 1726312345)
    envelope = json.loads(_google_news_rpc_payload(page))
    assert envelope[0][0][0] == "Fbv4je"
    request = json.loads(envelope[0][0][1])
    assert request[0] == "garturlreq"
    assert request[1][-3:] == ["article-id", 1726312345, "signature"]


def test_google_news_rpc_response_extracts_publisher_url():
    publisher_url = "https://publisher.test/story?id=42"
    response = json.dumps([["wrb.fr", "Fbv4je", json.dumps(["garturlres", publisher_url])]]).encode()

    assert _google_news_rpc_urls(response) == [publisher_url]



def test_capture_uses_bounded_publisher_resolver_for_google_news(tmp_path, monkeypatch):
    feed_url = "https://source.test/feed"
    google_url = "https://news.google.com/rss/articles/encoded-story"
    publisher_url = "https://publisher.test/"
    article_url = "https://publisher.test/story"
    payload = f'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study - Example Journal</title><link>{google_url}</link>
    <source url="{publisher_url}">Example Journal</source>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Short summary.</description></item></channel></rss>'''.encode()
    publisher_page = (f'<html><head><title>Soft robotics study</title>'
                      f'<link rel="canonical" href="{article_url}"></head><body><p>'
                      + " ".join(f"detail-{i}" for i in range(30))
                      + "</p></body></html>").encode()
    request = Request("rss", "Google News", feed_url, "biorobotics", "research news")
    budget = Budgets(queries=1, request_seconds=2, total_seconds=5, concurrency=1)
    plan = DiscoveryPlan(1, "2026-09-13T08:00:00+00:00", "2026-09-06T08:00:00+00:00",
                         {}, budget, (request,))
    calls = []

    async def fake_fetch(_client, _semaphore, url, _limit):
        calls.append(url)
        assert url == feed_url
        return payload, {"content-type": "application/rss+xml"}, 200

    async def fake_resolve(_client, _semaphore, signal, cache, budgets):
        assert signal.publisher_url == publisher_url
        assert cache == {}
        assert budgets.response_bytes == 750_000
        return {
            "url": article_url, "method": "rss", "page": publisher_page, "status": 200,
            "content_type": "text/html", "response_url": article_url,
            "canonical_url": article_url, "failure_category": None,
            "attempts": [{"role": "publisher-home", "url": publisher_url, "outcome": "success"}],
            "publisher_domain": "publisher.test", "cache_key": "publisher.test|soft robotics study",
        }

    async def unexpected_rpc(*_args, **_kwargs):
        raise AssertionError("Google News RPC must not be used by capture")

    monkeypatch.setattr("ereader_digest.discovery.fetch_bytes", fake_fetch)
    monkeypatch.setattr("ereader_digest.discovery._resolve_publisher_article", fake_resolve)
    monkeypatch.setattr("ereader_digest.discovery._google_news_rpc_targets", unexpected_rpc)
    snapshot = asyncio.run(capture(plan, tmp_path / "snapshot.json"))

    observation = snapshot["observations"][0]
    attempt = observation["enrichment_attempts"][0]
    assert calls == [feed_url]
    assert attempt["outcome"] == "success"
    assert attempt["canonical_url"] == article_url
    assert attempt["resolution"] == "rss"
    assert attempt["resolver_attempts"][0]["role"] == "publisher-home"
    assert [(step["step"], step["outcome"]) for step in attempt["steps"]] == [
        ("resolve", "success"), ("extract", "success"),
    ]
    assert observation["enrichment_count"] == 1


def test_publisher_resolver_matches_feed_and_validates_article(monkeypatch):
    publisher_url = "https://publisher.test/"
    article_url = "https://publisher.test/story"
    signal = Signal(
        "google-story", "Soft robotics study", "https://news.google.com/story", "Google News",
        "2026-09-12T07:00:00+00:00", "Short summary.", "research news", "biorobotics", "en",
        publisher_name="Example Journal", publisher_url=publisher_url,
    )
    home = b'''<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head></html>'''
    feed = f'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study</title><link>{article_url}</link></item>
    </channel></rss>'''.encode()
    article = (f'<html><head><title>Soft robotics study</title>'
               f'<link rel="canonical" href="{article_url}"></head><body>article</body></html>').encode()
    pages = {
        ("publisher-home", publisher_url): home,
        ("publisher-feed", "https://publisher.test/feed.xml"): feed,
        ("publisher-article", article_url): article,
    }
    calls = []

    async def fake_fetch(_client, _semaphore, _state, url, role):
        calls.append((role, url))
        return {"url": url, "status": 200, "content_type": "text/html", "headers": {},
                "body": pages[(role, url)]}

    monkeypatch.setattr("ereader_digest.discovery._publisher_fetch", fake_fetch)
    result = asyncio.run(_resolve_publisher_article(
        object(), asyncio.Semaphore(1), signal, {}, PublisherResolverBudgets()))

    assert calls == [
        ("publisher-home", publisher_url),
        ("publisher-feed", "https://publisher.test/feed.xml"),
        ("publisher-article", article_url),
    ]
    assert result["url"] == article_url
    assert result["method"] == "rss"
    assert result["canonical_url"] == article_url
    assert result["failure_category"] is None


def test_compose_reports_and_selects_enriched_story():
    payload = b'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study</title><link>https://source.test/story</link>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Short summary.</description></item>
    </channel></rss>'''
    request = Request("rss", "Robotics", "https://source.test/feed", "biorobotics", "research news")
    enriched_text = "Soft robotics study describes a compliant actuator tested across repeated walking trials with measured force and motion results."
    profile = ReaderProfile(target_reading_minutes=2, location="Prishtina", interests={},
                            languages=("en",), specific_interests={"biorobotics": 3})

    edition, report, _history = compose(profile, _snapshot(request, payload, enriched_text),
                                        {"schema": 1, "stories": {}}, "test")

    assert [item.title for item in edition.items] == ["Soft robotics study"]
    assert report["selected_titles"] == ["Soft robotics study"]
    assert report["enrichment"] == {"attempted": 1, "enriched_decisions": 1, "selected_enriched": 1}
    assert report["used_seconds"] < report["budget_seconds"]
    assert report["shortlist_cap"] is None
    assert report["composition"]["publisher_mix"] == {"Robotics": 1}



def test_compose_treats_long_selected_evidence():
    payload = b'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study</title><link>https://source.test/story</link>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Short summary.</description></item>
    </channel></rss>'''
    request = Request("rss", "Robotics", "https://source.test/feed", "biorobotics", "research news")
    enriched_text = ("Soft robotics study describes a compliant actuator tested across repeated walking trials. "
                     + " ".join(f"detail-{i}" for i in range(1401)))
    profile = ReaderProfile(target_reading_minutes=2, location="Prishtina", interests={},
                            languages=("en",), specific_interests={"biorobotics": 3})

    edition, report, _history = compose(profile, _snapshot(request, payload, enriched_text),
                                        {"schema": 1, "stories": {}}, "test")

    decision = report["decisions"][0]
    assert report["selected_titles"] == ["Soft robotics study"]
    assert report["published_titles"] == ["Soft robotics study"]
    assert report["treatment_summary"] == {"selected": 1, "required": 0, "treated": 1, "ready": 1, "published": 1}
    assert report["used_seconds"] == 60
    assert decision["editorially_admissible"] is True
    assert decision["selected"] is True
    assert decision["treatment_was_required"] is True
    assert decision["treatment_required"] is False
    assert decision["treatment_ready"] is True
    assert decision["treatment_status"] == "treated"
    assert decision["treatment_type"] == "extractive-research"
    assert decision["publication_status"] == "published"
    assert edition.items[0].estimated_reading_minutes == 1



def test_compose_withholds_headline_only_source():
    payload = b'''<?xml version="1.0"?><rss version="2.0"><channel>
    <item><title>Soft robotics study</title><link>https://source.test/story</link>
    <pubDate>Sat, 12 Sep 2026 07:00:00 GMT</pubDate>
    <description>Short summary.</description></item>
    </channel></rss>'''
    request = Request("rss", "Robotics", "https://source.test/feed", "biorobotics", "research news")
    profile = ReaderProfile(target_reading_minutes=2, location="Prishtina", interests={},
                            languages=("en",), specific_interests={"biorobotics": 3})

    edition, report, _history = compose(profile, _snapshot(request, payload, "Soft robotics study"),
                                        {"schema": 1, "stories": {}}, "test")

    decision = report["decisions"][0]
    assert edition.items == ()
    assert report["selected_titles"] == ["Soft robotics study"]
    assert report["published_titles"] == []
    assert decision["publication_status"] == "withheld"
    assert decision["treatment_ready"] is False
    assert "source text contains no substantive article content" in decision["publication_reasons"]


def _ranking_signal(title: str, text: str) -> Signal:
    return Signal("ranking-id", title, "https://example.test/ranking", "source",
                  "2026-09-12T00:00:00+00:00", text, "analysis", "topic", "en")


def test_story_topic_score_prefers_explicit_concepts_over_generic_psychology_news():
    explicit = _ranking_signal("Psychological perception and identity", "A psychology study examines perception and identity.")
    generic = _ranking_signal("Mental health therapy clinic opens", "A hospital offers therapy for patients.")

    assert story_topic_score(explicit, "psychology", 3)[0] > story_topic_score(generic, "psychology", 3)[0]


def test_story_topic_score_downranks_superficial_hardware_business_angle():
    technical = _ranking_signal("Arm Neoverse CPU architecture", "The Neoverse CPU architecture adds new instruction set features.")
    business = _ranking_signal("Rising CPU Demand Positions Arm Holdings for Gains", "Arm shares may benefit from processor demand.")

    assert story_topic_score(technical, "arm", 3)[0] > story_topic_score(business, "arm", 3)[0]



def test_google_news_backend_is_not_reported_as_the_publisher():
    signal = Signal("id", "A study - Actual Publisher", "https://news.google.com/rss/articles/id",
                    "Google News · philosophy", "2026-09-12T00:00:00+00:00", "philosophy text",
                    "web search", "philosophy", "en")

    assert _publisher(signal) == "Actual Publisher"



def _roster_plan(signals: list[Signal]) -> tuple[DiscoveryPlan, list[tuple[dict, list[Signal]]]]:
    requests = tuple(Request("rss", f"source-{index}", signal.url, signal.topic, "analysis")
                     for index, signal in enumerate(signals))
    plan = DiscoveryPlan(1, "2026-09-13T08:00:00+00:00", "2026-09-06T08:00:00+00:00",
                         {}, Budgets(queries=len(requests)), requests)
    fetched = [({"request": asdict(request)}, [signal])
               for request, signal in zip(requests, signals)]
    return plan, fetched


def test_enrichment_attempt_cap_counts_distinct_event_attempts_not_successes():
    signals = [
        Signal("arm-a", "Arm announces Neoverse N4", "https://example.test/arm/a", "source-a",
               "2026-09-12T00:00:00+00:00", "Arm Neoverse N4 architecture details", "analysis", "arm", "en"),
        Signal("arm-b", "Neoverse N4 platform details", "https://example.test/arm/b", "source-b",
               "2026-09-12T00:00:00+00:00", "Arm Neoverse N4 architecture details", "analysis", "arm", "en"),
    ] + [Signal(f"event-{index}", f"Distinct event {index}", f"https://example.test/{index}", "source",
                "2026-09-12T00:00:00+00:00", f"Technical event {index} architecture details", "analysis", "computer_architecture", "en")
         for index in range(23)]
    plan, fetched = _roster_plan(signals)
    roster = _enrichment_roster(plan, fetched, signals)
    all_groups = _event_group_keys(signals)
    groups = _event_group_keys([signal for _, signal in roster])
    assert len(roster) == 24
    assert len(set(all_groups.values())) == 24
    assert len(groups) == len(set(groups.values()))
    assert any(signal.title == "Distinct event 22" for _, signal in roster)


def test_substantive_architect_labs_evidence_gets_no_enrichment_slot():
    substantive = "Architect Labs " + "substantive recovered evidence " * 30
    signals = [Signal("architect", "Architect Labs prototype", "https://example.test/architect", "source",
                       "2026-09-12T00:00:00+00:00", substantive, "analysis", "computer_architecture", "en")]
    plan, fetched = _roster_plan(signals)
    assert _enrichment_roster(plan, fetched, signals) == []


def test_failed_enrichment_preserves_thin_evidence():
    request = Request("rss", "test", "https://example.test/feed", "science", "analysis")
    payload = b'''<?xml version="1.0"?><rss version="2.0"><channel><item><title>Thin study</title><link>https://example.test/story</link><description>Thin evidence.</description></item></channel></rss>'''
    snapshot = _snapshot(request, payload)
    row = FeedBackend().normalize(payload, request, 20)[0]
    snapshot["observations"][0]["enrichment_attempts"] = [{"candidate_id": row.identity, "outcome": "failure"}]
    replayed = normalize_snapshot(snapshot)
    assert replayed[0].text == row.text


def test_source_directness_uses_underlying_publisher_semantics():
    ee_times = Signal("ee", "N4 architecture", "https://www.eetimes.com/n4", "EE Times",
                      "2026-09-12T00:00:00+00:00", "Neoverse N4 processor architecture", "journalism", "computer_architecture", "en")
    intel_primary = Signal("intel", "Intel Foundry and ASML Collaborate on High-NA EUV - Intel",
                           "https://news.google.com/rss/articles/intel", "Google News · intel",
                           "2026-09-12T00:00:00+00:00", "Intel Foundry and ASML collaborate on High-NA EUV", "web search", "intel", "en")
    specialist = Signal("specialist", "Arm Neoverse N4 - Tom's Hardware",
                        "https://news.google.com/rss/articles/specialist", "Google News · arm",
                        "2026-09-12T00:00:00+00:00", "Arm Neoverse N4", "web search", "arm", "en")
    generic = Signal("generic", "Intel overview - Britannica",
                     "https://news.google.com/rss/articles/generic", "Google News · intel",
                     "2026-09-12T00:00:00+00:00", "Intel overview", "web search", "intel", "en")
    unresolved = Signal("unresolved", "A study", "https://news.google.com/rss/articles/unresolved",
                        "Google News · science", "2026-09-12T00:00:00+00:00", "Study", "web search", "science", "en")
    assert _source_directness(ee_times) == 2
    assert _source_directness(intel_primary) == 3
    assert _source_directness(specialist) == 2
    assert _source_directness(generic) == 1
    assert _source_directness(unresolved) == 0


def test_event_grouping_generalizes_to_unseen_hardware_event_wording():
    first = Signal("future-a", "Acme unveils X900 accelerator - Acme Labs", "https://example.test/a", "source",
                   "2026-09-12T00:00:00+00:00", "X900 accelerator", "analysis", "computer_architecture", "en")
    second = Signal("future-b", "X900 enters production for Acme systems - Hardware Journal", "https://example.test/b", "source",
                    "2026-09-12T00:00:00+00:00", "X900 accelerator", "analysis", "computer_architecture", "en")
    unrelated = Signal("future-c", "Acme unveils X901 accelerator - Acme Labs", "https://example.test/c", "source",
                       "2026-09-12T00:00:00+00:00", "X901 accelerator", "analysis", "computer_architecture", "en")
    groups = _event_group_keys([first, second, unrelated])
    assert groups[first.identity] == groups[second.identity]
    assert groups[first.identity] != groups[unrelated.identity]
