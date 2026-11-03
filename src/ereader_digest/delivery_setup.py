"""Saved self-hosted delivery setup for an existing agu reader profile."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib
import urllib.request
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .calibre_delivery import import_edition
from .config import load_reader_profile
from .delivery import SLUG

FIELDS = {'schema', 'reader_id', 'reader_profile', 'library', 'calibredb',
          'kobo_url_file', 'allow_lan_http'}
RECEIVE_FIELDS = {'receive_mode', 'ready_by', 'timezone'}
RECEIVE_MODES = ('sync', 'on-wake', 'before-morning')


def _receive_preferences(receive_mode='sync', ready_by=None, timezone=None):
    if not isinstance(receive_mode, str) or receive_mode not in RECEIVE_MODES:
        raise ValueError('choose sync, on-wake or before-morning')
    preferences = {'receive_mode': receive_mode}
    if receive_mode == 'before-morning':
        if not isinstance(ready_by, str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', ready_by):
            raise ValueError('before-morning requires a ready-by time in HH:MM format')
        if not isinstance(timezone, str) or not timezone:
            raise ValueError('before-morning requires an IANA timezone')
        try:
            ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError('timezone is unknown or timezone data is not installed') from None
        preferences.update(ready_by=ready_by, timezone=timezone)
    elif ready_by is not None or timezone is not None:
        raise ValueError('ready-by and timezone apply only to before-morning')
    return preferences


def _private_create(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as output:
        output.write(text)
        output.flush()
        os.fsync(output.fileno())


def _endpoint(path, allow_lan_http):
    with Path(path).open(encoding='utf-8') as source:
        base = source.read(4097).strip().rstrip('/')
    parts = urlsplit(base)
    if (len(base) > 4096 or any(char.isspace() for char in base) or parts.scheme not in {'http', 'https'} or not parts.hostname
            or parts.username or parts.password or parts.query or parts.fragment
            or not re.fullmatch(r'/kobo/[a-f0-9]{32}', parts.path)):
        raise ValueError('invalid Calibre-Web Kobo URL file')
    if parts.port is not None and parts.port == 0:
        raise ValueError('invalid server port')
    if parts.scheme == 'http':
        try:
            host = ipaddress.ip_address(parts.hostname)
        except ValueError:
            raise ValueError('HTTP needs a private IP address; use HTTPS for host names') from None
        if not host.is_loopback and not (allow_lan_http and host.is_private and not host.is_unspecified):
            raise ValueError('private LAN HTTP requires explicit --allow-lan-http; use HTTPS remotely')
    return base


def _binding(settings):
    return {key: settings[key] for key in ('reader_id', 'reader_profile')}


def _validate_binding(settings):
    marker = Path(settings['library']) / '.agu-reader.json'
    try:
        actual = json.loads(marker.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise ValueError('delivery library has no valid reader binding') from None
    if actual != _binding(settings):
        raise ValueError('delivery library binding does not match this reader')


def setup(output, reader_profile, reader_id, library, kobo_url_file, calibredb='calibredb', allow_lan_http=False,
          receive_mode='sync', ready_by=None, timezone=None):
    preferences = _receive_preferences(receive_mode, ready_by, timezone)
    binary = shutil.which(calibredb)
    if binary is None:
        raise FileNotFoundError('install optional Calibre CLI for native Kobo sync')
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError('delivery settings already exist; they were not replaced')
    profile = Path(reader_profile).resolve()
    load_reader_profile(profile)
    if not SLUG.fullmatch(reader_id):
        raise ValueError('reader ID must use lowercase letters, numbers and hyphens')
    library = Path(library).resolve()
    url_file = Path(kobo_url_file).resolve()
    if url_file.exists():
        _endpoint(url_file, allow_lan_http)
    settings = dict(schema=1, reader_id=reader_id, reader_profile=str(profile),
                    library=str(library), calibredb=str(Path(binary).resolve()),
                    kobo_url_file=str(url_file), allow_lan_http=allow_lan_http)
    settings.update(preferences)
    marker = library / '.agu-reader.json'
    if library.exists():
        if not marker.is_file():
            raise ValueError('existing library belongs to an unconfigured destination; choose a new library path')
        _validate_binding(settings)
        if not (library / 'metadata.db').is_file():
            raise ValueError('delivery library database is missing')
    else:
        library.mkdir(mode=0o700, parents=True)
        # Calibre owns its database format; never create or edit metadata.db ourselves.
        subprocess.run([binary, 'list', '--with-library', str(library)],
                       check=True, capture_output=True, timeout=120)
        _private_create(marker, json.dumps(_binding(settings)) + '\n')
    text = '\n'.join(f'{key} = {json.dumps(value, ensure_ascii=False)}' for key, value in settings.items()) + '\n'
    _private_create(output, text)
    return settings


def load_settings(path):
    path = Path(path)
    with path.open('rb') as source:
        settings = tomllib.load(source)
    if (not FIELDS <= set(settings) or set(settings) - FIELDS - RECEIVE_FIELDS
            or type(settings['schema']) is not int or settings['schema'] != 1
            or type(settings['allow_lan_http']) is not bool
            or any(not isinstance(settings[key], str) or not settings[key] for key in FIELDS - {'schema', 'allow_lan_http'})
            or not SLUG.fullmatch(settings['reader_id'])):
        raise ValueError('unsupported or invalid delivery settings')
    settings.update(_receive_preferences(**{key: settings[key] for key in RECEIVE_FIELDS if key in settings}))
    for key in ('reader_profile', 'library', 'calibredb', 'kobo_url_file'):
        value = Path(settings[key])
        settings[key] = str((path.parent / value).resolve())
    load_reader_profile(settings['reader_profile'])
    _validate_binding(settings)
    return settings


def set_mode(config, receive_mode, ready_by=None, timezone=None):
    """Save a preference atomically; installing/activating a receiver is separate."""
    preferences = _receive_preferences(receive_mode, ready_by, timezone)
    settings = load_settings(config)
    for key in RECEIVE_FIELDS:
        settings.pop(key, None)
    settings.update(preferences)
    config = Path(config)
    fd, temporary = tempfile.mkstemp(prefix='.' + config.name + '.', dir=config.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            output.write('\n'.join(f'{key} = {json.dumps(value, ensure_ascii=False)}'
                                   for key, value in settings.items()) + '\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, config)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return settings


def publish_configured(config, epub, day):
    settings = load_settings(config)
    return import_edition(epub, settings['library'], settings['reader_id'], day, settings['calibredb'])


def check_connection(config):
    settings = load_settings(config)
    base = _endpoint(settings['kobo_url_file'], settings['allow_lan_http'])
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    try:
        client = urllib.request.build_opener(NoRedirect)
        with client.open(base + '/v1/initialization', timeout=10) as response:
            body = response.read(2_000_001)
        if len(body) > 2_000_000:
            raise ValueError('oversized initialization response')
        resources = json.loads(body)['Resources']
        if resources['library_sync'] != base + '/v1/library/sync':
            raise ValueError('incorrect sync resource')
    except Exception:
        # HTTP exceptions include the credential-bearing URL.
        raise ValueError('Kobo server initialization failed; check address, credentials and Kobo sync dependencies privately') from None
    return settings['reader_id']


def prepare_kobo(config, output):
    settings = load_settings(config)
    base = _endpoint(settings['kobo_url_file'], settings['allow_lan_http'])
    parts = urlsplit(base)
    if parts.hostname == 'localhost':
        raise ValueError('Kobo needs the server LAN address, not localhost')
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        address = None
    if address is not None and address.is_loopback:
        raise ValueError('Kobo needs the server LAN address, not loopback')
    check_connection(config)
    text = ('# Private credential: do not share or commit this file.\n'
            '# Merge these keys into the existing section; do not replace the entire Kobo configuration.\n'
            '# Back up the original configuration first. Device changes require your approval.\n'
            '[OneStoreServices]\napi_endpoint=' + base + '\nimage_host=' + parts.scheme + '://' + parts.netloc + '\n')
    _private_create(output, text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('setup', help='bind an existing reader profile to a dedicated Kobo sync library')
    create.add_argument('--output', type=Path, required=True)
    create.add_argument('--reader-profile', type=Path, required=True)
    create.add_argument('--reader-id', required=True)
    create.add_argument('--library', type=Path, required=True)
    create.add_argument('--kobo-url-file', type=Path, required=True)
    create.add_argument('--calibredb', default='calibredb')
    create.add_argument('--allow-lan-http', action='store_true')
    modes = commands.add_parser('set-mode', help='save delivery preference; does not install or activate a receiver')
    modes.add_argument('--config', type=Path, required=True)
    for command in (create, modes):
        command.add_argument('--receive-mode', choices=RECEIVE_MODES, default='sync',
                             required=command is modes)
        command.add_argument('--ready-by', help='local HH:MM time; only for before-morning')
        command.add_argument('--timezone', help='IANA zone, e.g. Europe/Brussels; only for before-morning')
    for name in ('publish', 'check', 'prepare-kobo'):
        command = commands.add_parser(name)
        command.add_argument('--config', type=Path, required=True)
        if name == 'publish':
            command.add_argument('--epub', type=Path, required=True)
            command.add_argument('--date', dest='day', required=True)
        elif name == 'prepare-kobo':
            command.add_argument('--output', type=Path, required=True)
    args = vars(parser.parse_args())
    command = args.pop('command')
    try:
        if command == 'setup':
            setup(**args)
            print('Saved reader delivery setup. Run check after configuring Calibre-Web with this library.')
            print('Delivery preference saved; device reception is not activated by this command.')
        elif command == 'set-mode':
            settings = set_mode(**args)
            print(f'Saved delivery preference: {settings["receive_mode"]}. Device reception is not activated by this command.')
        elif command == 'publish':
            book = publish_configured(**args)
            print(f'Imported into local delivery library (book {book}). Server/library pairing and device receipt are unverified.')
        elif command == 'check':
            check_connection(**args)
            print('Kobo server initialization passed; no book sync was consumed and no device was changed.')
        else:
            prepare_kobo(**args)
            print('Saved private Kobo settings for review. No device configuration was changed.')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        parser.exit(1, 'Delivery operation failed. Check local settings and optional dependencies; credentials were not displayed.\n')


if __name__ == '__main__':
    main()
