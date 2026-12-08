"""Tests for the unified multilingual agu pipeline, SQLite state, SSRF guards, and CLI."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import httpx
import pytest

from ereader_digest.agu_cli import main as agu_main
from ereader_digest.continuity import title_tokens, token_jaccard
from ereader_digest.discovery import compile_plan
from ereader_digest.epub import build_epub
from ereader_digest.http_client import fetch_bytes, validate_public_url
from ereader_digest.kobo_sync import KoboSyncStore
from ereader_digest.models import (
    Edition,
    Item,
    LocalInformationPreferences,
    PublicationConfig,
)
from ereader_digest.profile import compile_reader_profile
from ereader_digest.reading_time import (
    detect_script_language,
    effective_word_count,
    estimate_reading_minutes,
    estimate_reading_seconds,
    normalize_language_tag,
)
from ereader_digest.state import AguState
from ereader_digest.unified import build_edition, load_agu_config, replay_edition


def test_multilingual_reading_time_and_script_detection() -> None:
    en_text = " ".join(["robotics"] * 200)
    assert estimate_reading_seconds(en_text) == 60
    assert estimate_reading_minutes(f"<p>{en_text}</p>") == 1

    # 450 Chinese characters ≈ 60 seconds (~1 minute), NOT 1 word!
    zh_text = ("北京发布新一代康复机器人临床测试标准并推动开源辅具研发" * 20)[:450]
    assert len(zh_text) == 450
    assert estimate_reading_seconds(zh_text) == 60
    assert estimate_reading_minutes(f"<p>{zh_text}</p>") == 1
    assert effective_word_count(zh_text) == 200
    assert detect_script_language(zh_text) == "zh"

    sq_text = "Universiteti i Prishtinës ka hapur një laborator të ri për robotikë dhe inxhinieri biomjekësore në Kosovë."
    assert detect_script_language(sq_text) == "sq"
    assert effective_word_count(sq_text) >= 15

    assert normalize_language_tag("zh_hans") == "zh-Hans"
    assert normalize_language_tag("SQ") == "sq"
    assert normalize_language_tag("bad tag!") is None


def test_multilingual_continuity_tokens_handle_albanian_and_chinese() -> None:
    sq_a = title_tokens("Prishtinë: Universiteti hap laborator të ri për robotikë")
    sq_b = title_tokens("Universiteti në Prishtinë hap laborator të ri për robotikë")
    assert len(sq_a & sq_b) >= 4
    assert token_jaccard(sq_a, sq_b) >= 0.7

    zh_a = title_tokens("上海发布开源康复机器人与假肢控制新框架")
    zh_b = title_tokens("开源康复机器人与假肢控制框架在上海发布")
    assert len(zh_a & zh_b) >= 5
    assert token_jaccard(zh_a, zh_b) >= 0.65


def test_epub_emits_per_article_xml_lang_and_multiple_dc_languages(tmp_path: Path) -> None:
    now = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)
    items = (
        Item(
            key="en-1", source_id="en", source_name="English Wire", source_priority=1,
            source_item_id="en-1", canonical_url="https://example.test/en",
            title="Robotics benchmark published", author=None, published_at=now, first_seen_at=now,
            body_xhtml="<p>A new open-source robotics benchmark was released today.</p>",
            section="World", language="en",
        ),
        Item(
            key="sq-1", source_id="sq", source_name="Gazeta Prishtina", source_priority=2,
            source_item_id="sq-1", canonical_url="https://example.test/sq",
            title="Laborator i ri për robotikë në Prishtinë", author=None, published_at=now, first_seen_at=now,
            body_xhtml="<p>Universiteti i Prishtinës ka hapur një laborator të ri kërkimor.</p>",
            section="Local", language="sq",
        ),
        Item(
            key="zh-1", source_id="zh", source_name="机器人前沿", source_priority=2,
            source_item_id="zh-1", canonical_url="https://example.test/zh",
            title="开源外骨骼控制系统发布新版本", author=None, published_at=now, first_seen_at=now,
            body_xhtml="<p>研究团队发布了支持肌电信号反馈的开源假肢控制框架。</p>",
            section="Tech", language="zh",
        ),
    )
    pub = PublicationConfig(
        title="agu", language="en", timezone="Europe/Belgrade", hours=24, max_items=10,
        output_dir=tmp_path, database=tmp_path / "unused.sqlite3",
        concurrency=1, connect_timeout_seconds=5, read_timeout_seconds=10, max_response_bytes=1_000_000,
    )
    edition = Edition("urn:test:multilang", "test", now, now.date(), 10, items)
    out = build_epub(edition, pub, tmp_path / "multilang.epub")

    ns = {
        "opf": "http://www.idpf.org/2007/opf",
        "dc": "http://purl.org/dc/elements/1.1/",
        "x": "http://www.w3.org/1999/xhtml",
    }
    with ZipFile(out) as zf:
        opf = ET.fromstring(zf.read("EPUB/package.opf"))
        langs = [el.text for el in opf.findall("opf:metadata/dc:language", ns)]
        assert langs == ["en", "sq", "zh"]

        sq_page = ET.fromstring(zf.read("EPUB/section-002-local.xhtml"))
        sq_article = sq_page.find(".//x:article", ns)
        assert sq_article is not None
        assert sq_article.get("lang") == "sq"
        assert sq_article.get("{http://www.w3.org/XML/1998/namespace}lang") == "sq"

        zh_page = ET.fromstring(zf.read("EPUB/section-003-tech.xhtml"))
        zh_article = zh_page.find(".//x:article", ns)
        assert zh_article is not None
        assert zh_article.get("lang") == "zh"


def test_ssrf_url_and_redirect_guard() -> None:
    for bad in (
        "file:///etc/passwd",
        "http://127.0.0.1:8080/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/router",
        "http://[::1]/secret",
        "http://localhost/local",
        "https://printer.local/status",
        "https://user:pass@example.test/feed",
    ):
        with pytest.raises(ValueError):
            validate_public_url(bad)

    assert validate_public_url("https://example.test/rss.xml") == "https://example.test/rss.xml"

    # Public URL redirecting to cloud metadata IP must be blocked before fetching the target!
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, content=b"SECRET")

    async def run_redirect() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
            await fetch_bytes(client, asyncio.Semaphore(1), "https://public.example/feed", 10_000)

    with pytest.raises(ValueError, match="non-public"):
        asyncio.run(run_redirect())
    assert seen == ["https://public.example/feed"]


def test_discovery_compile_plan_generates_generic_local_queries_for_any_city() -> None:
    profile = compile_reader_profile(
        city="Berlin",
        country_region="Germany",
        languages=("de", "en"),
        minimum_reading_minutes=8,
        target_reading_minutes=10,
        maximum_reading_minutes=12,
        broad_interests={"science": 2},
        specific_interests={"robotics": 3},
        exclusions=(),
        world_news_appetite=1,
        local_information=LocalInformationPreferences(
            appetite=2,
            policy="ordinary",
            useful_categories=("science_research", "public_events", "civic_infrastructure"),
        ),
    )
    plan = compile_plan(profile, datetime(2026, 12, 2, 7, 0, tzinfo=UTC))
    local_reqs = [req for req in plan.requests if req.local]
    assert len(local_reqs) >= 2
    assert any("Berlin" in req.source for req in local_reqs)


def _rss_payload(title: str, items: list[tuple[str, str, str, str]]) -> bytes:
    entries = "".join(
        f"<item><title>{t}</title><guid>{g}</guid><link>{u}</link>"
        f"<pubDate>{d}</pubDate><description><![CDATA[{b}]]></description></item>"
        for g, t, u, d, b in [(f"id-{i}", *item) for i, item in enumerate(items, 1)]
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{title}</title>{entries}</channel></rss>'.encode("utf-8")


def test_unified_multilingual_build_kagi_gap_dedupe_replay_and_kobo_publish(
    tmp_path: Path, monkeypatch
) -> None:
    # Scenario:
    # - Build runs at 2026-12-02 06:00 UTC (07:00 CET).
    # - Kagi batch was built 18 hours earlier (2026-12-01 12:00 UTC).
    # - Direct feeds provide:
    #   1) Albanian breaking story published at 2026-12-02 04:00 UTC (fresh since Kagi batch!)
    #   2) Chinese robotics story published at 2026-12-02 03:00 UTC (fresh + overlaps Kagi URL -> keeps zh direct!)
    #   3) Excluded crime/gossip story -> filtered out!
    # - Day 2 (2026-12-03): Kagi catches up with yesterday's Albanian breaking story URL -> suppressed by SQLite continuity!
    day1_now = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
    kagi_day1_ts = "2026-12-01T12:00:00Z"

    sq_feed_bytes = _rss_payload(
        "Gazeta Prishtina",
        [
            (
                "Universiteti i Prishtinës hap qendrën e re për robotikë",
                "https://gazeta.example/prishtina-robotike",
                "Wed, 02 Dec 2026 04:00:00 GMT",
                "<p>Universiteti i Prishtinës ka përuruar sot qendrën e re kërkimore për robotikë dhe proteza "
                "biomjekësore me pjesëmarrjen e studentëve dhe profesorëve nga rajoni i Ballkanit. Projekti "
                "përfshin laboratorë të hapur për prototipim dhe testime praktike me sensorë EMG.</p>",
            ),
            (
                "Celebrity influencer gossip drama",
                "https://gazeta.example/gossip",
                "Wed, 02 Dec 2026 04:30:00 GMT",
                "<p>Influencers argued online about a brand sponsorship deal for ten minutes today.</p>",
            ),
        ],
    )
    zh_feed_bytes = _rss_payload(
        "机器人前沿",
        [
            (
                "开源肌电假肢手控制框架完成真实临床测试",
                "https://robotics-cn.example/emg-hand-2026",
                "Wed, 02 Dec 2026 03:00:00 GMT",
                "<p>上海研究团队正式发布了新一代开源肌电信号假肢手控制算法框架，在二十四名受试者的日常抓取任务中"
                "将响应延迟降低至三十毫秒以下，并公开了全部硬件电路图、腱绳驱动机械结构文件与固件源代码，方便高校与开源社区复现。</p>",
            ),
        ],
    )

    kagi_day1_categories = {
        "batchId": "batch-day1",
        "createdAt": kagi_day1_ts,
        "categories": [{"id": "uuid-tech", "categoryId": "tech", "categoryName": "Technology"}],
    }
    kagi_day1_stories = {
        "batchId": "batch-day1",
        "createdAt": kagi_day1_ts,
        "categoryId": "tech",
        "categoryName": "Technology",
        "stories": [
            {
                "cluster_number": 1,
                "title": "Open-source EMG prosthetic hand tested in clinical trials",
                "short_summary": "Researchers released an open-source myoelectric prosthetic hand controller evaluated in 24 participants with latency under 30 milliseconds.",
                "technical_details": ["Tendon-driven actuator mechanism with closed-loop EMG feedback and open firmware."],
                "articles": [
                    {
                        "title": "开源肌电假肢手控制框架完成真实临床测试",
                        "link": "https://robotics-cn.example/emg-hand-2026?utm_source=kagi",
                        "domain": "robotics-cn.example",
                        "date": "2026-12-01T11:00:00Z",
                    }
                ],
            },
            {
                "cluster_number": 2,
                "title": "RISC-V open silicon verification toolchain reaches 2.0 release",
                "short_summary": "The open-source RISC-V hardware verification suite announced version 2.0 with formal RTL checks, reducing FPGA synthesis errors by 40 percent across benchmark cores.",
                "technical_details": ["Formal verification pipeline integrated with Verilator and Yosys synthesis tools."],
                "articles": [
                    {
                        "title": "RISC-V verification 2.0",
                        "link": "https://silicon.example/riscv-2-0",
                        "domain": "silicon.example",
                        "date": "2026-12-01T10:00:00Z",
                    }
                ],
            },
        ],
    }

    kagi_day2_categories = {
        "batchId": "batch-day2",
        "createdAt": "2026-12-02T14:00:00Z",
        "categories": [{"id": "uuid-tech", "categoryId": "tech", "categoryName": "Technology"}],
    }
    kagi_day2_stories = {
        "batchId": "batch-day2",
        "createdAt": "2026-12-02T14:00:00Z",
        "categoryId": "tech",
        "categoryName": "Technology",
        "stories": [
            {
                "cluster_number": 1,
                "title": "Prishtina University opens new robotics center",
                "short_summary": "Prishtina University inaugurated a new robotics and biomedical prosthetics laboratory with EMG sensor prototyping.",
                "articles": [
                    {
                        "title": "Universiteti i Prishtinës hap qendrën e re për robotikë",
                        "link": "https://gazeta.example/prishtina-robotike",
                        "domain": "gazeta.example",
                        "date": "2026-12-02T04:00:00Z",
                    }
                ],
            },
        ],
    }

    current_kagi = {"categories": kagi_day1_categories, "stories": kagi_day1_stories}

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://gazeta.example/rss":
            return httpx.Response(200, content=sq_feed_bytes, headers={"Content-Type": "application/rss+xml"})
        if url == "https://robotics-cn.example/rss":
            return httpx.Response(200, content=zh_feed_bytes, headers={"Content-Type": "application/rss+xml"})
        if "/api/batches/latest/categories" in url or "/categories" in url and "/stories" not in url:
            return httpx.Response(200, json=current_kagi["categories"])
        if "/stories" in url:
            return httpx.Response(200, json=current_kagi["stories"])
        return httpx.Response(404)

    transport = httpx.MockTransport(mock_handler)
    real_async = httpx.AsyncClient
    real_sync = httpx.Client
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_async(transport=transport, **kw))
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_sync(transport=transport, **kw))

    cfg_path = tmp_path / "agu.toml"
    kobo_dir = tmp_path / "kobo-state"
    cfg_path.write_text(
        f"""
[edition]
title = "agu"
timezone = "Europe/Belgrade"
language = "en"
languages = ["en", "sq", "zh"]
minimum_minutes = 5
target_minutes = 10
maximum_minutes = 12
lookback_hours = 36
output_dir = "output"
state_db = "var/agu.sqlite3"
fetch_images = false

[profile]
city = "Prishtina"
country_region = "Kosovo"
exclusions = ["influencers", "crime"]
world_news_appetite = 1

[profile.specific_interests]
robotics = 3
prosthetics = 3
risc_v = 2
open_source = 2

[profile.local_information]
appetite = 3
policy = "ordinary"
useful_categories = ["education", "science_research", "technology_engineering"]

[providers.kagi]
enabled = true
categories = ["tech"]
language = "en"

[kobo]
state_dir = "{kobo_dir.as_posix()}"

[[feeds]]
id = "gazeta-sq"
name = "Gazeta Prishtina"
url = "https://gazeta.example/rss"
language = "sq"
section = "Local"
priority = 2

[[feeds]]
id = "robotics-zh"
name = "机器人前沿"
url = "https://robotics-cn.example/rss"
language = "zh"
section = "Robotics"
topics = ["robotics", "prosthetics"]
priority = 2
""".strip(),
        encoding="utf-8",
    )

    config = load_agu_config(cfg_path)
    report1 = build_edition(config, as_of=day1_now)

    # All 3 languages present: Albanian direct feed, Chinese direct feed (deduped with Kagi!), English Kagi RISC-V!
    assert report1["story_count"] == 3
    assert set(report1["languages"]) == {"sq", "zh", "en"}
    assert report1["fresh_since_kagi_count"] == 2
    assert len(report1["merged_duplicates"]) == 1
    assert report1["merged_duplicates"][0]["kept_language"] == "zh"
    assert report1["state_written"] is True
    assert report1["kobo"] is not None

    # Verify excluded story did not enter edition
    excluded = [d for d in report1["decisions"] if d["status"] == "excluded"]
    assert len(excluded) == 1 and "influencers" in excluded[0]["reason"]

    # Verify EPUB has per-article xml:lang for all three languages
    with ZipFile(report1["epub_path"]) as zf:
        opf_text = zf.read("EPUB/package.opf").decode("utf-8")
        assert "<dc:language>en</dc:language>" in opf_text
        assert "<dc:language>sq</dc:language>" in opf_text
        assert "<dc:language>zh</dc:language>" in opf_text

    # Verify KoboSyncStore immediately received the edition!
    store = KoboSyncStore(kobo_dir)
    books = store.list_editions()
    assert len(books) == 1
    assert books[0].book_id == report1["kobo"]["book_id"]

    # Verify offline deterministic replay matches Day 1 with zero network and zero DB writes!
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: (_ for _ in ()).throw(AssertionError("network forbidden")))
    monkeypatch.setattr(httpx, "Client", lambda **kw: (_ for _ in ()).throw(AssertionError("network forbidden")))
    replay_report = replay_edition(config, Path(report1["snapshot_path"]))
    assert replay_report["replay"] is True
    assert replay_report["state_written"] is False
    assert replay_report["story_count"] == report1["story_count"]
    assert replay_report["epub_sha256"] == report1["epub_sha256"]

    # Day 2: Kagi finally catches up with yesterday's Albanian breaking story -> SQLite continuity suppresses it!
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_async(transport=transport, **kw))
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_sync(transport=transport, **kw))
    current_kagi["categories"] = kagi_day2_categories
    current_kagi["stories"] = kagi_day2_stories

    report2 = build_edition(config, as_of=day1_now + timedelta(days=1))
    assert report2["story_count"] == 0
    suppressed = [d for d in report2["decisions"] if d["status"] == "suppressed_repeat"]
    assert any("gazeta" in d["provider"] or d["provider"] == "kagi" for d in suppressed)


def test_agu_cli_init_status_import_history_and_compat(tmp_path: Path, capsys) -> None:
    cfg_path = tmp_path / "agu.toml"
    assert agu_main(["init", "--output", str(cfg_path)]) == 0
    assert cfg_path.is_file()
    loaded = load_agu_config(cfg_path)
    assert loaded.edition.title == "agu"
    assert len(loaded.feeds) >= 2

    # Import legacy schema-1 history.json into SQLite state cleanly
    legacy = tmp_path / "history.json"
    legacy.write_text(
        json.dumps({
            "schema": 1,
            "stories": {
                "kaagu:abc": {
                    "title": "Previous Robotics Paper",
                    "source_urls": ["https://arxiv.org/abs/2601.00001"],
                    "block_signatures": ["sig1"],
                    "update_claims": [],
                    "update_fingerprint": "fp1",
                    "published_in": "2026-12-01T07:00:00+00:00",
                }
            },
        }),
        encoding="utf-8",
    )
    capsys.readouterr()
    assert agu_main(["import-history", str(legacy), "--config", str(cfg_path)]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["imported"] == 1
    # Re-run import-history to confirm idempotency (imported == 0 second time)
    assert agu_main(["import-history", str(legacy), "--config", str(cfg_path)]) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["imported"] == 0

    assert agu_main(["status", "--config", str(cfg_path)]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["published_story_count"] == 1
    assert status["edition_count"] == 0

    # `agu kobo --help` routes directly to native Kobo Sync server CLI
    with pytest.raises(SystemExit) as exc:
        agu_main(["kobo", "--help"])
    assert exc.value.code == 0
    assert "Self-hosted native Kobo Sync server" in capsys.readouterr().out


def test_multilingual_material_update_triggers_for_albanian_and_chinese(
    tmp_path: Path, monkeypatch
) -> None:
    day1 = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)
    day2 = day1 + timedelta(days=1)
    day3 = day1 + timedelta(days=2)

    state_payload = {
        "sq": _rss_payload(
            "Gazeta Prishtina",
            [(
                "Kuvendi shqyrton projektbuxhetin e ri për arsim dhe shkencë",
                "https://gazeta.example/buxheti-arsim",
                "Wed, 02 Dec 2026 04:00:00 GMT",
                "<p>Kuvendi i Kosovës ka nisur shqyrtimin e projektbuxhetit vjetor prej 30 milionë eurosh "
                "për laboratorët universitarë dhe kërkimin shkencor në Prishtinë.</p>",
            )],
        ),
        "zh": _rss_payload(
            "机器人前沿",
            [(
                "开源肌电假肢手控制框架完成首期测试",
                "https://robotics-cn.example/emg-hand",
                "Wed, 02 Dec 2026 03:00:00 GMT",
                "<p>上海研究团队发布了开源肌电假肢手控制框架，在24名受试者测试中响应延迟为30毫秒。</p>",
            )],
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://gazeta.example/rss":
            return httpx.Response(200, content=state_payload["sq"], headers={"Content-Type": "application/rss+xml"})
        if str(request.url) == "https://robotics-cn.example/rss":
            return httpx.Response(200, content=state_payload["zh"], headers={"Content-Type": "application/rss+xml"})
        return httpx.Response(404)

    real_async = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_async(transport=httpx.MockTransport(handler), **kw))

    cfg_path = tmp_path / "agu.toml"
    cfg_path.write_text(
        """
[edition]
title = "agu"
timezone = "Europe/Belgrade"
language = "en"
languages = ["en", "sq", "zh"]
target_minutes = 10
maximum_minutes = 12
lookback_hours = 72
output_dir = "output"
state_db = "var/agu.sqlite3"
fetch_images = false

[[feeds]]
id = "gazeta-sq"
name = "Gazeta Prishtina"
url = "https://gazeta.example/rss"
language = "sq"
section = "Local"
priority = 2

[[feeds]]
id = "robotics-zh"
name = "机器人前沿"
url = "https://robotics-cn.example/rss"
language = "zh"
section = "Robotics"
priority = 2
""".strip(),
        encoding="utf-8",
    )
    config = load_agu_config(cfg_path)

    # Day 1: both Albanian & Chinese stories published
    r1 = build_edition(config, as_of=day1)
    assert r1["story_count"] == 2
    assert set(r1["languages"]) == {"sq", "zh"}

    # Day 2: unchanged stories are suppressed by SQLite continuity
    r2 = build_edition(config, as_of=day2)
    assert r2["story_count"] == 0

    # Day 3: genuine new numbers & facts arrive in both Albanian and Chinese -> material_update!
    state_payload["sq"] = _rss_payload(
        "Gazeta Prishtina",
        [(
            "Kuvendi miratoi buxhetin prej 45 milionë eurosh për arsim dhe shkencë",
            "https://gazeta.example/buxheti-arsim",
            "Fri, 04 Dec 2026 04:00:00 GMT",
            "<p>Kuvendi i Kosovës ka miratuar sot buxhetin përfundimtar prej 45 milionë eurosh për laboratorët "
            "universitarë. Përveç Prishtinës, 12 milionë euro shtesë ndahen për bursa doktorature në inxhinieri.</p>",
        )],
    )
    state_payload["zh"] = _rss_payload(
        "机器人前沿",
        [(
            "开源肌电假肢手控制框架完成二期临床试验",
            "https://robotics-cn.example/emg-hand",
            "Fri, 04 Dec 2026 03:00:00 GMT",
            "<p>上海研究团队发布了开源肌电假肢手控制框架，在24名受试者测试中响应延迟为30毫秒。"
            "最新二期48名患者临床试验将控制延迟进一步降至18毫秒，并新增触觉压力反馈模块。</p>",
        )],
    )

    r3 = build_edition(config, as_of=day3)
    assert r3["story_count"] == 2
    assert all(s["continuity"] == "material_update" for s in r3["selected_stories"])
    with ZipFile(r3["epub_path"]) as zf:
        local_name = next(n for n in zf.namelist() if n.endswith("-local.xhtml"))
        local_xhtml = zf.read(local_name).decode("utf-8")
        assert '<p class="editorial-label">Update</p>' in local_xhtml
        assert "break-after: avoid" in zf.read("EPUB/style.css").decode("utf-8")


def test_opml_import_feed_add_doctor_and_setup_pi_offline(tmp_path: Path, capsys) -> None:
    cfg_path = tmp_path / "agu.toml"
    assert agu_main(["init", "--output", str(cfg_path)]) == 0
    capsys.readouterr()

    opml_path = tmp_path / "feeds.opml"
    opml_path.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>Reader Feeds</title></head>
  <body>
    <outline text="Local">
      <outline type="rss" text="KOHA" xmlUrl="https://www.koha.net/rss" />
      <outline type="rss" text="Duplicate BBC" xmlUrl="https://feeds.bbci.co.uk/news/world/rss.xml?utm_source=opml" />
      <outline type="rss" text="Unsafe Local" xmlUrl="http://127.0.0.1/secret.xml" />
      <outline type="rss" text="Unsafe File" xmlUrl="file:///etc/passwd" />
    </outline>
    <outline text="Chinese Tech">
      <outline type="rss" title="机器之心" xmlUrl="https://www.jiqizhixin.com/rss" />
    </outline>
  </body>
</opml>
""",
        encoding="utf-8",
    )

    assert agu_main(["feeds", "import", str(opml_path), "--config", str(cfg_path), "--dry-run"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["added_count"] == 2
    assert dry["skipped_count"] == 1
    assert dry["dry_run"] is True

    assert agu_main(["feeds", "import", str(opml_path), "--config", str(cfg_path)]) == 0
    imported = json.loads(capsys.readouterr().out)
    assert imported["added_count"] == 2
    assert {f["section"] for f in imported["added"]} == {"Local", "Chinese Tech"}

    assert agu_main([
        "feeds", "add", "https://example.org/robotics.xml",
        "--name", "Open Robotics Blog",
        "--language", "en",
        "--section", "Robotics",
        "--extract",
        "--config", str(cfg_path),
    ]) == 0
    added = json.loads(capsys.readouterr().out)
    assert added["added_count"] == 1

    assert agu_main(["feeds", "list", "--config", str(cfg_path)]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 5
    assert any(f["url"] == "https://www.koha.net/rss" and f["section"] == "Local" for f in listed)
    assert any(f["url"] == "https://example.org/robotics.xml" and f["extract_linked_pages"] is True for f in listed)

    # `agu doctor` works completely offline
    assert agu_main(["doctor", "--config", str(cfg_path)]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True
    assert any(c["name"] == "config" and c["status"] == "ok" for c in doc["checks"])

    # `agu setup-pi` generates LF-only systemd + Caddy + INSTALL files
    deploy_dir = tmp_path / "deploy"
    assert agu_main([
        "setup-pi",
        "--out", str(deploy_dir),
        "--config", "/home/pi/agu/agu.toml",
        "--kobo-store", "/home/pi/.local/share/agu/kobo",
        "--public-url", "https://pi-personal-site.tailnet.ts.net",
        "--morning-time", "06:30",
        "--port", "8787",
    ]) == 0
    deployed = json.loads(capsys.readouterr().out)
    assert len(deployed["files"]) == 5
    for name in ("agu-kobo.service", "agu-morning.service", "agu-morning.timer", "Caddyfile.snippet", "INSTALL.md"):
        raw = (deploy_dir / name).read_bytes()
        assert b"\r\n" not in raw
    assert "OnCalendar=*-*-* 06:30:00" in (deploy_dir / "agu-morning.timer").read_text(encoding="utf-8")
    assert "reverse_proxy 127.0.0.1:8787" in (deploy_dir / "Caddyfile.snippet").read_text(encoding="utf-8")

    # Reject insecure non-HTTPS public URL in setup-pi
    assert agu_main([
        "setup-pi",
        "--out", str(tmp_path / "bad-deploy"),
        "--config", "/home/pi/agu/agu.toml",
        "--kobo-store", "/home/pi/.local/share/agu/kobo",
        "--public-url", "http://192.168.1.50:8787",
    ]) == 1
    capsys.readouterr()


def test_section_balance_and_single_article_cap_prevent_essay_starvation(
    tmp_path: Path, monkeypatch
) -> None:
    now = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)
    marathon_words = " ".join(["history"] * 1200)
    crisp_words = " ".join(["engineering"] * 180)
    local_words = " ".join(["Prishtina", "universiteti", "energji", "projekti", "qytetarët"] * 30)

    mag_feed = _rss_payload(
        "Tech Magazine",
        [
            ("Long historical toy essay", "https://mag.example/long", "Wed, 02 Dec 2026 06:00:00 GMT", f"<p>{marathon_words}</p>"),
            ("Crisp robotics controller design", "https://mag.example/crisp", "Wed, 02 Dec 2026 05:00:00 GMT", f"<p>{crisp_words}</p>"),
        ],
    )
    local_feed = _rss_payload(
        "KALLXO",
        [
            ("KEDS: Rritet konsumi i energjisë në Prishtinë", "https://kallxo.example/keds", "Wed, 02 Dec 2026 06:15:00 GMT", f"<p>{local_words}</p>"),
        ],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://mag.example/rss":
            return httpx.Response(200, content=mag_feed, headers={"Content-Type": "application/rss+xml"})
        if str(request.url) == "https://kallxo.example/rss":
            return httpx.Response(200, content=local_feed, headers={"Content-Type": "application/rss+xml"})
        return httpx.Response(404)

    real_async = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_async(transport=httpx.MockTransport(handler), **kw))

    cfg_path = tmp_path / "agu.toml"
    cfg_path.write_text(
        """
[edition]
title = "agu"
timezone = "Europe/Belgrade"
language = "en"
languages = ["en", "sq"]
minimum_minutes = 6
target_minutes = 10
maximum_minutes = 12
lookback_hours = 36
output_dir = "output"
state_db = "var/agu.sqlite3"
fetch_images = false

[profile]
city = "Prishtina"
country_region = "Kosovo"

[profile.specific_interests]
robotics = 3
engineering = 3

[profile.local_information]
appetite = 3
policy = "ordinary"

[[feeds]]
id = "mag"
name = "Tech Magazine"
url = "https://mag.example/rss"
language = "en"
section = "Technology"
topics = ["robotics", "engineering"]
priority = 2

[[feeds]]
id = "kallxo"
name = "KALLXO"
url = "https://kallxo.example/rss"
language = "sq"
section = "Local"
priority = 2
""".strip(),
        encoding="utf-8",
    )

    report = build_edition(load_agu_config(cfg_path), as_of=now)
    selected_titles = {s["title"] for s in report["selected_stories"]}
    assert "Long historical toy essay" not in selected_titles
    assert "Crisp robotics controller design" in selected_titles
    assert "KEDS: Rritet konsumi i energjisë në Prishtinë" in selected_titles
    too_long = [d for d in report["decisions"] if d["status"] == "too_long"]
    assert len(too_long) == 1 and too_long[0]["title"] == "Long historical toy essay"


def test_unified_build_embeds_kagi_and_selected_feed_images_and_replays_offline(
    tmp_path: Path, monkeypatch
) -> None:
    from io import BytesIO
    from PIL import Image

    def _make_img(fmt: str, color: str) -> bytes:
        buf = BytesIO()
        with Image.new("RGB", (640, 400), color) as img:
            img.save(buf, format=fmt)
        return buf.getvalue()

    feed_webp = _make_img("WEBP", "#2a5d84")
    kagi_jpg = _make_img("JPEG", "#7a3b2e")
    now = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)

    sq_feed = (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" '
        'xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>Local SQ</title>'
        '<item><title>Prishtina hap laborator të ri për energji</title>'
        '<guid>sq-1</guid><link>https://local-sq.example/lajm/energji</link>'
        '<pubDate>Wed, 02 Dec 2026 05:00:00 GMT</pubDate>'
        '<content:encoded><![CDATA[<p><span>Universiteti i Prishtinës njoftoi më 02.12.2026\xa0 se konsumi u ul për 15 % pas modernizimit të rrjetit. </span></p>]]></content:encoded>'
        '</item></channel></rss>'
    ).encode("utf-8")

    kagi_categories = {
        "batchId": "batch-img",
        "createdAt": "2026-12-01T12:00:00Z",
        "categories": [{"id": "uuid-tech", "categoryId": "tech", "categoryName": "Technology"}],
    }
    kagi_stories = {
        "batchId": "batch-img",
        "createdAt": "2026-12-01T12:00:00Z",
        "categoryId": "tech",
        "categoryName": "Technology",
        "stories": [{
            "cluster_number": 1,
            "title": "Open-source robotics controller hits 2,000 Hz loop rate",
            "short_summary": "Engineers released an open-source robotics controller running real-time torque loops at 2,000 Hz.",
            "technical_details": ["Benchmarks verified 0.5 ms latency across 12 actuators [ithome.com#1] and [missing.example#9]."],
            "primary_image": {
                "url": "https://kagiproxy.com/img/robot-controller-1",
                "caption": "Bench test of the robotics controller board.",
                "credit": "Example Lab",
                "link": "https://www.ithome.com.tw/news/180937",
            },
            "articles": [{
                "title": "Robotics controller benchmark",
                "link": "https://www.ithome.com.tw/news/180937",
                "domain": "ithome.com.tw",
                "date": "2026-12-01T11:00:00Z",
            }],
        }],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://local-sq.example/feed":
            return httpx.Response(200, content=sq_feed, headers={"Content-Type": "application/rss+xml"})
        if url == "https://local-sq.example/lajm/energji":
            page = (
                '<html><head><meta property="og:image" content="https://local-sq.example/img/hero.webp"/>'
                '<meta property="og:image:alt" content="Pamje nga laboratori"/></head><body></body></html>'
            )
            return httpx.Response(200, text=page, headers={"Content-Type": "text/html"})
        if url == "https://local-sq.example/img/hero.webp":
            return httpx.Response(200, content=feed_webp, headers={"Content-Type": "image/webp"})
        if "/api/batches/latest/categories" in url or ("/categories" in url and "/stories" not in url):
            return httpx.Response(200, json=kagi_categories)
        if "/stories" in url:
            return httpx.Response(200, json=kagi_stories)
        if url == "https://kagiproxy.com/img/robot-controller-1":
            return httpx.Response(200, content=kagi_jpg, headers={"Content-Type": "image/jpeg"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    real_async = httpx.AsyncClient
    real_sync = httpx.Client
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real_async(transport=transport, **kw))
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_sync(transport=transport, **kw))

    cfg_path = tmp_path / "agu.toml"
    cfg_path.write_text(
        """
[edition]
title = "agu"
timezone = "Europe/Belgrade"
language = "en"
languages = ["en", "sq"]
minimum_minutes = 5
target_minutes = 10
maximum_minutes = 12
lookback_hours = 36
output_dir = "output"
state_db = "var/agu.sqlite3"
fetch_images = true

[profile]
city = "Prishtina"
country_region = "Kosovo"

[profile.specific_interests]
robotics = 3

[profile.local_information]
appetite = 3
policy = "ordinary"

[providers.kagi]
enabled = true
categories = ["tech"]
language = "en"

[[feeds]]
id = "local-sq"
name = "Local SQ"
url = "https://local-sq.example/feed"
language = "sq"
section = "Local"
priority = 2
""".strip(),
        encoding="utf-8",
    )

    config = load_agu_config(cfg_path)
    report = build_edition(config, as_of=now)
    assert report["story_count"] == 2
    assert all(story["has_image"] for story in report["selected_stories"])

    with ZipFile(report["epub_path"]) as zf:
        img_entries = [name for name in zf.namelist() if name.startswith("EPUB/images/")]
        assert len(img_entries) == 2
        local_xhtml = zf.read("EPUB/section-001-local.xhtml").decode("utf-8")
        assert "<figure>" in local_xhtml
        assert "02.12.2026 se konsumi u ul për 15%" in local_xhtml
        assert "<span>" not in local_xhtml
        tech_xhtml = zf.read("EPUB/section-002-technology.xhtml").decode("utf-8")
        assert "<figure>" in tech_xhtml
        assert "[ithome.com#1]" not in tech_xhtml
        assert "[missing.example#9]" not in tech_xhtml

    # Offline replay must reproduce the exact identical EPUB with both cached images and zero network!
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: (_ for _ in ()).throw(AssertionError("network forbidden")))
    monkeypatch.setattr(httpx, "Client", lambda **kw: (_ for _ in ()).throw(AssertionError("network forbidden")))
    replayed = replay_edition(config, Path(report["snapshot_path"]))
    assert replayed["epub_sha256"] == report["epub_sha256"]
    assert all(story["has_image"] for story in replayed["selected_stories"])


def test_contextual_interests_and_ai_mechanism_gate_apply_to_direct_feeds() -> None:
    from ereader_digest.unified import UnifiedCandidate, _profile_boost

    profile = compile_reader_profile(
        city="Prishtina",
        country_region="Kosovo",
        languages=("en", "sq"),
        minimum_reading_minutes=8,
        target_reading_minutes=11,
        maximum_reading_minutes=13,
        broad_interests={"education": 3, "culture_arts": 2},
        specific_interests={
            "child_development": 3,
            "artificial_intelligence": 3,
            "religious_philosophy": 2,
            "craftsmanship": 2,
            "emg": 3,
        },
        exclusions=(),
        world_news_appetite=1,
        local_information=LocalInformationPreferences(appetite=3, policy="ordinary"),
        contextual_interests={"child_development": ("education", "learning", "pedagogy", "research")},
    )

    def _cand(title: str, text: str) -> UnifiedCandidate:
        return UnifiedCandidate(
            story_key="k", provider="feed:test", provider_kind="feed", source_id="test",
            source_name="Test", section="World", title=title, language="en",
            canonical_url="https://example.test/x", source_urls=(), doi=None,
            published_at=None, publication_date_display=None, body_xhtml=f"<p>{text}</p>",
            plain_text=text, image=None, reading_seconds=60, effective_words=40,
            update_claims=(), content_hash="h", base_priority=1.0,
        )

    # Generic parenting screen-time post must NOT trigger contextual child_development.
    _, matched_parenting = _profile_boost(
        _cand("Five ways to limit screen time at dinner", "Parents set timers for family meals."),
        profile,
    )
    assert "child_development" not in matched_parenting

    # Serious education research on screen exposure DOES trigger contextual child_development.
    _, matched_research = _profile_boost(
        _cand("Longitudinal study on screen exposure and early learning", "Education research tracked classroom pedagogy."),
        profile,
    )
    assert "child_development" in matched_research

    # Substantive AI mechanism boosts; marketing fluff without mechanism does not.
    _, matched_fluff = _profile_boost(
        _cand("Startup launches shiny AI brand campaign", "Executives announced a new marketing slogan for artificial intelligence."),
        profile,
    )
    assert "artificial_intelligence" not in matched_fluff

    _, matched_real_ai = _profile_boost(
        _cand("Open-weight reasoning model architecture benchmark", "Researchers evaluated inference latency on artificial intelligence benchmarks."),
        profile,
    )
    assert "artificial_intelligence" in matched_real_ai

    # Rich vocabularies match Islamic philosophy, craftsmanship, and surface EMG.
    _, matched_rich = _profile_boost(
        _cand("Sufi metaphysics and handmade weaving instruments", "Artisans studied Islamic intellectual history alongside surface EMG sensors."),
        profile,
    )
    assert {"religious_philosophy", "craftsmanship", "emg"} <= set(matched_rich)


def test_provider_fair_curation_lure_guards_research_recency_and_local_priority() -> None:
    from ereader_digest.models import Story, StoryContentBlock, StoryProvenance
    from ereader_digest.unified import (
        AguConfig,
        EditionSettings,
        KagiProviderConfig,
        ResearchProviderConfig,
        UnifiedCandidate,
        _profile_boost,
        _score_candidate,
        _story_to_candidate,
        compose_unified,
    )

    now = datetime(2026, 12, 6, 7, 0, tzinfo=UTC)
    profile = compile_reader_profile(
        city="Prishtina",
        country_region="Kosovo",
        languages=("en", "sq"),
        minimum_reading_minutes=8,
        target_reading_minutes=11,
        maximum_reading_minutes=13,
        broad_interests={"science": 3, "education": 3, "politics_government": 0},
        specific_interests={
            "biorobotics": 3,
            "prosthetics": 3,
            "biomechanics": 3,
            "bioinformatics": 3,
            "fpga": 2,
            "design": 3,
            "open_source": 3,
            "unusual_science": 3,
            "cognitive_science": 3,
            "pedagogy": 3,
            "student_agency": 3,
        },
        exclusions=(),
        world_news_appetite=1,
        local_information=LocalInformationPreferences(
            appetite=3,
            policy="ordinary",
            useful_categories=("public_services", "local_economy", "education"),
        ),
    )

    def _feed_cand(
        key: str,
        title: str,
        text: str,
        *,
        section: str = "General",
        priority: float = 2.0,
        published_at: datetime | None = now - timedelta(hours=3),
        words: int = 240,
        seconds: int = 75,
        is_local: bool = False,
        fresh: bool = True,
    ) -> UnifiedCandidate:
        return UnifiedCandidate(
            story_key=f"feed:{key}", provider=f"feed:{key}", provider_kind="feed", source_id=key,
            source_name=key, section=section, title=title, language="en",
            canonical_url=f"https://example.test/{key}", source_urls=(), doi=None,
            published_at=published_at, publication_date_display="6 December 2026",
            body_xhtml=f"<p>{text}</p>", plain_text=text, image=None,
            reading_seconds=seconds, effective_words=words, update_claims=(),
            content_hash=f"h-{key}", base_priority=priority, is_local=is_local,
            fresh_since_kagi_batch=fresh,
        )

    # False-positive vocabulary traps must not fire unrelated topics.
    _, m_hotel = _profile_boost(
        _feed_cand("hotel", 'Boutique brand opens "anti-design" luxury hotel', "The hotel design brings warm hospitality interiors and cocktails."),
        profile,
    )
    assert "design" not in m_hotel

    _, m_synth = _profile_boost(
        _feed_cand("synth", "Budget Synth Build Simplifies Sound Theory", "This audio synthesis project makes retro square waves with two oscillators."),
        profile,
    )
    assert "fpga" not in m_synth

    _, m_aging = _profile_boost(
        _feed_cand("space", "Aging spacecraft completes final orbit", "Engineers retired the aging satellite after twenty years in orbit."),
        profile,
    )
    assert "bioinformatics" not in m_aging

    _, m_fidget = _profile_boost(
        _feed_cand("fidget", "Pocket fidget slider with crisp tactile feedback", "Magnets provide pleasant tactile feedback and sensory feedback on a desk."),
        profile,
    )
    assert "prosthetics" not in m_fidget

    _, m_game = _profile_boost(
        _feed_cand("game", "Publisher brings battle royale to Linux beta, excluding Steam Deck", "The game uses a Linux kernel anti-cheat driver."),
        profile,
    )
    assert "open_source" not in m_game

    _, m_math_ed = _profile_boost(
        _feed_cand("mathed", "Anxiety and Intrinsic Motivation in Learning Mathematics", "Students reported math anxiety during self-directed learning in high school."),
        profile,
    )
    assert "unusual_science" not in m_math_ed

    def _story(
        story_id: str,
        title: str,
        summary: str,
        *,
        source_name: str,
        url: str,
        published_at: datetime,
        provenance: StoryProvenance,
    ) -> Story:
        return Story(
            id=story_id,
            title=title,
            language="en",
            scope="world",
            topics=(),
            locations=(),
            public_importance=1,
            confidence="high",
            options=(),
            content_blocks=(StoryContentBlock("summary", summary),),
            source_items=(
                Item(
                    key=story_id, source_id=provenance.source_system, source_name=source_name, source_priority=1,
                    source_item_id=story_id, canonical_url=url,
                    title=title, author=None, published_at=published_at,
                    first_seen_at=now, body_xhtml=f"<p>{summary}</p>",
                ),
            ),
            provenance=(provenance,),
        )

    # Kagi country_region category normalizes into Local and useful civic alerts outrank partisan rows.
    kagi_frost = _story(
        "kagi:frost",
        "Hydrometeorological Institute warns of frost down to -11°C in Kosovo",
        "Kosovo's hydrometeorological institute issued a frost warning for Prishtina and surrounding municipalities with temperatures dropping to -11°C.",
        source_name="Koha",
        url="https://koha.example/frost",
        published_at=now - timedelta(hours=6),
        provenance=StoryProvenance("kagi-news", "kagi", group_label="Kosovo", provider_rank=2),
    )
    kagi_diplomatic = _story(
        "kagi:diplomatic",
        "EU Commissioner visits Kosovo for bilateral diplomatic consultations",
        "Diplomatic officials met the prime minister and opposition leaders in Kosovo to discuss bilateral cooperation and trade.",
        source_name="Gazeta",
        url="https://gazeta.example/diplomacy",
        published_at=now - timedelta(hours=5),
        provenance=StoryProvenance("kagi-news", "kagi", group_label="Kosovo", provider_rank=1),
    )
    c_frost = _story_to_candidate(
        kagi_frost,
        provider_kind="kagi",
        default_language="en",
        kagi_batch_created_at=now - timedelta(hours=10),
        strict_licensed_text=False,
        local_places=("Prishtina", "Kosovo"),
    )
    c_diplo = _story_to_candidate(
        kagi_diplomatic,
        provider_kind="kagi",
        default_language="en",
        kagi_batch_created_at=now - timedelta(hours=10),
        strict_licensed_text=False,
        local_places=("Prishtina", "Kosovo"),
    )
    assert c_frost.section == "Local" and c_frost.is_local is True
    _, frost_score, _, _ = _score_candidate(c_frost, profile, now)
    _, diplo_score, _, _ = _score_candidate(c_diplo, profile, now)
    assert frost_score > diplo_score

    # Fresh biorobotics preprint outranks 2-year-old back-catalog ERIC paper, and both beat unmatched hotel PR + paywall stub.
    fresh_paper = _story_to_candidate(
        _story(
            "openalex:exo",
            "Biomimetic Exoskeleton and Prosthetic Leg Gait Mechanism",
            "We designed a bio-inspired robot exoskeleton and lower-limb prosthesis for amputee gait biomechanics, validated with 14% lower metabolic cost across 12 participants.",
            source_name="OpenAlex",
            url="https://doi.org/10.1000/exo1",
            published_at=now - timedelta(days=3),
            provenance=StoryProvenance("openalex", "openalex"),
        ),
        provider_kind="research",
        default_language="en",
        kagi_batch_created_at=None,
        strict_licensed_text=False,
    )
    old_eric = _story_to_candidate(
        _story(
            "eric:old",
            "Self-Directed Learning and Pedagogy in Student Agency",
            "A 2024 survey of 200 university students examining student agency, pedagogy, and project-based learning in classroom education.",
            source_name="ERIC",
            url="https://eric.example/old",
            published_at=now - timedelta(days=400),
            provenance=StoryProvenance("eric", "eric"),
        ),
        provider_kind="research",
        default_language="en",
        kagi_batch_created_at=None,
        strict_licensed_text=False,
    )
    hotel_pr = _feed_cand(
        "dezeen",
        'Boutique brand opens "anti-design" luxury hotel',
        "The hotel opens next month with moody lighting and velvet lounges.",
        section="Design & Craft",
        words=300,
    )
    paywall_stub = _feed_cand(
        "stub",
        "Quantum photonic semiconductor platform",
        "Published online: doi 10.1000/stub. A silicon photonic chip.",
        section="Science",
        words=42,
    )

    _, exo_score, _, _ = _score_candidate(fresh_paper, profile, now)
    _, eric_score, _, _ = _score_candidate(old_eric, profile, now)
    _, hotel_score, _, _ = _score_candidate(hotel_pr, profile, now)
    _, stub_score, _, _ = _score_candidate(paywall_stub, profile, now)
    assert exo_score > eric_score
    assert exo_score > stub_score
    assert frost_score > hotel_score

    # Compose edition: unmatched hotel PR must NOT be added as filler even when budget has room!
    cfg = AguConfig(
        edition=EditionSettings(
            title="agu", timezone="Europe/Belgrade", language="en", languages=("en", "sq"),
            minimum_minutes=8, target_minutes=11, maximum_minutes=13, lookback_hours=36,
            output_dir=Path("."), state_db=Path("unused.sqlite3"),
        ),
        profile=profile,
        feeds=(),
        kagi=KagiProviderConfig(enabled=True),
        research=ResearchProviderConfig(enabled=True),
        kobo_state_dir=None,
        kobo_keep_latest=None,
    )
    edition, _, decisions, _, _ = compose_unified(
        [c_frost, c_diplo, fresh_paper, old_eric, hotel_pr],
        cfg,
        {},
        now=now,
        issue_date=now.date(),
    )
    selected_titles = [item.title for item in edition.items]
    assert fresh_paper.title in selected_titles
    assert c_frost.title in selected_titles
    assert hotel_pr.title not in selected_titles
    hotel_decision = next(d for d in decisions if d["story_key"] == hotel_pr.story_key)
    assert hotel_decision["status"] == "filtered_low_score"
