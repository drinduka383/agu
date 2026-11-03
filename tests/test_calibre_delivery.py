"""Optional real Calibre integration; no substitute executable or mocked imports."""
import hashlib
import os
from pathlib import Path
import subprocess
import pytest
from ereader_digest.calibre_delivery import import_edition


def test_missing_optional_cli(tmp_path):
    with pytest.raises(FileNotFoundError):
        import_edition(tmp_path / 'missing.epub', tmp_path, 'reader', '2026-10-12', str(tmp_path / 'absent-calibredb'))


def test_real_calibre_import(tmp_path):
    binary = os.environ.get('AGU_TEST_CALIBREDB')
    source = Path('output/kaagu/2026-10-12/kaagu.epub')
    if not binary or not source.exists():
        pytest.skip('set AGU_TEST_CALIBREDB and provide preserved EPUB for real integration')
    library = tmp_path / 'library'
    subprocess.run([binary, 'list', '--with-library', str(library)], check=True, capture_output=True)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    first = import_edition(source, library, 'reader', '2026-10-12', binary)
    assert import_edition(source, library, 'reader', '2026-10-12', binary) == first
    second = import_edition(source, library, 'reader', '2026-10-13', binary)
    assert second != first
    # Same source may belong to another profile, with separate issue identity.
    assert import_edition(source, library, 'other', '2026-10-12', binary) not in (first, second)
    books = list(library.rglob('*.epub'))
    assert len(books) == 3
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == before for p in books)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    lock = library / '.agu-import.lock'
    lock.touch()
    with pytest.raises(FileExistsError):
        import_edition(source, library, 'reader', '2026-10-12', binary)
