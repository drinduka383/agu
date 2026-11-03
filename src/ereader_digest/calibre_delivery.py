"""Optional handoff of approved EPUBs to an existing local Calibre-Web library."""
import argparse
import hashlib
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
from .delivery import publish


def import_edition(epub, library, profile, day, calibredb='calibredb'):
    binary = shutil.which(calibredb)
    if binary is None:
        raise FileNotFoundError('optional calibredb executable is required for this destination')
    library = Path(library).resolve()
    if not (library / 'metadata.db').is_file():
        raise ValueError('configure an existing dedicated Calibre library first')
    # Serialize agu imports; never guess whether a leftover lock is safe to remove.
    lock = library / '.agu-import.lock'
    with lock.open('x'):
        pass
    try:
        with tempfile.TemporaryDirectory(prefix='agu-calibre-') as temporary:
            approved = publish(epub, temporary, profile, day)
            identity = hashlib.sha256((profile + ':' + approved.stem).encode()).hexdigest()
            def command(*args):
                return subprocess.run([binary, *args, '--with-library', str(library)],
                                      check=True, capture_output=True, text=True, timeout=120).stdout.strip()
            query = f'identifiers:"=agu:{identity}"'
            def lookup():
                rows = json.loads(command('list', '--for-machine', '--fields', 'id', '--search', query))
                if len(rows) > 1:
                    raise ValueError('ambiguous agu identifier in destination library')
                return int(rows[0]['id']) if rows else None
            found = lookup()
            if found is not None:
                return found
            command('add', '--duplicates', '--identifier', 'agu:' + identity,
                    '--title', f'agu {profile} {day} {identity[:12]}',
                    '--authors', 'agu', str(approved))
            found = lookup()
            if found is None:
                raise ValueError('Calibre did not confirm a unique imported edition')
            return int(found)
    finally:
        lock.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--epub', type=Path, required=True)
    parser.add_argument('--library', type=Path, required=True)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--date', required=True)
    parser.add_argument('--calibredb', default='calibredb')
    a = parser.parse_args()
    print(import_edition(a.epub, a.library, a.profile, a.date, a.calibredb))


if __name__ == '__main__':
    main()
