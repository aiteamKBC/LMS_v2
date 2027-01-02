"""Read one pinned Graph recording, without sharing tokens with download hosts."""
import json
import os
from pathlib import Path
import re
import tempfile
from time import monotonic
from urllib.parse import quote, urlsplit
from uuid import UUID

import requests

MAX_BYTES = 12 * 1024**3
MAX_SECONDS = 45 * 60
CHUNK = 256 * 1024


class GraphError(Exception):
    """The message is a fixed code suitable for the local job ledger."""


def _check(ok, code):
    if not ok:
        raise GraphError(code)


def _uuid(name):
    raw = os.environ.get('MICROSOFT_GRAPH_' + name, '')
    try:
        value = UUID(raw)
    except ValueError:
        raise GraphError('graph_credentials') from None
    _check(value.int and str(value) == raw.lower(), 'graph_credentials')
    return str(value)


def _deadline(end):
    left = end - monotonic()
    _check(left > 0, 'graph_timeout')
    return min(10, left), min(40, left)


def _json(response, end, code):
    with response:
        _check(response.status_code == 200, code)
        raw = bytearray()
        for part in response.iter_content(CHUNK):
            _deadline(end)
            _check(len(raw) + len(part) <= 1024**2, code)
            raw.extend(part)
        data = json.loads(raw)
        _check(isinstance(data, dict), code)
        return data


def _token(end):
    tenant = _uuid('TENANT_ID')
    app = _uuid('CLIENT_ID')
    secret = os.environ.get('MICROSOFT_GRAPH_CLIENT_SECRET', '')
    _check(secret.strip(), 'graph_credentials')
    with requests.Session() as auth:
        auth.trust_env = False
        r = auth.post(f'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token',
                      data={'client_id': app, 'client_secret': secret,
                            'grant_type': 'client_credentials',
                            'scope': 'https://graph.microsoft.com/.default'},
                      timeout=_deadline(end), stream=True, allow_redirects=False)
        token = _json(r, end, 'graph_auth').get('access_token')
    _check(isinstance(token, str) and re.fullmatch(r'[a-zA-Z0-9._~+/=-]+', token), 'graph_auth')
    return token


def _metadata(api, key, token, end):
    drive, item, version, size = key
    uri = 'https://graph.microsoft.com/v1.0/drives/{}/items/{}'.format(
        quote(drive, safe='!'), quote(item, safe='!'))
    r = api.get(uri, headers={'Authorization': 'Bearer ' + token,
                             'Cache-Control': 'no-cache', 'Pragma': 'no-cache'},
                allow_redirects=False, stream=True, timeout=_deadline(end))
    data = _json(r, end, 'graph_metadata')
    parent = data.get('parentReference')
    _check(isinstance(parent, dict) and parent.get('driveId') == drive
           and data.get('id') == item and type(data.get('size')) is int and data['size'] == size
           and isinstance(data.get('file'), dict) and 'deleted' not in data
           and version in (data.get('cTag'), data.get('eTag')), 'graph_revision_mismatch')
    return data.get('@microsoft.graph.downloadUrl')


def _checked_url(raw):
    _check(isinstance(raw, str) and 0 < len(raw) <= 32768
           and all(32 < ord(c) < 127 and c != chr(92) for c in raw), 'graph_download_host')
    parsed = urlsplit(raw)
    _check(parsed.scheme == 'https' and not parsed.fragment and parsed.path.startswith('/')
           and re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+'
                            r'(?:sharepoint\.com|files\.1drv\.com|onedrive\.live\.com)(?::443)?',
                            parsed.netloc.lower()), 'graph_download_host')
    return raw


def _copy(url, out, size, end):
    # A preauthenticated URL must never receive the app bearer, netrc or cookies.
    with requests.Session() as media:
        media.trust_env = False
        with media.get(url, headers={'Accept-Encoding': 'identity'}, stream=True,
                       allow_redirects=False, timeout=_deadline(end)) as response:
            _check(response.status_code == 200 and
                   response.headers.get('Content-Encoding', 'identity').lower() == 'identity'
                   and 'Content-Range' not in response.headers, 'graph_download')
            declared = response.headers.get('Content-Length')
            _check(declared is None or declared == str(size), 'graph_size')
            count = 0
            for part in response.iter_content(CHUNK):
                _deadline(end)
                count += len(part)
                _check(count <= size, 'graph_size')
                _check(out.write(part) == len(part), 'graph_write')
            _check(count == size, 'graph_size')


def _fetch(source, dest):
    end = monotonic() + MAX_SECONDS
    _check(isinstance(source, dict), 'graph_source')
    key = tuple(source.get(k) for k in ('drive', 'item', 'version', 'size'))
    drive, item, version, size = key
    _check(all(isinstance(v, str) and re.fullmatch(r'[A-Za-z0-9_!$=.-]{1,512}', v)
               and v not in ('.', '..') for v in (drive, item))
           and isinstance(version, str) and 0 < len(version.strip()) <= 1024
           and type(size) is int and 0 < size <= MAX_BYTES, 'graph_source')
    _check(not os.path.lexists(dest), 'graph_destination_exists')
    token = _token(end)
    with requests.Session() as api:
        api.trust_env = False
        url = _checked_url(_metadata(api, key, token, end))
        # Atomically expose only verified bytes. The private temporary directory
        # is on the same filesystem. Hard-link creation fails if dest now exists.
        with tempfile.TemporaryDirectory(prefix='.qh-', dir=dest.parent) as directory:
            part = Path(directory) / 'original.part'
            with part.open('xb') as out:
                _copy(url, out, size, end)
                out.flush()
                os.fsync(out.fileno())
            _check(part.stat().st_size == size, 'graph_size')
            _metadata(api, key, token, end)
            _deadline(end)
            os.link(part, dest)


def fetch(source: dict, dest: Path) -> None:
    """Create a new destination in a private, hard-link capable media directory."""
    try:
        _fetch(source, Path(dest))
    except GraphError:
        raise
    except FileExistsError:
        raise GraphError('graph_destination_exists') from None
    except requests.Timeout:
        raise GraphError('graph_timeout') from None
    except requests.RequestException:
        raise GraphError('graph_transport') from None
    except OSError:
        raise GraphError('graph_filesystem') from None
    except Exception:
        raise GraphError('graph_invalid_response') from None
