import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dataclasses import replace
from datetime import UTC, datetime
from ereader_digest.epub import build_epub
from ereader_digest.models import Edition, Item
from test_epub import _publication, image_edition, quality_edition, sample_edition


def multilingual_edition() -> Edition:
    now = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)
    return Edition(
        "urn:test:epubcheck-multilang",
        "multilang",
        now,
        now.date(),
        10,
        (
            Item(
                key="en-1", source_id="en", source_name="English", source_priority=1,
                source_item_id="en-1", canonical_url="https://example.test/en",
                title="Robotics benchmark", author=None, published_at=now, first_seen_at=now,
                body_xhtml="<p>An English robotics article.</p>", section="World", language="en",
            ),
            Item(
                key="sq-1", source_id="sq", source_name="Gazeta", source_priority=2,
                source_item_id="sq-1", canonical_url="https://example.test/sq",
                title="Robotikë në Prishtinë", author=None, published_at=now, first_seen_at=now,
                body_xhtml="<p>Një artikull kërkimor në gjuhën shqipe.</p>", section="Local", language="sq",
            ),
            Item(
                key="zh-1", source_id="zh", source_name="机器人前沿", source_priority=2,
                source_item_id="zh-1", canonical_url="https://example.test/zh",
                title="开源假肢控制框架", author=None, published_at=now, first_seen_at=now,
                body_xhtml="<p>研究团队发布了开源肌电信号控制框架。</p>", section="Tech", language="zh",
            ),
        ),
    )


@pytest.mark.parametrize(
    ("edition", "cover_style"),
    [
        (sample_edition(), None),
        (quality_edition(), None),
        (image_edition(), None),
        (multilingual_edition(), None),
        (multilingual_edition(), "aperture"),
    ],
    ids=["basic", "publication-quality", "embedded-images", "multilingual", "embedded-cover"],
)
def test_generated_issue_passes_epubcheck(tmp_path: Path, edition, cover_style) -> None:
    jar = os.environ.get("EPUBCHECK_JAR")
    executable = shutil.which("epubcheck")
    if jar:
        command = ["java", "-jar", jar]
    elif executable:
        command = [executable]
    else:
        pytest.skip("set EPUBCHECK_JAR or install epubcheck")
    issue = build_epub(
        edition,
        replace(_publication(tmp_path), cover_style=cover_style),
        tmp_path / "checked.epub",
    )
    result = subprocess.run([*command, str(issue)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
