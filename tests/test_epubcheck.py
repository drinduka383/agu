import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ereader_digest.epub import build_epub
from test_epub import _publication, sample_edition


def test_generated_issue_passes_epubcheck(tmp_path: Path) -> None:
    jar = os.environ.get("EPUBCHECK_JAR")
    executable = shutil.which("epubcheck")
    if jar:
        command = ["java", "-jar", jar]
    elif executable:
        command = [executable]
    else:
        pytest.skip("set EPUBCHECK_JAR or install epubcheck")
    issue = build_epub(
        sample_edition(),
        _publication(tmp_path),
        tmp_path / "checked.epub",
    )
    result = subprocess.run([*command, str(issue)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
