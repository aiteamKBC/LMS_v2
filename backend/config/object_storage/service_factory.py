"""The public entry points: a BlobServiceClient that returns the Azure SDK client or the S3
one according to STORAGE_BACKEND, and short-lived presigned S3 read URLs.
"""
from __future__ import annotations

from config.object_storage.azure_names import (
    account_name_from_url,
    connection_string_parts,
    object_key,
)
from config.object_storage.backend_choice import s3_enabled
from config.object_storage.s3_limits import PRESIGN_MAX_SECONDS
from config.object_storage.s3_service import S3BlobServiceClient
from config.object_storage.s3_session import _require_bucket, _translated, s3_client


class BlobServiceClient:
    """Drop-in for ``azure.storage.blob.BlobServiceClient`` honouring STORAGE_BACKEND."""

    def __new__(cls, account_url, credential=None, **kwargs):
        if s3_enabled():
            return S3BlobServiceClient(account_name_from_url(account_url), **kwargs)
        # Looked up per call so tests patching the SDK class keep working.
        from azure.storage.blob import BlobServiceClient as AzureBlobServiceClient
        return AzureBlobServiceClient(account_url, credential=credential, **kwargs)

    @staticmethod
    def from_connection_string(conn_str, credential=None, **kwargs):
        if s3_enabled():
            return S3BlobServiceClient(connection_string_parts(conn_str).get('AccountName'), **kwargs)
        from azure.storage.blob import BlobServiceClient as AzureBlobServiceClient
        return AzureBlobServiceClient.from_connection_string(conn_str, credential=credential, **kwargs)


def presigned_read_url(account_name, container, blob_name, *, ttl_minutes, content_disposition=None,
                       content_type=None) -> str:
    """Short-lived S3 GET URL with optional signed response headers."""
    params = {'Bucket': _require_bucket(), 'Key': object_key(account_name, container, blob_name)}
    if content_disposition:
        params['ResponseContentDisposition'] = content_disposition
    if content_type:
        params['ResponseContentType'] = content_type
    seconds = max(60, min(PRESIGN_MAX_SECONDS, int(round(float(ttl_minutes) * 60))))
    with _translated():
        return s3_client().generate_presigned_url('get_object', Params=params, ExpiresIn=seconds)
