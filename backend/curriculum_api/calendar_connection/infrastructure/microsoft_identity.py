"""Redeem a Microsoft authorization code and verify the signed identity it returns before
any calendar access is kept.
"""
import base64
import json
import time

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from curriculum_api.calendar_connection.domain.connection_rules import (
    ACCESS_TTL,
    AUTHORITY,
    CalendarConnectionError,
    SCOPES,
    _oauth_error,
)
from curriculum_api.teams_imported_participants import GUID, text
from login.security import tokens_equal


def _decode64(value):
    return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))


def _verified_id_claims(token, cfg, nonce, client):
    """Verify the tenant-issued OIDC identity; no unverified JWT claim is trusted."""
    try:
        if not isinstance(token, str) or len(token) > 32768:
            raise ValueError()
        header_part, payload_part, signature_part = token.split('.')
        header, claims = json.loads(_decode64(header_part)), json.loads(_decode64(payload_part))
        if not isinstance(header, dict) or not isinstance(claims, dict) or header.get('alg') != 'RS256' or header.get('crit'):
            raise ValueError()
        response = client.get(f'{AUTHORITY}/{cfg["tenant"]}/discovery/v2.0/keys')
        response.raise_for_status()
        keys = response.json().get('keys', [])
        matches = [key for key in keys if isinstance(key, dict) and key.get('kid') == header.get('kid')
                   and key.get('kty') == 'RSA' and key.get('use', 'sig') == 'sig'
                   and key.get('alg', 'RS256') == 'RS256']
        if len(matches) != 1 or not header.get('kid'):
            raise ValueError()
        key = matches[0]
        public = rsa.RSAPublicNumbers(int.from_bytes(_decode64(key['e']), 'big'),
                                     int.from_bytes(_decode64(key['n']), 'big')).public_key()
        public.verify(_decode64(signature_part), f'{header_part}.{payload_part}'.encode(),
                      padding.PKCS1v15(), hashes.SHA256())
        now = time.time()
        if (claims.get('aud') != cfg['client_id'] or
                text(claims.get('tid')).lower() != cfg['tenant'] or
                claims.get('iss') != f'{AUTHORITY}/{cfg["tenant"]}/v2.0' or
                not tokens_equal(text(claims.get('nonce')), nonce) or
                not GUID.fullmatch(text(claims.get('oid'))) or
                float(claims.get('exp', 0)) <= now + 60 or
                float(claims.get('nbf', 0)) > now + 120 or
                float(claims.get('iat', 0)) > now + 120):
            raise ValueError()
        return claims
    except (InvalidSignature, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise CalendarConnectionError('Microsoft account identity could not be verified. Reconnect the calendar.') from exc


def _exchange(code, cfg, pending):
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        response = client.post(f'{AUTHORITY}/{cfg["tenant"]}/oauth2/v2.0/token', data={
            'client_id': cfg['client_id'], 'client_secret': cfg['client_secret'],
            'redirect_uri': cfg['callback'], 'code': code, 'grant_type': 'authorization_code',
            'scope': pending['scope'], 'code_verifier': pending['verifier'],
        })
        if response.status_code != 200:
            try:
                details = response.json()
            except ValueError:
                details = {}
            raise _oauth_error(details, pending['calendarKind'])
        tokens = response.json()
        scopes = text(tokens.get('scope')).split()
        required = {'User.Read', SCOPES[pending['calendarKind']]}
        if not required.issubset(scopes) or tokens.get('token_type', '').lower() != 'bearer':
            raise CalendarConnectionError('Microsoft did not grant the requested calendar permission. No calendar was changed.')
        claims = _verified_id_claims(tokens.get('id_token'), cfg, pending['oidcNonce'], client)
        token = text(tokens.get('access_token'))
        if not token:
            raise CalendarConnectionError('Microsoft did not return calendar access.')
        response = client.get('https://graph.microsoft.com/v1.0/me?$select=id,displayName,mail,userPrincipalName',
                              headers={'Authorization': f'Bearer {token}'})
        response.raise_for_status()
        person = response.json()
        if text(person.get('id')).lower() != text(claims.get('oid')).lower():
            raise CalendarConnectionError('Microsoft returned an unexpected account identity.')
        ttl = min(ACCESS_TTL, int(tokens.get('expires_in', 0)) - 60, int(float(claims['exp']) - time.time()) - 60)
        if ttl <= 60:
            raise CalendarConnectionError('Microsoft calendar access expired. Reconnect the calendar.')
        access = {'accessToken': token, 'actorId': text(person['id']), 'scopes': sorted(required),
                  'calendarKind': pending['calendarKind'], 'expires': int(time.time()) + ttl,
                  'accountName': text(person.get('displayName')),
                  'accountEmail': text(person.get('mail') or person.get('userPrincipalName'))}
        if pending.get('organizationManaged'):
            refresh = tokens.get('refresh_token')
            if not isinstance(refresh, str) or not refresh:
                raise CalendarConnectionError('Microsoft did not return renewable calendar access. Reconnect the organization calendar.')
            access['refreshToken'] = refresh
            # The cached personal flow retains its 15-minute limit. The
            # institutional flow refreshes the actual token lifetime in SQL.
            access['expires'] = int(time.time()) + int(tokens.get('expires_in', 0)) - 60
        return access, ttl
