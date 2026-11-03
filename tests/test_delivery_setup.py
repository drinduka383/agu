"""One-time profile binding and repeatable native Kobo publication."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path
import pytest
from ereader_digest.delivery_setup import setup, load_settings, publish_configured

PROFILE = Path('config/alpha-prishtina.toml')


def test_setup_rejects_missing_cli_before_creating_state(tmp_path):
    with pytest.raises(FileNotFoundError):
        setup(tmp_path / 'delivery.toml', PROFILE, 'reader', tmp_path / 'library',
              tmp_path / 'url', str(tmp_path / 'absent'))
    assert not (tmp_path / 'delivery.toml').exists()
    assert not (tmp_path / 'library').exists()


def test_unknown_settings_rejected(tmp_path):
    path = tmp_path / 'delivery.toml'
    path.write_text('schema = 99\n')
    with pytest.raises(ValueError):
        load_settings(path)


def test_real_saved_setup_and_publication(tmp_path):
    binary = os.environ.get('AGU_TEST_CALIBREDB')
    source = Path('output/kaagu/2026-10-12/kaagu.epub')
    if not binary or not source.exists():
        pytest.skip('real optional Calibre CLI and preserved EPUB required')
    original = hashlib.sha256(source.read_bytes()).hexdigest()
    profile_before = PROFILE.read_bytes()
    url_file = tmp_path / 'url'
    settings = tmp_path / 'delivery.toml'
    library = tmp_path / 'library'
    setup(settings, PROFILE, 'reader', library, url_file, binary)
    assert not url_file.exists()  # Library setup must precede upstream token creation.
    if os.name != 'nt':
        assert library.stat().st_mode & 0o777 == 0o700
    loaded = load_settings(settings)
    assert loaded['reader_profile'] == str(PROFILE.resolve())
    first = publish_configured(settings, source, '2026-10-12')
    assert publish_configured(settings, source, '2026-10-12') == first
    run = subprocess.run([sys.executable, '-m', 'ereader_digest.delivery_setup', 'publish',
                          '--config', str(settings), '--epub', str(source), '--date', '2026-10-12'],
                         check=True, capture_output=True, text=True)
    assert 'Imported into local delivery library' in run.stdout
    assert 'a' * 32 not in run.stdout + run.stderr
    assert len(list(library.rglob('*.epub'))) == 1
    assert publish_configured(settings, source, '2026-10-13') != first
    assert PROFILE.read_bytes() == profile_before
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original
    assert 'a' * 32 not in settings.read_text()
    with pytest.raises(FileExistsError):
        setup(settings, PROFILE, 'reader', library, url_file, binary)
    with pytest.raises(ValueError, match='binding'):
        setup(tmp_path / 'other.toml', Path('config/alpha-mostar.toml'), 'other', library, url_file, binary)
    settings.write_text(settings.read_text().replace('reader_id = "reader"', 'reader_id = "other"'))
    with pytest.raises(ValueError, match='binding'):
        publish_configured(settings, source, '2026-10-12')


@pytest.mark.parametrize('endpoint,allowed', [
    ('http://127.0.0.1:8083/kobo/', True),
    ('http://192.168.1.20:8083/kobo/', False),
    ('http://8.8.8.8/kobo/', False),
    ('https://example.org/kobo/', True),
])
def test_endpoint_http_policy(tmp_path, endpoint, allowed):
    from ereader_digest.delivery_setup import _endpoint
    file = tmp_path / 'url'
    file.write_text(endpoint + 'a' * 32)
    if allowed:
        assert _endpoint(file, False) == file.read_text()
    else:
        with pytest.raises(ValueError):
            _endpoint(file, False)
    if '192.168.' in endpoint:
        assert _endpoint(file, True) == file.read_text()


def test_read_only_preflight_and_private_preparation(tmp_path, monkeypatch, capsys):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from ereader_digest.delivery_setup import check_connection, prepare_kobo, main
    token = 'b' * 32
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            requests.append(self.path)
            if self.path != '/kobo/' + token + '/v1/initialization':
                self.send_error(401)
                return
            base = 'http://127.0.0.1:' + str(self.server.server_port) + '/kobo/' + token
            data = json.dumps({'Resources': {'library_sync': base + '/v1/library/sync'}}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    profile = PROFILE.resolve()
    library = tmp_path / 'library'
    library.mkdir()
    (library / '.agu-reader.json').write_text(json.dumps({'reader_id':'reader','reader_profile':str(profile)}))
    url_file = tmp_path / 'url'
    url_file.write_text(f'http://127.0.0.1:{server.server_port}/kobo/{token}')
    settings = dict(schema=1, reader_id='reader', reader_profile=str(profile), library=str(library),
                    calibredb='/not-used', kobo_url_file=str(url_file), allow_lan_http=False)
    config = tmp_path / 'delivery.toml'
    config.write_text('\n'.join(f'{key} = {json.dumps(value)}' for key,value in settings.items()))
    try:
        assert check_connection(config) == 'reader'
        assert len(requests) == 1
        assert requests[0].endswith('/v1/initialization')
        with pytest.raises(ValueError, match='loopback'):
            prepare_kobo(config, tmp_path / 'candidate')
        assert not (tmp_path / 'candidate').exists()
        url_file.write_text(url_file.read_text().replace(token, 'c' * 32))
        monkeypatch.setattr('sys.argv', ['agu-delivery','check','--config',str(config)])
        with pytest.raises(SystemExit) as error:
            main()
        assert error.value.code == 1
        captured = capsys.readouterr()
        assert token not in captured.out + captured.err
        assert 'c' * 32 not in captured.out + captured.err
        url_file.write_text('https://example.org/kobo/' + token)
        monkeypatch.setattr('ereader_digest.delivery_setup.check_connection', lambda _: 'reader')
        prepare_kobo(config, tmp_path / 'candidate')
        assert 'api_endpoint=https://example.org/kobo/' + token in (tmp_path / 'candidate').read_text()
        if os.name != 'nt':
            assert (tmp_path / 'candidate').stat().st_mode & 0o777 == 0o600
        with pytest.raises(FileExistsError):
            prepare_kobo(config, tmp_path / 'candidate')
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.mark.parametrize('base', ['https://example.org/\nkobo/', 'https://example.org:0/kobo/', 'https://example.org:bad/kobo/'])
def test_malformed_endpoint_rejected(tmp_path, base):
    from ereader_digest.delivery_setup import _endpoint
    path = tmp_path / 'url'
    path.write_text(base + 'a' * 32)
    with pytest.raises(ValueError):
        _endpoint(path, False)


@pytest.fixture
def legacy_delivery_settings(tmp_path):
    import json
    profile = PROFILE.resolve()
    library = tmp_path / 'library'
    library.mkdir()
    (library / '.agu-reader.json').write_text(json.dumps({
        'reader_id': 'reader', 'reader_profile': str(profile)}))
    (tmp_path / 'url').write_text('https://example.org/kobo/' + 'd' * 32)
    values = dict(schema=1, reader_id='reader', reader_profile=str(profile),
                  library='library', calibredb=sys.executable,
                  kobo_url_file='url', allow_lan_http=False)
    path = tmp_path / 'delivery.toml'
    path.write_text('\n'.join(f'{key} = {json.dumps(value)}' for key, value in values.items()))
    return path


def test_delivery_mode_cli_preserves_binding_and_does_not_enable_automation(legacy_delivery_settings):
    config = legacy_delivery_settings
    profile_before = PROFILE.read_bytes()
    credential_before = (config.parent / 'url').read_bytes()
    binding_before = (config.parent / 'library/.agu-reader.json').read_bytes()
    assert load_settings(config)['receive_mode'] == 'sync'
    for args, expected in [
        (['--receive-mode', 'on-wake'], {'receive_mode': 'on-wake'}),
        (['--receive-mode', 'before-morning', '--ready-by', '07:00', '--timezone', 'Europe/Brussels'],
         {'receive_mode': 'before-morning', 'ready_by': '07:00', 'timezone': 'Europe/Brussels'}),
        (['--receive-mode', 'sync'], {'receive_mode': 'sync'}),
    ]:
        run = subprocess.run([sys.executable, '-m', 'ereader_digest.delivery_setup',
                              'set-mode', '--config', str(config), *args],
                             capture_output=True, text=True)
        assert run.returncode == 0, run.stderr
        assert 'not activated' in run.stdout
        assert 'd' * 32 not in run.stdout + run.stderr + config.read_text()
        settings = load_settings(config)
        assert {key: settings[key] for key in ('receive_mode', 'ready_by', 'timezone') if key in settings} == expected
        assert settings['library'] == str(config.parent / 'library')
        assert settings['kobo_url_file'] == str(config.parent / 'url')
        if os.name != 'nt':
            assert config.stat().st_mode & 0o777 == 0o600
    assert PROFILE.read_bytes() == profile_before
    assert (config.parent / 'url').read_bytes() == credential_before
    assert (config.parent / 'library/.agu-reader.json').read_bytes() == binding_before
    assert sorted(p.name for p in config.parent.iterdir()) == ['delivery.toml', 'library', 'url']


@pytest.mark.parametrize('values', [
    {'receive_mode': 'automatic'},
    {'receive_mode': ['sync']},
    {'receive_mode': 'before-morning'},
    {'receive_mode': 'before-morning', 'ready_by': '24:00', 'timezone': 'UTC'},
    {'receive_mode': 'before-morning', 'ready_by': '7:00', 'timezone': 'UTC'},
    {'receive_mode': 'before-morning', 'ready_by': '07:00', 'timezone': 'No/SuchZone'},
    {'receive_mode': 'before-morning', 'ready_by': '07:00', 'timezone': '../localtime'},
    {'receive_mode': 'before-morning', 'ready_by': 700, 'timezone': 'UTC'},
    {'receive_mode': 'on-wake', 'ready_by': '07:00', 'timezone': 'UTC'},
    {'receive_mode': 'sync', 'timezone': 'UTC'},
])
def test_invalid_delivery_mode_refuses_update_and_load(legacy_delivery_settings, values):
    from ereader_digest.delivery_setup import set_mode
    import json
    config = legacy_delivery_settings
    original = config.read_bytes()
    with pytest.raises(ValueError):
        set_mode(config, **values)
    assert config.read_bytes() == original
    config.write_text(original.decode() + '\n' + '\n'.join(
        f'{key} = {json.dumps(value)}' for key, value in values.items()))
    with pytest.raises(ValueError):
        load_settings(config)


def test_invalid_mode_rejected_before_setup_creates_library(tmp_path):
    with pytest.raises(ValueError):
        setup(tmp_path / 'delivery.toml', PROFILE, 'reader', tmp_path / 'library',
              tmp_path / 'url', sys.executable, receive_mode='before-morning')
    assert not (tmp_path / 'library').exists()
    assert not (tmp_path / 'delivery.toml').exists()


def test_mode_replace_failure_leaves_existing_settings_intact(legacy_delivery_settings, monkeypatch):
    from ereader_digest.delivery_setup import set_mode
    config = legacy_delivery_settings
    before = config.read_bytes()
    entries_before = sorted(p.name for p in config.parent.iterdir())
    def deny_replace(source, destination):
        raise PermissionError('settings file is locked')
    monkeypatch.setattr('ereader_digest.delivery_setup.os.replace', deny_replace)
    with pytest.raises(PermissionError):
        set_mode(config, 'on-wake')
    assert config.read_bytes() == before
    assert sorted(p.name for p in config.parent.iterdir()) == entries_before
