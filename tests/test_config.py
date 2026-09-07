from pathlib import Path

import pytest

from ereader_digest.config import load_config


def test_example_config_has_three_safe_feeds() -> None:
    config = load_config(Path("config/example.toml"))
    assert config.publication.title == "agu morning edition"
    assert len(config.feeds) == 3
    assert config.publication.hours == 24
    assert all(feed.url.startswith("https://") for feed in config.feeds)
    assert not any(feed.extract_linked_pages for feed in config.feeds)


def test_duplicate_feed_ids_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.toml"
    path.write_text(
        """
[publication]
title = "Test"
[[feeds]]
id = "same"
name = "One"
url = "https://example.test/one"
[[feeds]]
id = "same"
name = "Two"
url = "https://example.test/two"
"""
    )
    with pytest.raises(ValueError, match="unique"):
        load_config(path)
