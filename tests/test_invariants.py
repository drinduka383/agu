"""Property-based & formal invariant tests covering historical bugs and proven contracts."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
import random
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

from PIL import Image
import pytest

from ereader_digest.continuity import (
    _CJK_RUN_RE,
    _LATIN_TOKEN_RE,
    _STOPWORDS,
    _canonical_token,
    _cjk_tokens,
    _fold_latin,
    _tokens,
    multilingual_update_claims,
    new_update_claims,
)
from ereader_digest.cover import CoverInfo, render_cover_jpeg, render_cover_png
from ereader_digest.discovery import (
    TERMS,
    TextIndex,
    count_terms_indexed,
    has_term,
    has_term_indexed,
)
from ereader_digest.epub import article_id, build_epub
from ereader_digest.http_client import validate_public_url
from ereader_digest.kepub import _split_segments, epub_to_kepub_bytes, transform_xhtml_to_kepub
from ereader_digest.kobo_sync import SyncToken, redact_secrets
from ereader_digest.models import (
    Edition,
    Item,
    LocalInformationPreferences,
    PresentationOption,
    PublicationConfig,
    ReaderProfile,
    Story,
    StoryContentBlock,
    StoryProvenance,
)
from ereader_digest.reading_time import (
    effective_word_count,
    estimate_reading_seconds,
    normalize_language_tag,
)
from ereader_digest.state import dedupe_url_key
from ereader_digest.story_render import (
    _latex_inline_xhtml,
    matches_exclusion_term,
    render_story_xhtml,
    story_source_label,
)
from ereader_digest.unified import (
    AguConfig,
    EditionSettings,
    KagiProviderConfig,
    ResearchProviderConfig,
    UnifiedCandidate,
    _story_to_candidate,
    compose_unified,
    deduplicate_candidates,
)

NOW = datetime(2026, 12, 7, 7, 0, tzinfo=UTC)


def _naive_has_term(text: str, vocabulary: tuple[str, ...]) -> bool:
    if not text or not vocabulary:
        return False
    folded = text.casefold()
    terms = sorted({t.casefold() for t in vocabulary if t}, key=len, reverse=True)
    if not terms:
        return False
    pat = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(t) for t in terms) + r")(?!\w)")
    return bool(pat.search(folded))


def test_property_text_index_matches_naive_word_boundary_regex() -> None:
    """Formal equivalence: TextIndex O(1) word-set + substring precheck == naive boundary regex."""
    rng = random.Random(20261207)
    pool = [
        "robot", "robotics", "risc-v", "open", "source", "software", "c++", "ai", "emg",
        "neural", "network", "foo_bar", "Prishtinë", "çmim", "straße", "开源", "机器人",
        "micro-controller", "gpu", "fpga", "123", "x.y", "hello", "world", "",
    ]
    seps = [" ", "-", "_", "/", ".", ",", ":", ";", "\n", " (", ") ", "—", ""]
    vocabs: list[tuple[str, ...]] = [
        ("open source", "open source software", "linux", "risc-v"),
        ("c++", "gpu", "fpga", "ai", "emg"),
        ("robot", "robotics", "foo", "prishtinë", "strasse", "开源"),
        TERMS["biorobotics"],
        TERMS["semiconductors"],
        TERMS["open_source"],
    ]
    for _ in range(300):
        pieces = []
        for _ in range(rng.randint(1, 14)):
            tok = rng.choice(pool)
            if rng.random() < 0.35:
                tok = tok.upper()
            elif rng.random() < 0.2:
                tok = tok.title()
            pieces.append(tok + rng.choice(seps))
        text = "".join(pieces)
        idx = TextIndex.from_text(text)
        for vocab in vocabs:
            assert has_term_indexed(idx, vocab) == _naive_has_term(text, vocab), (text, vocab)
            assert has_term(text, vocab) == _naive_has_term(text, vocab)
            expected_count = min(2, sum(_naive_has_term(text, (t,)) for t in {v.casefold() for v in vocab if v}))
            assert count_terms_indexed(idx, vocab, limit=2) == expected_count


def test_property_ascii_tokens_fast_path_matches_unicode_reference() -> None:
    """Formal equivalence: ASCII fast path in continuity._tokens matches full NFKC+NFKD pipeline."""
    import unicodedata

    def ref_tokens(text: str) -> list[str]:
        normalized = unicodedata.normalize("NFKC", text).casefold()
        folded = _fold_latin(normalized)
        raw = _LATIN_TOKEN_RE.findall(folded)
        latin = {
            token for token in (_canonical_token(value) for value in raw)
            if len(token) > 2 and token not in _STOPWORDS
        }
        return sorted(latin | set(_cjk_tokens(normalized)))

    rng = random.Random(42)
    ascii_words = ["Adopted", "releasing", "completed", "robots", "systems", "2026", "v1.2-rc1", "the", "a", "class"]
    unicode_words = ["Prishtinë", "çështje", "shqipëria", "straße", "机器人", "开源假肢", "ﬁle", "24%"]
    for _ in range(300):
        words = [rng.choice(ascii_words) for _ in range(rng.randint(1, 12))]
        if rng.random() < 0.5:
            words.append(rng.choice(unicode_words))
        sample = " ".join(words)
        assert _tokens(sample) == ref_tokens(sample)


def test_property_deduplicate_candidates_is_permutation_invariant_and_transitive() -> None:
    """Union-Find deduplication is formally independent of input arrival order (fixes [A, C, B] bridge bug)."""
    def cand(key: str, *, title: str, url: str | None = None, urls: tuple[str, ...] = (), doi: str | None = None, words: int = 120) -> UnifiedCandidate:
        return UnifiedCandidate(
            story_key=key, provider=f"p:{key}", provider_kind="feed", source_id=key,
            source_name=key, section="Tech", title=title, language="en",
            canonical_url=url, source_urls=urls, doi=doi, published_at=NOW,
            publication_date_display="7 December 2026", body_xhtml="<p>text</p>",
            plain_text="text", image=None, reading_seconds=45, effective_words=words,
            update_claims=(), content_hash=f"h-{key}", base_priority=1.0,
        )

    # Explicit minimal counterexample: B bridges A (via URL) and C (via DOI)
    a = cand("a", title="Alpha independent headline", url="https://example.org/shared", urls=("https://example.org/shared",))
    c = cand("c", title="Gamma unrelated wording", url="https://other.org/paper", doi="10.1000/bridge.1")
    b = cand("b", title="Beta bridge record", url="https://example.org/shared", urls=("https://example.org/shared",), doi="10.1000/bridge.1", words=240)
    d = cand("d", title="Delta completely distinct story", url="https://unique.org/delta")

    rng = random.Random(99)
    baseline_keys = None
    baseline_urls = None
    for perm in [
        [a, b, c, d],
        [a, c, b, d],
        [c, a, b, d],
        [d, c, b, a],
        *(rng.sample([a, b, c, d], 4) for _ in range(12)),
    ]:
        merged, _ = deduplicate_candidates(perm, ("en",))
        assert len(merged) == 2  # {a,b,c} collapses to 1 connected component + {d}
        keys = {m.story_key for m in merged}
        urls_by_key = {m.story_key: m.source_urls for m in merged}
        if baseline_keys is None:
            baseline_keys, baseline_urls = keys, urls_by_key
        else:
            assert keys == baseline_keys
            assert urls_by_key == baseline_urls


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.org/file",
        "javascript:alert(1)",
        "https://user:pass@example.org/feed",
        "http://localhost/admin",
        "http://sub.localhost/admin",
        "http://printer.local/status",
        "http://metadata.internal/latest",
        "http://127.0.0.1/",
        "http://127.1/",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
        "http://10.0.0.1/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/",
        "http://100.127.255.254/",
        "http://0.0.0.0/",
        "http://224.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:100.64.0.1]/",
        "http://[fe80::1]/",
        "http://[fe80::1%25eth0]/",
        "http://[64:ff9b::127.0.0.1]/",
        "http://[2002:7f00:0001::1]/",
        "http://[fc00::1]/",
    ],
)
def test_property_ssrf_guard_blocks_all_non_public_literals_and_schemes(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_public_url(bad_url, check_dns=False)


def test_property_exclusion_word_boundaries_case_empty_and_cjk() -> None:
    rng = random.Random(1234)
    # Empty or whitespace terms must NEVER exclude anything
    for blank in ("", " ", "\t\n"):
        assert not matches_exclusion_term(blank, "any article text! 123")
    # Case-insensitivity regardless of caller casing
    assert matches_exclusion_term("Crime", "REPORT ON CRIME IN 2026")
    assert matches_exclusion_term("CRIME", "cyber crimes rising")
    # Latin terms must not match embedded inside longer words
    prefixes = ["dis", "in", "re", "un", "micro", "pre"]
    suffixes = ["inate", "ation", "ing", "able", "ology", "ist"]
    for _ in range(100):
        word = rng.choice(prefixes) + "crime" + rng.choice(suffixes)
        assert not matches_exclusion_term("crime", f"The {word} algorithm worked well.")
    # CJK substring matching works across mixed text
    assert matches_exclusion_term("八卦", "娱乐八卦新闻")
    assert not matches_exclusion_term("八卦", "开源假肢机器人")


def test_property_latex_inline_never_corrupts_currency_and_always_emits_valid_xml() -> None:
    """Currency pairs ($5-$10, $10,$20, $5/$10) remain intact and arbitrary strings yield valid XML."""
    for currency in (
        "Costs $5-$10 per unit.",
        "Tiers $10,$20 available.",
        "Prices $5/$10 or $100$ flat.",
        "Between $5 and $10 & under < 20%.",
    ):
        rendered = _latex_inline_xhtml(currency)
        assert rendered.count("$") == currency.count("$"), (currency, rendered)
        ET.fromstring(f"<p>{rendered}</p>")

    # Real LaTeX math still renders cleanly
    assert "x<sub>1</sub><sup>2</sup> + α" in _latex_inline_xhtml(r"Given $x_1^2 + \alpha$, result holds.")
    assert "<em>fast</em>" in _latex_inline_xhtml(r"A \emph{fast} controller.")

    # Fuzz 250 adversarial strings: output MUST always be well-formed XML
    rng = random.Random(777)
    atoms = ["$", "\\", "{", "}", "_", "^", "<", ">", "&", "\"", "'", "5", "10", "-", ",", "/", "x", "alpha", " ", "\\emph{", "\\alpha"]
    for _ in range(250):
        raw = "".join(rng.choice(atoms) for _ in range(rng.randint(1, 28)))
        out = _latex_inline_xhtml(raw)
        ET.fromstring(f"<p>{out}</p>")


def test_property_reading_time_monotonic_positive_and_cjk_accurate() -> None:
    rng = random.Random(314)
    chunks = [
        "Prishtina urban robotics lab tested tendon actuators.",
        "Kuvendi i Kosovës miratoi buxhetin për laboratorët universitarë.",
        "上海研究团队发布了开源肌电假肢手控制框架，响应延迟降至十八毫秒。",
        "<p>Mixed <strong>HTML</strong> with <em>tags</em> and numbers 42%.</p>",
    ]
    assert estimate_reading_seconds("") >= 1
    assert effective_word_count("") == 0
    for _ in range(100):
        a = rng.choice(chunks)
        b = rng.choice(chunks)
        sa = estimate_reading_seconds(a)
        sab = estimate_reading_seconds(a + " " + b)
        assert sa >= 1
        assert sab >= sa
    # 450 CJK chars ~ 60 seconds (never collapsed to 1 Latin word!)
    assert 55 <= estimate_reading_seconds("机" * 450) <= 65


def test_property_epub_article_ids_valid_ncnames_and_collision_free() -> None:
    rng = random.Random(2026)
    keys = [
        f"kaagu-agu:openalex:{'1' * 60}{i:04d}" for i in range(150)
    ] + [
        f"key-{i}-{''.join(rng.choices('abcëç中文:/?#[]@!', k=12))}" for i in range(150)
    ]
    ids = [article_id(k) for k in keys]
    assert len(set(ids)) == len(keys)
    assert all(re.fullmatch(r"article-[0-9a-f]{16}", aid) for aid in ids)
    assert ids == [article_id(k) for k in keys]


def test_property_kepub_preserves_text_unique_spans_and_idempotency(tmp_path: Path) -> None:
    rng = random.Random(888)
    sentences = [
        "First sentence in English.",
        "Second sentence with 24% gain!",
        "A është kjo fjali në shqip?",
        "开源肌电假肢手控制框架发布。",
    ]
    for _ in range(40):
        body_parts = ['<div id="story-top"></div><main class="story-page"><h1>Section</h1><article id="article-0123456789abcdef"><h2>Title</h2>']
        for _ in range(rng.randint(1, 4)):
            s1, s2 = rng.choice(sentences), rng.choice(sentences)
            kind = rng.choice(["p", "ul", "blockquote", "code"])
            if kind == "p":
                body_parts.append(f"<p>{s1} <strong>{s2}</strong></p>")
            elif kind == "ul":
                body_parts.append(f"<ul><li>{s1}</li><li>{s2}</li></ul>")
            elif kind == "blockquote":
                body_parts.append(f"<blockquote><p>{s1}</p></blockquote>")
            else:
                body_parts.append(f"<p>{s1} <code>x = 1</code> {s2}</p>")
        body_parts.append("</article></main>")
        xhtml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>T</title></head>'
            f'<body>{"".join(body_parts)}</body></html>'
        ).encode("utf-8")

        once = transform_xhtml_to_kepub(xhtml)
        twice = transform_xhtml_to_kepub(once)
        assert twice == once  # Idempotency

        orig_root = ET.fromstring(xhtml)
        kepub_root = ET.fromstring(once)
        assert "".join(orig_root.itertext()) == "".join(kepub_root.itertext())  # Exact text preservation

        ns = {"h": "http://www.w3.org/1999/xhtml"}
        span_ids = [
            el.get("id")
            for el in kepub_root.findall(".//h:span", ns)
            if "koboSpan" in (el.get("class") or "").split()
        ]
        assert len(span_ids) == len(set(span_ids))
        assert all(re.fullmatch(r"kobo\.\d+\.\d+", sid or "") for sid in span_ids)

    # Full EPUB -> KePub preserves OCF mimetype invariant
    pub = PublicationConfig(
        title="agu", language="en", timezone="UTC", hours=24, max_items=5,
        output_dir=tmp_path, database=tmp_path / "s.sqlite3", concurrency=1,
        connect_timeout_seconds=1, read_timeout_seconds=1, max_response_bytes=100_000,
        cover_style="aperture",
    )
    item = Item(
        key="k1", source_id="s", source_name="Kagi brief · lajmi.net (+2)", source_priority=1,
        source_item_id="k1", canonical_url="https://lajmi.net/a", title="Test story",
        author=None, published_at=NOW, first_seen_at=NOW,
        body_xhtml='<p class="summary">Lead sentence.</p><ul class="key-facts"><li><strong>PM2.5:</strong> 68 AQI.</li></ul>',
        section="Local", language="en",
    )
    edition = Edition("urn:agu:kepub-inv", "drin", NOW, NOW.date(), 10, (item,))
    epub_path = build_epub(edition, pub, tmp_path / "test.epub")
    kepub_bytes = epub_to_kepub_bytes(epub_path.read_bytes())
    with ZipFile(BytesIO(kepub_bytes)) as kz:
        names = kz.namelist()
        assert names[0] == "mimetype"
        assert kz.getinfo("mimetype").compress_type == ZIP_STORED
        assert kz.read("mimetype") == b"application/epub+zip"
        assert "EPUB/images/cover.png" in names


def test_property_kobo_sync_token_roundtrip_and_secret_redaction() -> None:
    rng = random.Random(555)
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_=+/"
    for _ in range(150):
        seq = rng.randint(0, 10**6)
        kobo = "".join(rng.choices(alphabet, k=rng.randint(0, 60)))
        tok = SyncToken(seq=seq, kobo=kobo)
        assert SyncToken.decode(tok.encode()) == tok

    hex_chars = "0123456789abcdefABCDEF"
    for _ in range(150):
        secret = "".join(rng.choices(hex_chars, k=rng.choice([16, 32, 48, 64])))
        line = f"GET https://pi.ts.net/kobo/{secret}/v1/library/sync status=200"
        redacted = redact_secrets(line)
        assert secret not in redacted
        assert "/kobo/[redacted]/" in redacted


def test_property_direct_provenance_and_organic_quota_free_composition() -> None:
    """Kagi briefs & research abstracts are labeled honestly; organic composition has no per-section quotas."""
    kagi_story = Story(
        id="kaagu:p1",
        title="Prishtina air quality drops to 44th",
        source_items=(
            Item("i1", "kagi", "lajmi.net", 1, "1", "https://lajmi.net/a", "T", None, NOW, NOW, ""),
            Item("i2", "kagi", "veriu.info", 1, "2", "https://veriu.info/b", "T", None, NOW, NOW, ""),
            Item("i3", "kagi", "kosovo-online.com", 1, "3", "https://www.kosovo-online.com/c", "T", None, NOW, NOW, ""),
        ),
        topics=("kosovo",), locations=("Prishtina",), scope="local",
        public_importance=2, confidence=3, options=(PresentationOption("standard", 60),),
        content_blocks=(StoryContentBlock("summary", "Prishtina ranked 44th for air pollution."),),
        provenance=(StoryProvenance("kagi", "p1", "kosovo", "Kosovo", "https://lajmi.net/a", 1, NOW),),
        language="en",
    )
    assert story_source_label(kagi_story, "kagi") == "Kagi brief · lajmi.net (+2)"

    arxiv_story = Story(
        id="kaagu:arxiv:1",
        title="Tendon-driven prosthetic hand control",
        source_items=(
            Item("a1", "arxiv", "arXiv", 1, "1", "https://arxiv.org/abs/2612.00001", "T", None, NOW, NOW, ""),
        ),
        topics=("robotics",), locations=(), scope="global",
        public_importance=1, confidence=2, options=(PresentationOption("standard", 60),),
        content_blocks=(StoryContentBlock("summary", "We tested a tendon-driven prosthetic hand with 94% grasp success."),),
        provenance=(StoryProvenance("arxiv", "2612.00001", "robotics", "Robotics", "https://arxiv.org/abs/2612.00001", 1, NOW),),
        language="en",
    )
    assert story_source_label(arxiv_story, "research") == "arXiv abstract"

    # Organic quota-free test: 2 strong robotics stories beat 1 weak miscellaneous story (no participation quota!)
    profile = ReaderProfile(
        target_reading_minutes=2, maximum_reading_minutes=3, location="Prishtina",
        interests={"robotics": 3, "prosthetics": 3},
        specific_interests={"robotics": 3, "prosthetics": 3},
        broad_interests={"science": 1},
        local_information=LocalInformationPreferences(appetite=2, policy="ordinary"),
    )
    cfg = AguConfig(
        edition=EditionSettings(
            title="agu", timezone="UTC", language="en", languages=("en",),
            minimum_minutes=1, target_minutes=2, maximum_minutes=3, lookback_hours=36,
            output_dir=Path("."), state_db=Path("unused.sqlite3"),
            max_per_feed=3, max_per_section=3, max_article_seconds=120,
        ),
        profile=profile, feeds=(), kagi=KagiProviderConfig(enabled=True),
        research=ResearchProviderConfig(enabled=True), kobo_state_dir=None, kobo_keep_latest=None,
    )

    def mk_cand(key: str, section: str, title: str, text: str, secs: int = 70) -> UnifiedCandidate:
        return UnifiedCandidate(
            story_key=key, provider="feed:f", provider_kind="feed", source_id=f"f-{key}",
            source_name=f"Source {key}", section=section, title=title, language="en",
            canonical_url=f"https://example.org/{key}", source_urls=(f"https://example.org/{key}",),
            doi=None, published_at=NOW, publication_date_display="7 December 2026",
            body_xhtml=f"<p>{text}</p>", plain_text=text, image=None,
            reading_seconds=secs, effective_words=200, update_claims=(),
            content_hash=f"h-{key}", base_priority=2.0,
        )

    c1 = mk_cand("r1", "Robotics", "Tendon actuator prosthetic hand robotics benchmark",
                 "Prosthetic hand robotics mechanism achieves 95% closed-loop grasp control with sensory feedback.", secs=70)
    c2 = mk_cand("r2", "Robotics", "Bionic prosthetic arm robotics torque controller",
                 "Wearable assistive robotics arm improves torque control and myoelectric prosthetic feedback.", secs=70)
    c3 = mk_cand("m1", "Misc", "General science museum weekend schedule",
                 "Local visitors can attend the science museum exhibition this weekend.", secs=70)

    edition, _, _, _, used = compose_unified([c1, c2, c3], cfg, {}, now=NOW, issue_date=NOW.date())
    assert used <= cfg.edition.maximum_minutes * 60
    selected_keys = [it.key for it in edition.items]
    assert selected_keys == ["r1", "r2"]  # Both strong Robotics stories win organically over weak Misc slot!


def test_property_cover_zero_4bit_blotches_and_zero_obi_bleed() -> None:
    """Across varied dates and headlines, cover PNG & JPEG maintain clean 4-bit e-ink field & seam."""
    cases = [
        ("2026-01-01", "New Year robotics milestone", 8, 4),
        ("2026-07-19", "Tendon-driven prosthetic finger actuator cuts mass in half", 14, 9),
        ("2026-12-31", "Prishtina ranks 44th for pollution after the index falls", 11, 7),
    ]
    for iso, headline, mins, count in cases:
        info = CoverInfo(
            issue_date=iso, title=iso, reading_minutes=mins, story_count=count,
            languages=("en", "sq"), lead_headline=headline,
            sections=(("Local", 2), ("Robotics", 5), ("Science", 4)),
        )
        png = render_cover_png(info, 1072, 1448, style="aperture")
        jpg = render_cover_jpeg(info, 1072, 1448, style="aperture")
        with Image.open(BytesIO(png)) as p_im, Image.open(BytesIO(jpg)) as j_im:
            p_upper = p_im.crop((0, 0, 1072, 1000)).tobytes()
            j_upper = j_im.crop((0, 0, 1072, 1000)).tobytes()
            assert sum(1 for r, d in zip(p_upper, j_upper) if r == 0 and d >= 16) == 0
            # White obi top 8-pixel strip directly below aligned hy=1024 has zero dark JPEG bleed
            obi_top = j_im.crop((0, 1024, 1072, 1032)).tobytes()
            assert min(obi_top) == 255


def test_property_url_and_language_normalizers_are_idempotent() -> None:
    for url in (
        "https://Example.COM/path/?utm_source=x&b=2&a=1#frag",
        "http://www.lajmi.net/story/?fbclid=123&id=5",
        "https://arxiv.org/abs/2612.00001/",
    ):
        d1 = dedupe_url_key(url)
        assert d1 is not None
        assert dedupe_url_key(d1) == d1

    for tag in ("en", "EN_us", "sq-xk", "zh-hans-cn", "ja", "DE_de"):
        n1 = normalize_language_tag(tag)
        assert n1 is not None
        assert normalize_language_tag(n1) == n1
