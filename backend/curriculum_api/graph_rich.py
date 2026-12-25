"""Microsoft Graph rich notifications. Only a verified event type and ID leave this module."""
from base64 import b64decode
from functools import lru_cache
import hmac
import json
import os
import threading
import time
from uuid import UUID

from cryptography import x509
from cryptography.hazmat.primitives import hashes, padding, serialization
from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.utils import timezone
from google.auth import jwt
import requests
from coach_api.graph_delivery import KeysUnavailable


PUBLISHER = '0bf30f3b-4a52-48df-9a82-234910c4a086'
_lock = threading.Lock()
_keys = {}


def _signers(tenant, kid):
    # Never follow a token-supplied authority, certificate URL or redirect.
    tenant = str(UUID(tenant))
    now = time.monotonic()
    with _lock:
        fetched, keys = _keys.get(tenant, (None, {}))
        if fetched is not None and now - fetched < (3600 if kid in keys else 60):
            return keys
        try:
            response = requests.get(f'https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys',
                                    timeout=(1, 2), allow_redirects=False)
            response.raise_for_status()
            keys = {k['kid']: x509.load_der_x509_certificate(b64decode(k['x5c'][0], validate=True))
                    .public_bytes(serialization.Encoding.PEM)
                    for k in response.json()['keys'] if k.get('kty') == 'RSA' and k.get('use') == 'sig'}
            if not keys:
                raise ValueError
        except (requests.RequestException, KeyError, ValueError, TypeError, AttributeError, IndexError):
            raise KeysUnavailable from None
        _keys[tenant] = (now, keys)
        return keys


def verified(tokens, tenant, audience):
    if not audience or not isinstance(tokens, list) or not 1 <= len(tokens) <= 10:
        return False
    try:
        for token in tokens:
            if not isinstance(token, str) or not token.isascii() or len(token) > 16384:
                return False
            header = jwt.decode_header(token)
            kid = header.get('kid')
            if header.get('alg') != 'RS256' or not isinstance(kid, str) or not kid:
                return False
            claims = jwt.decode(token, certs=_signers(tenant, kid), audience=audience)
            issuer, caller = {
                '1.0': (f'https://sts.windows.net/{tenant}/', 'appid'),
                '2.0': (f'https://login.microsoftonline.com/{tenant}/v2.0', 'azp'),
            }[claims['ver']]
            if (claims['iss'] != issuer or claims['tid'] != tenant or claims[caller] != PUBLISHER
                    or not claims['nbf'] <= time.time() < claims['exp']):
                return False
    except (TypeError, AttributeError, KeyError, ValueError, OverflowError, IndexError):
        return False
    return True


@lru_cache(maxsize=4)
def _certificate(identifier):
    # Keep the previous key available during rollover until old deliveries expire.
    try:
        pair = json.loads(os.environ['LMS_GRAPH_CERTIFICATES'])[identifier]
        der = b64decode(pair['certificate'], validate=True)
        cert = x509.load_der_x509_certificate(der)
        key = serialization.load_pem_private_key(pair['private_key'].encode(), password=None)
        if (not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048
                or cert.public_key() != key.public_key()):
            raise ValueError
        return cert, key, pair['certificate']
    except (TypeError, KeyError, AttributeError, ValueError):
        raise KeysUnavailable from None


def subscription_certificate(until):
    identifier = os.environ.get('LMS_GRAPH_CERTIFICATE_ID')
    if not identifier or len(identifier) > 128:
        raise KeysUnavailable
    cert, _, public = _certificate(identifier)
    if cert.not_valid_before_utc > timezone.now() or cert.not_valid_after_utc <= until:
        raise KeysUnavailable
    return {'encryptionCertificateId': identifier, 'encryptionCertificate': public}


def call_event(content):
    if not isinstance(content, dict) or not isinstance(content.get('encryptionCertificateId'), str):
        return None
    _, key, _ = _certificate(content['encryptionCertificateId'])
    try:
        # Graph's wire format specifies RSA-OAEP/SHA-1 and AES-CBC with this IV.
        secret = key.decrypt(b64decode(content['dataKey'], validate=True), rsa_padding.OAEP(
            mgf=rsa_padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None))
        data = b64decode(content['data'], validate=True)
        signature = b64decode(content['dataSignature'], validate=True)
        if len(secret) != 32 or not hmac.compare_digest(hmac.digest(secret, data, 'sha256'), signature):
            return None
        decrypt = Cipher(algorithms.AES(secret), modes.CBC(secret[:16])).decryptor()
        unpad = padding.PKCS7(128).unpadder()
        event = json.loads(unpad.update(decrypt.update(data) + decrypt.finalize()) + unpad.finalize())
        kind, key_id = event['eventType'], event['id']
        if kind in ('callStarted', 'callEnded', 'rosterUpdated') and isinstance(key_id, str) and key_id:
            return kind, key_id
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    return None
