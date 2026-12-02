"""Verify a dedicated Calibre-Web test user's real Kobo sync acquisition.

The URL file contains the generated /kobo/<credential> base URL; never print it.
This test invokes sync, which changes Calibre-Web's per-user sync state.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import urllib.request
from urllib.parse import urlsplit
import zipfile


def verify(base, source, allow_http=False):
    origin = urlsplit(base)
    if origin.scheme != 'https' and not (allow_http and origin.scheme == 'http'):
        raise ValueError('HTTPS required unless --allow-http explicitly permits private-network HTTP')
    if not origin.hostname or origin.username or origin.password or origin.query or origin.fragment:
        raise ValueError('invalid Kobo endpoint URL')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    client = urllib.request.build_opener(NoRedirect)
    with client.open(base.rstrip('/') + '/v1/library/sync', timeout=20) as response:
        data = json.loads(response.read(2_000_001))
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    for row in data:
        entry = row.get('NewEntitlement') or row.get('ChangedEntitlement')
        if not entry:
            continue
        for link in entry['BookMetadata']['DownloadUrls']:
            target = urlsplit(link['Url'])
            if (target.scheme, target.netloc) != (origin.scheme, origin.netloc):
                raise ValueError('acquisition URL has unexpected origin')
            with client.open(link['Url'], timeout=20) as response:
                book = response.read(50_000_001)
            if len(book) > 50_000_000:
                raise ValueError('download exceeds limit')
            if hashlib.sha256(book).hexdigest() == expected:
                with zipfile.ZipFile(io.BytesIO(book)) as archive:
                    if archive.testzip() is not None:
                        raise ValueError('download has ZIP corruption')
                return expected
    raise ValueError('expected EPUB was not advertised with matching acquisition bytes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url-file', type=Path, required=True)
    parser.add_argument('--epub', type=Path, required=True)
    parser.add_argument('--allow-http', action='store_true')
    args = parser.parse_args()
    try:
        digest = verify(args.url_file.read_text(encoding='utf-8').strip(), args.epub, args.allow_http)
    except Exception:
        # HTTP exceptions contain the secret URL; keep failures private.
        raise SystemExit('Kobo acquisition proof failed; inspect the private server configuration/logs') from None
    print('Verified real Kobo sync acquisition SHA-256:', digest)


if __name__ == '__main__':
    main()
