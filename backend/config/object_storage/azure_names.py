"""Azure blob names in either backend: connection-string parts, the account in an account
URL, the S3 key that holds an Azure account/container/blob, and the (account, container,
blob) of a blob URL from one of our own accounts.
"""
from __future__ import annotations

import os
from urllib.parse import unquote, urlparse

from django.conf import settings


AZURE_HOST_SUFFIX = '.blob.core.windows.net'


def connection_string_parts(connection_string) -> dict:
    parts = {}
    for chunk in str(connection_string or '').split(';'):
        if '=' in chunk:
            key, value = chunk.split('=', 1)
            parts[key.strip()] = value.strip()
    return parts


def account_name_from_url(account_url) -> str:
    host = (urlparse(str(account_url or '')).hostname or '').lower()
    if not host.endswith(AZURE_HOST_SUFFIX) or host.count('.') != 4:
        raise ValueError('Expected an https://<account>.blob.core.windows.net account URL.')
    return host.split('.', 1)[0]


def object_key(account_name, container, blob_name) -> str:
    """The S3 key that holds Azure blob ``account/container/blob``."""
    account = str(account_name or '').strip().lower()
    container = str(container or '').strip()
    if not account or not container or not blob_name:
        raise ValueError('Account, container and blob name are all required.')
    return f'{account}/{container}/{blob_name}'


def _known_accounts() -> set:
    accounts = {
        getattr(settings, 'AZURE_STORAGE_ACCOUNT', ''),
        getattr(settings, 'AZURE_MATERIALS_STORAGE_ACCOUNT', ''),
    }
    accounts.add(connection_string_parts(os.environ.get('AZURE_STORAGE_CONNECTION_STRING', '')).get('AccountName', ''))
    return {str(a).strip().lower() for a in accounts if a}


def _parse_azure_blob_url(url):
    """``(account, container, blob)`` for an Azure blob URL of a known account."""
    parsed = urlparse(str(url or ''))
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not host.endswith(AZURE_HOST_SUFFIX) or host.count('.') != 4:
        return None
    account = host.split('.', 1)[0]
    if account not in _known_accounts():
        return None
    path = parsed.path.lstrip('/')
    if '/' not in path:
        return None
    container, encoded = path.split('/', 1)
    blob_name = unquote(encoded)
    return (account, container, blob_name) if container and blob_name else None
