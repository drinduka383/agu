import hashlib
from pathlib import Path
import runpy
import subprocess
from zipfile import ZipFile

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
bundle = runpy.run_path(str(SCRIPTS / "build_review_bundle.py"))


@pytest.fixture
def repository(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("review/\noutput/\n.env*\n*.sqlite3\n")
    (tmp_path / "README.md").write_text("agu\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname="agu"\n')
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/phase.md").write_text("Reviewed phase\n")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    return tmp_path


def test_handoff_tracks_files_but_excludes_local_state_and_verifies_hashes(repository):
    (repository / "docs/untracked.md").write_text("not selected")
    (repository / ".env").write_text("private")
    (repository / "docs/state.sqlite3").write_text("private")
    subprocess.run(["git", "add", "-f", "docs/state.sqlite3"], cwd=repository, check=True)
    output = bundle["build"](repository, "2a.1", [])
    with ZipFile(output) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {".gitignore", "README.md", "pyproject.toml", "docs/phase.md", "MANIFEST.sha256"}
        for line in archive.read("MANIFEST.sha256").decode().splitlines():
            digest, name = line.split("  ", 1)
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest
    assert output.with_suffix(".zip.sha256").read_text().split()[0] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert output.with_name(output.stem + "-contents.txt").is_file()


@pytest.mark.parametrize("phase", ["", "../private", "2/next", "UPPER", "x;echo bad"])
def test_invalid_phase_is_rejected(repository, phase):
    with pytest.raises(ValueError, match="PHASE"):
        bundle["build"](repository, phase, [])


def test_handoff_rejects_symlinks_and_requires_ignored_output(repository):
    (repository / "docs/phase.md").unlink()
    (repository / "docs/phase.md").symlink_to(repository / "README.md")
    with pytest.raises(ValueError, match="regular"):
        bundle["build"](repository, "test", [])
    (repository / ".gitignore").write_text("")
    with pytest.raises(ValueError, match="Git-ignored"):
        bundle["build"](repository, "test", [])


def test_secret_scan_does_not_leak_values_or_allow_real_credentials_in_tests(repository):
    token = b"ghp_" + b"a" * 36
    (repository / "docs/phase.md").write_bytes(token)
    with pytest.raises(ValueError) as error:
        bundle["build"](repository, "test", [])
    assert token.decode() not in str(error.value)
    bundle["scan"]("tests/test_extract.py", b"https://" + b"user:pass@example.test/article")
    with pytest.raises(ValueError, match="credential-bearing"):
        bundle["scan"]("tests/test_extract.py", b"https://" + b"real:credential@private.invalid/article")


def test_sample_epub_requires_explicit_opt_in_and_is_scanned(repository):
    (repository / "output").mkdir()
    sample = repository / "output/current.epub"
    with ZipFile(sample, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip")
        archive.writestr("body.xhtml", b"<p>Sample</p>")
    output = bundle["build"](repository, "sample", ["output/current.epub"])
    with ZipFile(output) as archive:
        assert archive.read("output/current.epub") == sample.read_bytes()
    with ZipFile(sample, "a") as archive:
        archive.writestr("private.txt", b"ghp_" + b"a" * 36)
    with pytest.raises(ValueError, match="possible secret"):
        bundle["build"](repository, "sample", ["output/current.epub"])
    with pytest.raises(ValueError, match="explicitly named"):
        bundle["build"](repository, "sample", ["../outside.epub"])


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
