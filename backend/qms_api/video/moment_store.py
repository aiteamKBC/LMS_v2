"""Opt-in Azure development store for bounded New Era moments only."""
from hashlib import sha256
import os
import re
from threading import Lock
from urllib.parse import parse_qs, urlencode

from azure.core import MatchConditions
from azure.core.credentials import AzureSasCredential
from azure.core.exceptions import AzureError, ResourceExistsError, ResourceNotFoundError
from azure.storage.blob import ContainerClient, ContentSettings

from .clip_encoder import MAX_OUTPUT
from .core import Blocked, require


_locks = tuple(Lock() for _ in range(64))


def enabled():
    return os.getenv('QH_MOMENT_STORE') == 'azure-dev'


def _container():
    # Never inherit the LMS storage account or create a container implicitly.
    account = os.getenv('QH_MOMENT_DEV_ACCOUNT', '')
    name = os.getenv('QH_MOMENT_DEV_CONTAINER', '')
    token = os.getenv('QH_MOMENT_DEV_SAS', '').lstrip('?')
    scope = parse_qs(token)
    require(enabled() and re.fullmatch('[a-z0-9]{3,24}', account)
            and re.fullmatch('[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', name)
            and scope.get('ss') == ['b'] and scope.get('srt') == ['co']
            and scope.get('sp') == ['rc'] and scope.get('spr') == ['https']
            and scope.get('sig'), 'clip_storage_unavailable', 503)
    return ContainerClient(f'https://{account}.blob.core.windows.net', name,
                           credential=AzureSasCredential(token), retry_total=1,
                           connection_timeout=8, read_timeout=35, logging_enable=False)


def _read(blob, link):
    props = blob.get_blob_properties()
    require(0 < props.size <= MAX_OUTPUT and (props.metadata or {}).get('link') == link
            and props.content_settings.content_type == 'video/mp4', 'integrity_failed')
    data = blob.download_blob(offset=0, length=props.size, etag=props.etag,
                              match_condition=MatchConditions.IfNotModified).readall()
    require(len(data) == props.size and sha256(data).hexdigest() == props.metadata.get('sha256'),
            'integrity_failed')
    return data


def retrieve(key, quote, identity, create=None):
    """Only the protected POST supplies create. A saved link can never trigger a cut."""
    link = '/coach_api/qms/hub/video/saved-moment/?' + urlencode(
        {'key': key, 'quote': quote, 'clip': identity})
    try:
        # Coalesce local requests. Conditional creation handles competing processes.
        with _locks[int(identity[:2], 16) % len(_locks)], _container() as container:
            props = container.get_container_properties()
            require(props.public_access is None and (props.metadata or {}).get('qh_purpose') == 'positive-moments-dev',
                    'clip_storage_unavailable', 503)
            blob = container.get_blob_client(f'new-era/v1/{identity}.mp4')
            try:
                return _read(blob, link), link
            except ResourceNotFoundError as exc:
                if exc.error_code != 'BlobNotFound':
                    raise
                require(create is not None, 'missing', 404)
            data = create()
            require(0 < len(data) <= MAX_OUTPUT, 'invalid_media')
            try:
                blob.upload_blob(data, overwrite=False,
                                 metadata={'link': link, 'sha256': sha256(data).hexdigest()},
                                 content_settings=ContentSettings(content_type='video/mp4',
                                                                  cache_control='private, no-store'))
            except ResourceExistsError:
                return _read(blob, link), link
            return data, link
    except (AzureError, ValueError) as exc:
        raise Blocked('clip_storage_unavailable', 503) from exc
