from dataclasses import replace
from datetime import UTC, date, datetime
import zipfile

from ereader_digest.kaagu.composition import navigation_title, render_story_xhtml
from ereader_digest.epub import build_epub
from ereader_digest.models import (
    Edition, Item, PresentationOption, PublicationConfig, Story, StoryContentBlock,
)


def _story(text: str) -> Story:
    captured_at = datetime(2026, 10, 9, tzinfo=UTC)
    item = Item(
        key="fixture:1", source_id="fixture", source_name="Fixture", source_priority=0,
        source_item_id="1", canonical_url="https://example.test/paper", title="Robotics research",
        author=None, published_at=captured_at, first_seen_at=captured_at, body_xhtml="",
    )
    return Story(
        id="fixture:story", title="Robotics research", source_items=(item,), topics=(), locations=(),
        scope="global", public_importance=1, confidence=2,
        options=(PresentationOption("standard", 60),),
        content_blocks=(StoryContentBlock("summary", text),),
    )


def test_simple_latex_formats_and_math_render_without_mutating_source_text():
    text = (
        r"The authors call it \emph{autonomous video-to-simulation} and name "
        r"\textbf{Video2World}. They report $(v_x, v_y, \omega_{yaw})$, "
        r"an isotope $^{229}$Th, and $8.5\%$."
    )
    story = _story(text)

    rendered = render_story_xhtml(story)

    assert story.content_blocks[0].text == text
    assert "<em>autonomous video-to-simulation</em>" in rendered
    assert "<strong>Video2World</strong>" in rendered
    assert "v<sub>x</sub>" in rendered and "v<sub>y</sub>" in rendered
    assert "ω<sub>yaw</sub>" in rendered
    assert "<sup>229</sup>Th" in rendered
    assert "8.5%" in rendered
    assert r"\emph{autonomous video-to-simulation}" not in rendered


def test_unsupported_latex_is_preserved_in_a_safe_visible_fallback():
    text = r"The supplied expression is $\frac{x_1}{y_1}$ and \unknown{notation}."

    rendered = render_story_xhtml(_story(text))

    assert r'<code class="math-fallback">$\frac{x_1}{y_1}$</code>' in rendered
    assert r"\unknown{notation}" in rendered


def test_currency_values_in_prose_keep_their_dollar_signs():
    rendered = render_story_xhtml(_story(
        "The two configurations cost $2,599 for the base model and $5,900 for the larger model."
    ))

    assert "$2,599" in rendered and "$5,900" in rendered


def test_latex_escaped_percent_in_prose_renders_as_percent_without_mutating_source():
    text = r"Task success rose from below 5\% to over 15\%."
    story = _story(text)

    rendered = render_story_xhtml(story)

    assert "below 5% to over 15%" in rendered
    assert r"\%" not in rendered
    assert story.content_blocks[0].text == text


def test_navigation_labels_shorten_only_at_words_and_avoid_dangling_connectors():
    title = (
        "Influence of constraint mechanism on kinematics, contact mechanics, and "
        "polyethylene wear in dual-axis rotating hinge and ball-and-socket knee prostheses"
    )

    label = navigation_title(title)

    assert label is not None
    assert len(label) <= 56
    assert label.endswith("…")
    prefix = label[:-1]
    assert title.startswith(prefix)
    assert title[len(prefix)].isspace() or title[len(prefix)] in ",;:"
    assert prefix.split()[-1].casefold() not in {"a", "an", "and", "for", "of", "the", "to", "with"}


def test_navigation_label_never_slices_a_single_long_word():
    first_word = "UnusuallyLongTechnicalIdentifierWithoutWordBoundaries" * 2

    assert navigation_title(first_word + " explanatory context") == first_word + "…"


def test_epub_uses_year_only_publication_label_without_inventing_january_first(tmp_path):
    captured_at = datetime(2026, 10, 9, tzinfo=UTC)
    item = replace(_story("A useful research finding.").source_items[0],
                   publication_date_display="2026")
    edition = Edition(
        id="fixture:edition", profile_name="fixture", generated_at=captured_at,
        publication_date=date(2026, 10, 9), target_reading_minutes=11,
        items=(item,), reading_time_seconds=60,
    )
    publication = PublicationConfig(
        "Ka’agu", "en", "UTC", 24, 100, tmp_path, tmp_path / "unused.sqlite3", 1,
        5, 30, 10_000_000,
    )
    output = tmp_path / "date.epub"

    build_epub(edition, publication, output)

    with zipfile.ZipFile(output) as archive:
        section = archive.read("EPUB/section-001-fixture.xhtml").decode()
    assert "Fixture · 2026 · ~1 min" in section
    assert "1 January 2026" not in section


def test_epub_keeps_precomputed_toc_label_and_authoritative_article_title(tmp_path):
    captured_at = datetime(2026, 10, 9, tzinfo=UTC)
    title = "A concise article headline"
    label = "UnusuallyLongTechnicalIdentifierWithoutWordBoundaries" * 2 + "…"
    item = replace(_story("A useful research finding.").source_items[0],
                   title=title, navigation_title=label)
    edition = Edition(
        id="fixture:edition", profile_name="fixture", generated_at=captured_at,
        publication_date=date(2026, 10, 9), target_reading_minutes=11,
        items=(item,), reading_time_seconds=60,
    )
    publication = PublicationConfig(
        "Ka’agu", "en", "UTC", 24, 100, tmp_path, tmp_path / "unused.sqlite3", 1,
        5, 30, 10_000_000,
    )
    output = tmp_path / "navigation.epub"

    build_epub(edition, publication, output)

    with zipfile.ZipFile(output) as archive:
        navigation = archive.read("EPUB/nav.xhtml").decode()
        section = archive.read("EPUB/section-001-fixture.xhtml").decode()
    assert f">{label}</a>" in navigation
    assert f"<h2>{title}</h2>" in section
