"""Independent immutable EPUB publication and private LAN acquisition."""
import argparse
import base64
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import shutil
import tempfile
import os
import zipfile
from datetime import date
from xml.etree import ElementTree as ET

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")
FILE = re.compile(r"(\d{4}-\d{2}-\d{2})-([0-9a-f]{64})\.epub\Z")
MAX_BYTES = 50_000_000
ATOM = 'http://www.w3.org/2005/Atom'


def publish(source, store, profile, day):
    if not SLUG.fullmatch(profile):
        raise ValueError('invalid profile slug')
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError('date must be YYYY-MM-DD')
    directory = Path(store) / profile
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, suffix='.tmp', delete=False) as out:
        temporary = Path(out.name)
        try:
            with Path(source).open('rb') as incoming:
                size = 0
                while chunk := incoming.read(65536):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError('EPUB exceeds 50 MB')
                    out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        with zipfile.ZipFile(temporary) as archive:
            if (len(archive.infolist()) > 10000 or
                sum(x.file_size for x in archive.infolist()) > 200_000_000 or
                archive.read('mimetype') != b'application/epub+zip' or archive.testzip()):
                raise ValueError('invalid EPUB archive')
            if 'META-INF/container.xml' not in archive.namelist():
                raise ValueError('missing EPUB container')
        digest = hashlib.sha256(temporary.read_bytes()).hexdigest()
        target = directory / f'{day}-{digest}.epub'
        # Hard link commits without overwriting an existing immutable edition.
        try:
            os.link(temporary, target)
        except FileExistsError:
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError('existing delivery copy is corrupt')
        return target
    finally:
        temporary.unlink(missing_ok=True)


def make_server(store, profile, password, host='127.0.0.1', port=8787, allow_lan_http=False):
    if not SLUG.fullmatch(profile) or len(password) < 16 or ':' in password:
        raise ValueError('use a valid profile and a password of at least 16 characters without colon')
    if host != '127.0.0.1' and not allow_lan_http:
        raise ValueError('LAN HTTP requires --allow-lan-http; credentials and content are unencrypted')
    directory = (Path(store) / profile).resolve()
    credential = 'Basic ' + base64.b64encode(('agu:' + password).encode()).decode()

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *args):
            pass  # Never log credentials, request paths or reading activity.

        def do_HEAD(self):
            self.respond(True)

        def do_GET(self):
            self.respond(False)

        def respond(self, head):
            if not hmac.compare_digest(self.headers.get('Authorization', '').encode('utf-8'), credential.encode('ascii')):
                self.send_response(401)
                self.send_header('WWW-Authenticate', 'Basic realm="agu"')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            candidates = []
            if directory.exists():
                with os.scandir(directory) as entries:
                    for index, entry in enumerate(entries):
                        if index >= 1000:
                            self.send_error(503, 'delivery store requires maintenance')
                            return
                        candidates.append(Path(entry.path))
            files = sorted((p for p in candidates
                            if FILE.fullmatch(p.name) and p.is_file() and not p.is_symlink()),
                           key=lambda p: p.name, reverse=True)[:100]
            path = self.path
            body = None
            download = None
            mime = 'text/html; charset=utf-8'
            if path == '/':
                links = ''.join(f'<li><a href="/books/{p.name}">{p.name[:10]}</a></li>' for p in files)
                body = ('<!doctype html><html><head><meta charset="utf-8"><title>agu</title></head>'
                        '<body><h1>agu newspaper</h1><p><a href="/latest.epub">Download latest newspaper</a></p>'
                        f'<ul>{links}</ul><p><a href="/opds.xml">OPDS catalog</a></p></body></html>').encode()
            elif path == '/opds.xml':
                ET.register_namespace('', ATOM)
                feed = ET.Element(f'{{{ATOM}}}feed')
                def element(parent, name, text):
                    ET.SubElement(parent, f'{{{ATOM}}}{name}').text = text
                element(feed, 'id', 'urn:agu:delivery:' + profile)
                element(feed, 'title', 'agu newspaper')
                element(feed, 'updated', (files[0].name[:10] if files else '1970-01-01') + 'T00:00:00Z')
                ET.SubElement(feed, f'{{{ATOM}}}link', rel='self', href='/opds.xml', type='application/atom+xml;profile=opds-catalog;kind=acquisition')
                for p in files:
                    entry = ET.SubElement(feed, f'{{{ATOM}}}entry')
                    element(entry, 'id', 'urn:agu:' + profile + ':' + p.stem)
                    element(entry, 'title', 'agu ' + p.name[:10])
                    element(entry, 'updated', p.name[:10] + 'T00:00:00Z')
                    author = ET.SubElement(entry, f'{{{ATOM}}}author')
                    element(author, 'name', 'agu')
                    ET.SubElement(entry, f'{{{ATOM}}}link', rel='http://opds-spec.org/acquisition', href='/books/' + p.name, type='application/epub+zip')
                body = ET.tostring(feed, encoding='utf-8', xml_declaration=True)
                mime = 'application/atom+xml;profile=opds-catalog;kind=acquisition'
            elif path == '/latest.epub' and files:
                download = files[0]
            elif path.startswith('/books/'):
                name = path[len('/books/'):]
                download = next((p for p in files if p.name == name), None)
            if download is not None:
                mime = 'application/epub+zip'
            elif body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(download.stat().st_size if download else len(body)))
            if download:
                self.send_header('Content-Disposition', f'attachment; filename="agu-{profile}-{download.name}"')
            self.end_headers()
            if not head:
                try:
                    if download:
                        with download.open('rb') as f:
                            shutil.copyfileobj(f, self.wfile, 65536)
                    else:
                        self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass
    return ThreadingHTTPServer((host, port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('publish', 'serve'):
        p = sub.add_parser(name)
        p.add_argument('--store', type=Path, required=True)
        p.add_argument('--profile', required=True)
        if name == 'publish':
            p.add_argument('--epub', type=Path, required=True)
            p.add_argument('--date', required=True)
        else:
            p.add_argument('--password-file', type=Path, required=True)
            p.add_argument('--host', default='127.0.0.1')
            p.add_argument('--port', type=int, default=8787)
            p.add_argument('--allow-lan-http', action='store_true')
    a = parser.parse_args()
    if a.command == 'publish':
        print(publish(a.epub, a.store, a.profile, a.date).name)
    else:
        password = a.password_file.read_text(encoding='utf-8').strip()
        server = make_server(a.store, a.profile, password, a.host, a.port, a.allow_lan_http)
        print(f'agu listening on {a.host}:{server.server_port}; credentials are never logged', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == '__main__':
    main()
