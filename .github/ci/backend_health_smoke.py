"""Verify Django/database readiness; a successful SPA page is not a pass."""
import argparse
from http.client import HTTPException
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_RESPONSE_BYTES = 8192


class HealthCheckError(Exception):
    pass


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HealthCheckError('Backend health unexpectedly redirected.')


def validate_response(status, content_type, body):
    if status != 200:
        raise HealthCheckError(f'Backend health returned HTTP {status}.')
    if content_type.split(';', 1)[0].strip().lower() != 'application/json':
        raise HealthCheckError('Backend health did not return JSON; an HTML page is not health evidence.')
    if len(body) > MAX_RESPONSE_BYTES:
        raise HealthCheckError('Backend health response exceeded its size limit.')
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError):
        raise HealthCheckError('Backend health returned invalid JSON.') from None
    if not isinstance(payload, dict) or payload.get('ok') is not True:
        raise HealthCheckError('Backend readiness was not confirmed.')
    database = payload.get('database')
    if not isinstance(database, dict) or database.get('ok') is not True or database.get('error') is not None:
        raise HealthCheckError('Backend database readiness was not confirmed.')


def check_backend_health(site_url, timeout=20):
    base = urlsplit(site_url)
    if (base.scheme not in {'https', 'http'} or not base.hostname
            or base.username is not None or base.password is not None or base.query or base.fragment):
        raise HealthCheckError('SITE_URL must be an HTTP(S) URL without credentials, query or fragment.')
    url = site_url.rstrip('/') + '/login_api/health/'
    request = Request(url, headers={'Accept': 'application/json', 'Cache-Control': 'no-cache, no-store'})
    try:
        with build_opener(NoRedirects()).open(request, timeout=timeout) as response:
            validate_response(response.status, response.headers.get('Content-Type', ''),
                              response.read(MAX_RESPONSE_BYTES + 1))
    except HTTPError as exc:
        raise HealthCheckError(f'Backend health returned HTTP {exc.code}.') from None
    except (URLError, OSError, HTTPException):
        raise HealthCheckError('Could not read the backend health endpoint.') from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('site_url')
    args = parser.parse_args()
    try:
        check_backend_health(args.site_url)
    except HealthCheckError as exc:
        # Never print the response, URL credentials, or a database exception.
        print(f'::error::{exc}')
        return 1
    print('Backend health: PASS (Django and database readiness).')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
