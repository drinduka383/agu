from datetime import UTC, datetime, timedelta

from ereader_digest.feeds import item_key, normalize_url
from ereader_digest.extract import clean_to_xhtml, estimate_reading_minutes
from ereader_digest.models import Item
from ereader_digest.select import select_items


NOW = datetime(2026, 9, 4, 6, tzinfo=UTC)


def _item(key: str, source: str, priority: int, age: int, title: str = "Article") -> Item:
    return Item(
        key=key,
        source_id=source,
        source_name=source,
        source_priority=priority,
        source_item_id=None,
        canonical_url=f"https://example.test/{key}",
        title=title,
        author=None,
        published_at=NOW - timedelta(hours=age),
        first_seen_at=NOW,
        body_xhtml="<p>Body</p>",
    )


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


def test_selection_is_deterministic_bounded_and_prefers_priority() -> None:
    items = (
        _item("duplicate", "low", 1, 1),
        _item("duplicate", "high", 10, 2),
        _item("newer", "middle", 5, 1),
        _item("older", "high", 10, 30),
    )
    selected = select_items(items, NOW, hours=24, limit=2)
    assert [(item.key, item.source_id) for item in selected] == [
        ("duplicate", "high"),
        ("newer", "middle"),
    ]


def test_feed_html_is_reduced_to_safe_readable_xhtml() -> None:
    result = clean_to_xhtml("<p>Hello &amp; welcome.</p><script>steal()</script><p>Next.</p>")
    assert result == "<p>Hello &amp; welcome.</p>\n<p>Next.</p>"
    assert "script" not in result and "steal" not in result
    assert estimate_reading_minutes("<p>" + "word " * 221 + "</p>") == 2
