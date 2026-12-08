from pathlib import Path
import runpy
import subprocess

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_check_requires_epubcheck_and_propagates_validation_failure(monkeypatch):
    check = runpy.run_path(str(SCRIPTS / "check.py"))
    monkeypatch.delenv("EPUBCHECK_JAR", raising=False)
    monkeypatch.setattr(check["shutil"], "which", lambda name: None)
    with pytest.raises(ValueError, match="silently skip"):
        check["main"]()
    monkeypatch.setattr(check["shutil"], "which", lambda name: "/bin/epubcheck")

    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "pytest")

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        check["main"]()
