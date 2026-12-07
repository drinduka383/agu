import asyncio
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
import pytest

from ereader_digest.extract import article_to_xhtml, clean_to_xhtml, extract_linked_pages
from ereader_digest.models import ArticleImage, FeedConfig
from test_epub import _publication, sample_item


FIXTURES = Path(__file__).parent / "fixtures"


def fragment(value: str) -> ET.Element:
    return ET.fromstring(f"<body>{value}</body>")


def test_real_figures_are_omitted_and_code_keeps_exact_whitespace() -> None:
    raw = (FIXTURES / "raspberry-pi.html").read_text(encoding="utf-8")
    root = fragment(clean_to_xhtml(raw))
    code = root.findall(".//pre/code")
    assert len(code) == 1
    assert code[0].text == fragment(raw).find(".//pre/code").text
    assert len(code[0].text.splitlines()) == 22
    assert len(root.findall(".//p/code")) == 3
    assert [n.text for n in root.findall("h3")] == ["The little language", "Hooking it into the bootloader"]
    assert root.find(".//strong/em") is not None
    assert len(root.findall(".//a")) == 1
    assert not root.findall(".//figure") and not root.findall(".//figcaption")
    text = "".join(root.itertext())
    for caption in ("pre-production", "ST7789", "least messy", "oversampled SPI", "appeared first"):
        assert caption not in text
    assert not any("mled" in "".join(n.itertext()) for n in root.findall(".//p"))


def test_real_details_footer_and_detached_caption_are_removed() -> None:
    result = clean_to_xhtml((FIXTURES / "nasa-details.html").read_text(encoding="utf-8"), "https://example.test/story")
    root = fragment(result)
    assert len(root.findall(".//li")) == 5
    assert root.find(".//a").get("href") == "https://example.test/register"
    assert root.findall(".//a")[1].get("href") == "mailto:webinar@example.test"
    for residue in ("Share", "Details", "Last Updated", "Location", "NASA Headquarters",
                    "Related Terms", "General", "Events", "Technicians", "Credit:"):
        assert residue not in result
    assert not root.findall(".//div")  # Empty footer/media wrappers are gone too.


def test_real_press_footer_is_removed_but_source_information_stays() -> None:
    result = clean_to_xhtml((FIXTURES / "nasa-press-footer.html").read_text(encoding="utf-8"))
    assert "controlled fires" in result and "For more information" in result
    assert "https://www.nasa.gov/ames" in result
    for residue in ("-end-", "Example Editor", "555", "subscribe", "editor@example.test"):
        assert residue not in result


@pytest.mark.parametrize("raw", [
    "<h2>Share</h2><p>Share the observations with your colleagues.</p><h2>Details</h2><p>Details matter in this experiment.</p>",
    "<p>Location</p><p>General</p><p>Events</p>",
    "<p>Last Updated</p><p>This label is part of the discussion.</p>",
    "<p>Share</p><p>Details</p><p>Last Updated</p><p>The story continues with substantive prose after the labels.</p>",
    "<blockquote><p>Subscribe to our newsletter</p></blockquote>",
    "<blockquote><p>Share</p><p>Details</p><p>Last Updated</p></blockquote>",
    "<pre><code>Share\nDetails\nLast Updated</code></pre>",
    "<p>Contact editor@example.test or call 202-555-0142 to attend the event.</p>",
    "<p>-end-</p><p>The name of the experiment is significant.</p>",
    "<p>-end-</p><p>Editor<br/>202-555-0142<br/>editor@example.test</p><p>A final warning explains why the experiment stopped.</p>",
    "<p>Subscribe to our newsletter is an example of the imperative mood in this sentence.</p>",
])
def test_cleanup_keeps_legitimate_prose_and_ambiguous_short_labels(raw: str) -> None:
    expected = " ".join(" ".join(fragment(raw).itertext()).split())
    actual = " ".join(" ".join(fragment(clean_to_xhtml(raw)).itertext()).split())
    assert actual == expected


def test_plain_trailing_ui_cluster_requires_corroboration() -> None:
    result = clean_to_xhtml("<p>The article ends here.</p>" + "".join(
        f"<p>{label}</p>" for label in ["Share", "Details", "Last Updated", "Location", "General", "Events"]
    ))
    assert result == "<p>The article ends here.</p>"


def test_text_figure_and_quote_keep_their_semantic_caption() -> None:
    raw = '<figure><blockquote><p>A useful quotation.</p></blockquote><figcaption><cite>Its author</cite></figcaption></figure>'
    assert clean_to_xhtml(raw) == raw


def test_sanitizer_removes_active_html_and_resolves_only_safe_links() -> None:
    raw = '''<p onclick="steal()" style="background:url(https://tracker.test)">Safe &amp; readable
<script>steal()</script><iframe src="https://evil.test">frame</iframe><form>form</form>
<svg><script>svg-script</script></svg><span hidden="">hidden</span>
<span aria-hidden="true">invisible</span><a role="button" href="/share">Share</a>
<a href="javascript:alert(1)">JS label</a><a href="data:text/html,bad">Data label</a>
<a href="java&#10;script:alert(1)">Obfuscated label</a><a href="https://user:pass@example.test">Credentials label</a>
<a href="/doc?a=1&amp;b=2" target="_blank">Docs</a><a href="#part">Original section</a>
<img src="https://tracker.test/pixel" alt="not article text"/>Tail<br/>Next</p>'''
    result = clean_to_xhtml(raw, "https://example.test/story")
    root = fragment(result)
    assert [n.get("href") for n in root.findall(".//a")] == [
        "https://example.test/doc?a=1&b=2", "https://example.test/story#part"]
    assert "JS label" in result and "Obfuscated label" in result
    assert "Tail<br/>Next" in result
    for residue in ("steal", "frame", "form", "hidden", "invisible", "tracker", "javascript", "user:pass", "onclick", "style="):
        assert residue not in result


def test_malformed_html_and_preformatted_symbols_remain_valid_xml() -> None:
    root = fragment(clean_to_xhtml('<p>One &amp; two<p>Next &nbsp;<em>emphasis</em>\x00<pre><code>if a &lt; b:\n    x = "&amp;"<br/>    done()</code></pre>'))
    assert len(root.findall("p")) == 2
    assert root.find("pre/code").text == 'if a < b:\n    x = "&"\n    done()'
    ordered = fragment(clean_to_xhtml('<ol start="3" reversed><li value="5">Step</li></ol>'))
    assert ordered.find("ol").attrib == {"start": "3", "reversed": "reversed"}
    assert ordered.find("ol/li").get("value") == "5"
    assert "example" == "".join(fragment(clean_to_xhtml('e<strong>x</strong>am<em>p</em>le')).itertext())
    assert fragment(clean_to_xhtml('<p>Before &#xfffe; after</p>')).find("p").text == "Before  after"


def test_linked_extraction_preserves_structure_without_detached_media() -> None:
    result = article_to_xhtml((FIXTURES / "structured-article.html").read_bytes(), "https://example.test/story")
    root = fragment(result)
    for path in (".//h3", ".//h4", ".//em", ".//strong", ".//a", ".//p/code", ".//blockquote/p", ".//ol/li"):
        assert root.find(path) is not None, (path, result)
    assert root.find(".//pre/code").text == 'if x < 2:\n    print("ok")\n\nprint("done")'
    assert root.find(".//blockquote/pre/code").text == 'line one\n  line two'
    assert not root.findall(".//pre/pre") and not root.findall(".//p/pre")
    assert "This caption" not in result and "Navigation" not in result


def test_linked_fetch_keeps_feed_precedence_and_falls_back_on_failure(tmp_path, monkeypatch) -> None:
    calls = []
    def response(request):
        calls.append(request.url.path)
        if request.url.path == "/bad":
            return httpx.Response(200, content=b"<p>Too short</p>")
        metadata = b'<meta property="og:image" content="https://example.test/metadata.jpg"><meta property="og:image:alt" content="A metadata photograph">'
        return httpx.Response(200, content=metadata + (FIXTURES / "structured-article.html").read_bytes())
    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(response), **kwargs))
    full = sample_item()
    brief = replace(full, key="b" * 64, has_full_feed_content=False, canonical_url="https://example.test/story")
    bad = replace(brief, key="c" * 64, canonical_url="https://example.test/bad")
    explicit_image = ArticleImage('https://example.test/feed.jpg', 'Feed photograph', 'Feed credit')
    explicit = replace(brief, key="d" * 64, canonical_url="https://example.test/explicit", image=explicit_image)
    feeds = {"source": FeedConfig("source", "Source", "https://example.test/feed", extract_linked_pages=True)}
    items, failures = asyncio.run(extract_linked_pages((full, brief, bad, explicit), feeds, _publication(tmp_path)))
    assert items[0] == full and items[2] == bad
    assert "<pre><code>" in items[1].body_xhtml
    assert items[1].image.source_url == "https://example.test/metadata.jpg"
    assert items[3].image is explicit_image
    assert calls == ["/story", "/bad", "/explicit"] and failures == 1


def test_linked_fetch_extracts_medium_length_rss_teasers_without_clobbering_longer_text(tmp_path, monkeypatch) -> None:
    teaser_text = (
        "Kosovës do t'i duheshin më shumë se 100 vjet për të arritur mesataren e Bashkimit Evropian "
        "në arsim, nëse vazhdon me ritmin e pesë viteve të fundit. Kjo është një nga gjetjet kryesore "
        "të raportit të ri rajonal që analizon rezultatet e nxënësve dhe investimet në shkolla publike "
        "në të gjithë vendin gjatë dekadës së fundit."
    )
    assert len(teaser_text) > 280
    full_article_html = (
        "<html><body><article><h1>Arsimi në Kosovë</h1>"
        + "".join(
            f"<p>Paragrafi {i}: {teaser_text} Ekspertët propozojnë reforma konkrete në laboratorë dhe trajnim.</p>"
            for i in range(1, 6)
        )
        + "</article></body></html>"
    ).encode("utf-8")

    def response(request):
        if request.url.path == "/full":
            return httpx.Response(200, content=full_article_html)
        return httpx.Response(200, content=b"<html><body><article><p>Video clip caption only, shorter than teaser.</p></article></body></html>")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(response), **kwargs))
    base = sample_item()
    teaser_item = replace(
        base,
        key="e" * 64,
        has_full_feed_content=False,
        body_xhtml=f"<p>{teaser_text}</p>",
        canonical_url="https://example.test/full",
    )
    video_item = replace(
        teaser_item,
        key="f" * 64,
        canonical_url="https://example.test/video",
    )
    feeds = {"source": FeedConfig("source", "Source", "https://example.test/feed", extract_linked_pages=True)}
    items, failures = asyncio.run(extract_linked_pages((teaser_item, video_item), feeds, _publication(tmp_path)))
    assert "Paragrafi 5" in items[0].body_xhtml
    assert items[1].body_xhtml == video_item.body_xhtml
    assert failures == 1
