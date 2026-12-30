"""The S3 bucket behind the Azure BlobServiceClient and ContainerClient APIs: containers
are key prefixes, and listing yields Azure-shaped blob items.
"""
from __future__ import annotations

from urllib.parse import quote

from config.object_storage.azure_names import AZURE_HOST_SUFFIX, object_key
from config.object_storage.s3_blob_client import S3BlobClient
from config.object_storage.s3_limits import DEFAULT_DOWNLOAD_CHUNK_BYTES
from config.object_storage.s3_session import _require_bucket, _translated, s3_client
from config.object_storage.s3_values import _Props


class S3BlobServiceClient:
    """Azure ``BlobServiceClient`` surface backed by one S3 bucket."""

    def __init__(self, account_name, *, connection_timeout=None, read_timeout=None,
                 retry_total=None, max_single_get_size=None, max_chunk_get_size=None, **_ignored):
        self.account_name = str(account_name or '').strip().lower()
        if not self.account_name:
            raise ValueError('An Azure storage account name is required to address objects in S3.')
        self.url = f'https://{self.account_name}{AZURE_HOST_SUFFIX}/'
        self._timeouts = (connection_timeout, read_timeout)
        self._retry_total = retry_total
        self._chunk_bytes = max_chunk_get_size or DEFAULT_DOWNLOAD_CHUNK_BYTES

    def _client(self, kwargs=None):
        kwargs = kwargs or {}
        return s3_client(
            connect_timeout=kwargs.get('connection_timeout', self._timeouts[0]),
            read_timeout=kwargs.get('read_timeout', self._timeouts[1]),
            retry_total=kwargs.get('retry_total', self._retry_total),
        )

    def get_blob_client(self, container, blob, snapshot=None, **_ignored):
        return S3BlobClient(self, _name(container), blob)

    def get_container_client(self, container):
        return S3ContainerClient(self, _name(container))

    def create_container(self, name, **kwargs):
        client = self.get_container_client(name)
        client.create_container(**kwargs)
        return client

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


def _name(value):
    return getattr(value, 'name', value)


class S3ContainerClient:
    def __init__(self, service, container):
        self._service = service
        self.account_name = service.account_name
        self.container_name = container
        self.url = f'{service.url}{quote(container, safe="")}'

    def _prefix(self):
        return object_key(self.account_name, self.container_name, 'x')[:-1]

    def get_blob_client(self, blob, **_ignored):
        return S3BlobClient(self._service, self.container_name, _name(blob))

    def exists(self, **kwargs) -> bool:
        with _translated():
            self._service._client(kwargs).head_bucket(Bucket=_require_bucket())
        return True

    def create_container(self, **_kwargs):
        """Containers are key prefixes in S3; nothing to create."""
        return {}

    def get_container_properties(self, **kwargs):
        self.exists(**kwargs)
        return _Props(name=self.container_name, public_access=None, metadata={},
                      last_modified=None, etag=None)

    def list_blobs(self, name_starts_with=None, include=None, **kwargs):
        include = {include} if isinstance(include, str) else set(include or ())
        prefix = self._prefix()
        client = self._service._client(kwargs)
        paginator = client.get_paginator('list_objects_v2')
        with _translated():
            for page in paginator.paginate(Bucket=_require_bucket(), Prefix=prefix + (name_starts_with or '')):
                for item in page.get('Contents', ()):
                    blob = _ListedBlob(self.get_blob_client(item['Key'][len(prefix):]), item)
                    if 'metadata' in include:
                        blob.metadata  # noqa: B018 - eager load requested by caller
                    yield blob

    def upload_blob(self, name, data, **kwargs):
        client = self.get_blob_client(name)
        client.upload_blob(data, **kwargs)
        return client

    def download_blob(self, blob, offset=None, length=None, **kwargs):
        return self.get_blob_client(blob).download_blob(offset=offset, length=length, **kwargs)

    def delete_blob(self, blob, delete_snapshots=None, **kwargs):
        return self.get_blob_client(blob).delete_blob(delete_snapshots=delete_snapshots, **kwargs)

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


class _ListedBlob(_Props):
    """Listing entry; content settings and metadata load on first access."""

    def __init__(self, blob_client, item):
        super().__init__(
            name=blob_client.blob_name, container=blob_client.container_name,
            size=int(item.get('Size') or 0), etag=item.get('ETag'),
            last_modified=item.get('LastModified'), creation_time=item.get('LastModified'),
            blob_type='BlockBlob', _client=blob_client,
        )

    def __getattr__(self, name):
        # Only called for attributes not yet set.
        if name in ('content_settings', 'metadata'):
            properties = self._client.get_blob_properties()
            self.content_settings = properties.content_settings
            self.metadata = properties.metadata
            return getattr(self, name)
        raise AttributeError(name)
