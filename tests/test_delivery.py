import base64
import hashlib
import io
from pathlib import Path
import threading
import urllib.request
import urllib.error
import zipfile
import xml.etree.ElementTree as ET
import pytest
from ereader_digest.delivery import publish, make_server, ATOM

PASSWORD = 'test-only-password-12345'

def test_real_delivery(tmp_path):
    source = Path('output/kaagu/2026-10-12/kaagu.epub')
    if not source.exists():
        pytest.skip('preserved local EPUB required for real-artifact integration')
    original = source.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    store = tmp_path / 'store'
    first = publish(source, store, 'reader', '2026-10-12')
    assert publish(source, store, 'reader', '2026-10-12') == first
    def start():
        server = make_server(store, 'reader', PASSWORD, port=0)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        return server, thread
    def get(server, path, auth=True):
        req = urllib.request.Request(f'http://127.0.0.1:{server.server_port}' + path)
        if auth:
            req.add_header('Authorization', 'Basic ' + base64.b64encode(('agu:' + PASSWORD).encode()).decode())
        return urllib.request.urlopen(req, timeout=5)
    server, thread = start()
    try:
        with get(server, '/') as response:
            assert b'javascript' not in response.read().lower()
        with get(server, '/opds.xml') as response:
            feed = ET.fromstring(response.read())
        entries = feed.findall(f'{{{ATOM}}}entry')
        assert len(entries) == 1
        link = entries[0].find(f'{{{ATOM}}}link').attrib['href']
        for _ in range(2):
            with get(server, link) as response:
                assert response.headers['Content-Type'] == 'application/epub+zip'
                data = response.read()
                assert hashlib.sha256(data).hexdigest() == digest
                assert zipfile.ZipFile(io.BytesIO(data)).testzip() is None
        for path, auth, status in [('/missing',True,404),('/books/../private',True,404),('/books/%2e%2e/private',True,404),('/',False,401)]:
            with pytest.raises(urllib.error.HTTPError) as error:
                get(server,path,auth)
            assert error.value.code == status
        second = publish(source, store, 'reader', '2026-10-13')
        with get(server, '/opds.xml') as response:
            entries = ET.fromstring(response.read()).findall(f'{{{ATOM}}}entry')
            assert len(entries) == 2
            assert '2026-10-13' in entries[0].find(f'{{{ATOM}}}title').text
        assert first.read_bytes() == original == second.read_bytes()
    finally:
        server.shutdown(); thread.join(); server.server_close()
    server, thread = start()
    try:
        with get(server, '/latest.epub') as response:
            assert response.read() == original
    finally:
        server.shutdown(); thread.join(); server.server_close()
    assert source.read_bytes() == original
    print('REAL EPUB SHA256', digest)


def test_policy(tmp_path):
    with pytest.raises(ValueError):
        make_server(tmp_path, 'reader', PASSWORD, host='0.0.0.0')
    with pytest.raises(ValueError):
        make_server(tmp_path, '../reader', PASSWORD)
    with pytest.raises(ValueError):
        publish(__file__, tmp_path, '../reader', '2026-01-01')


def test_empty_isolation_and_invalid_archive(tmp_path):
    server = make_server(tmp_path, 'empty', PASSWORD, port=0)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        def request(path):
            req = urllib.request.Request(f'http://127.0.0.1:{server.server_port}{path}')
            req.add_header('Authorization', 'Basic ' + base64.b64encode(('agu:' + PASSWORD).encode()).decode())
            return urllib.request.urlopen(req, timeout=5)
        with request('/opds.xml') as response:
            assert not ET.fromstring(response.read()).findall(f'{{{ATOM}}}entry')
        for path in ('/latest.epub', '/other/opds.xml', '/books/other.epub'):
            with pytest.raises(urllib.error.HTTPError) as error:
                request(path)
            assert error.value.code == 404
        bad = tmp_path / 'bad.epub'
        bad.write_bytes(b'not an epub')
        with pytest.raises(zipfile.BadZipFile):
            publish(bad, tmp_path, 'empty', '2026-10-12')
        assert not list((tmp_path / 'empty').iterdir())
    finally:
        server.shutdown(); thread.join(); server.server_close()
