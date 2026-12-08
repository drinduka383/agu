from datetime import UTC, datetime, timedelta

from ereader_digest.extract import clean_to_xhtml, estimate_reading_minutes
from ereader_digest.feeds import item_key, normalize_url

NOW = datetime(2026, 9, 4, 6, tzinfo=UTC)


def test_identity_is_stable_and_canonical_urls_dedupe_across_sources() -> None:
    url = normalize_url("HTTPS://Example.COM:443/story?id=1#comments")
    assert url == "https://example.com/story?id=1"
    assert normalize_url("https://www.sixthtone.com/news/101/Speaking Like a Sailor") == (
        "https://www.sixthtone.com/news/101/Speaking%20Like%20a%20Sailor"
    )
    assert item_key("a", None, url, "Ignored", NOW) == item_key(
        "b", None, url, "Also ignored", NOW - timedelta(days=1)
    )


def test_invalid_article_urls_are_rejected() -> None:
    for url in ("javascript:alert(1)", "https:///missing-host", "ftp://example.test/file"):
        try:
            normalize_url(url)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted unsafe article URL: {url}")


def test_feed_html_is_reduced_to_safe_readable_xhtml() -> None:
    result = clean_to_xhtml("<p>Hello &amp; welcome.</p><script>steal()</script><p>Next.</p>")
    assert result == "<p>Hello &amp; welcome.</p>\n<p>Next.</p>"
    assert "script" not in result and "steal" not in result
    assert estimate_reading_minutes("<p>" + "word " * 221 + "</p>") == 2
