"""Object storage backend switch: Azure Blob Storage (default) or Amazon S3.

``STORAGE_BACKEND`` selects where object bytes live:

* ``azure`` (default) - every call goes to the real Azure SDK, unchanged.
* ``s3`` - the same Azure-shaped client API is served from one S3 bucket.

The application keeps speaking the Azure vocabulary in S3 mode. Stored database
values such as ``https://<account>.blob.core.windows.net/<container>/<blob>``
stay valid because each (account, container, blob) triple maps to the S3 key
``<account>/<container>/<blob>`` in ``AWS_S3_STORAGE_BUCKET``. The account names
(``AZURE_STORAGE_ACCOUNT`` / ``AZURE_MATERIALS_STORAGE_ACCOUNT``) therefore remain
required in S3 mode as key namespaces, but no Azure key is needed.

S3 credentials come only from the default AWS credential chain (the ECS task
role in production). Nothing here accepts or stores AWS access keys.

Failures in S3 mode are raised as the ``azure.core.exceptions`` types callers
already catch (``ResourceNotFoundError``, ``ResourceExistsError``,
``HttpResponseError``, ``ServiceRequestError``, ``ServiceResponseError``).

Behaviour notes for S3 mode:

* Containers are key prefixes. ``create_container`` is a no-op and a container
  "exists" when the bucket is reachable.
* A missing object reports ``ContainerNotFound`` (instead of ``BlobNotFound``)
  when no object at all exists under its container prefix, matching the Azure
  distinction some audit fallbacks rely on.
* Copies are synchronous, so ``properties.copy.status`` is always ``success``.
* ``overwrite=False`` is enforced by S3 conditional writes (``If-None-Match``).

The code now lives in ``config/object_storage/``: backend_choice (which backend,
the bucket, whether an account is configured), azure_names (Azure names and the
S3 keys that hold them), s3_limits (size and time limits), s3_session (the cached
S3 client and error translation), s3_values (small value types and readers),
s3_blob_client (one object), s3_service (service and container clients) and
service_factory (``BlobServiceClient`` and presigned read URLs). This module
re-exports every name, so imports and ``mock.patch`` targets on
``config.blob_storage`` keep working: a write here is forwarded to the moved
modules that hold the same object.
"""
from __future__ import annotations

import io  # noqa: F401 - compatibility exports
import os  # noqa: F401 - compatibility exports
import threading  # noqa: F401 - compatibility exports
import urllib.error  # noqa: F401 - compatibility exports
import urllib.request  # noqa: F401 - compatibility exports
from contextlib import contextmanager  # noqa: F401 - compatibility exports
from urllib.parse import quote, unquote, urlparse  # noqa: F401 - compatibility exports

from azure.core.exceptions import (  # noqa: F401 - compatibility exports
    ClientAuthenticationError,
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)
from azure.storage.blob import ContentSettings  # noqa: F401 - compatibility exports
from django.conf import settings  # noqa: F401 - compatibility exports

from config.object_storage.backend_choice import (  # noqa: F401 - compatibility exports
    s3_bucket,
    s3_enabled,
    storage_backend,
    storage_configured,
)
from config.object_storage.azure_names import (  # noqa: F401 - compatibility exports
    AZURE_HOST_SUFFIX,
    _known_accounts,
    _parse_azure_blob_url,
    account_name_from_url,
    connection_string_parts,
    object_key,
)
from config.object_storage.s3_limits import (  # noqa: F401 - compatibility exports
    COPY_OBJECT_MAX_BYTES,
    DEFAULT_DOWNLOAD_CHUNK_BYTES,
    MULTIPART_PART_BYTES,
    PRESIGN_MAX_SECONDS,
    SINGLE_PUT_MAX_BYTES,
)
from config.object_storage.s3_session import (  # noqa: F401 - compatibility exports
    _azure_error,
    _clients,
    _clients_lock,
    _require_bucket,
    _translated,
    s3_client,
)
from config.object_storage.s3_values import (  # noqa: F401 - compatibility exports
    _IterReader,
    _LimitedReader,
    _Props,
    _as_reader,
    _blob_properties,
    _content_settings_from,
    _put_args,
    _read_exactly,
)
from config.object_storage.s3_blob_client import (  # noqa: F401 - compatibility exports
    S3BlobClient,
    S3BlobDownloader,
)
from config.object_storage.s3_service import (  # noqa: F401 - compatibility exports
    S3BlobServiceClient,
    S3ContainerClient,
    _ListedBlob,
    _name,
)
from config.object_storage.service_factory import (  # noqa: F401 - compatibility exports
    BlobServiceClient,
    presigned_read_url,
)

__all__ = [
    'BlobServiceClient', 'ContentSettings', 'S3BlobServiceClient',
    'account_name_from_url', 'connection_string_parts',
    'object_key', 'presigned_read_url', 's3_bucket', 's3_client', 's3_enabled',
    'storage_backend', 'storage_configured',
]

from config.object_storage.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__)
