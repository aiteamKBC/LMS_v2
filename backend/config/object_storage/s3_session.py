"""The cached, thread-safe boto3 S3 client, the configured bucket, and the translation of
botocore failures into the azure.core exception types callers already catch.
"""
from __future__ import annotations

import threading
from azure.core.exceptions import (
    ClientAuthenticationError,
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)
from contextlib import contextmanager

from config.object_storage.backend_choice import s3_bucket
from django.conf import settings


_clients = {}
_clients_lock = threading.Lock()


def s3_client(*, connect_timeout=None, read_timeout=None, retry_total=None):
    """A cached, thread-safe boto3 S3 client using the default credential chain."""
    key = (
        getattr(settings, 'AWS_S3_STORAGE_REGION', '') or 'eu-west-2',
        getattr(settings, 'AWS_S3_STORAGE_ENDPOINT_URL', '') or None,
        connect_timeout, read_timeout, retry_total,
    )
    client = _clients.get(key)
    if client is not None:
        return client
    with _clients_lock:
        client = _clients.get(key)
        if client is None:
            import boto3
            from botocore.config import Config

            options = {
                'signature_version': 's3v4',
                's3': {'addressing_style': 'virtual'},
                'max_pool_connections': 32,
            }
            if connect_timeout is not None:
                options['connect_timeout'] = connect_timeout
            if read_timeout is not None:
                options['read_timeout'] = read_timeout
            if retry_total is not None:
                options['retries'] = {'mode': 'standard', 'total_max_attempts': int(retry_total) + 1}
            else:
                options['retries'] = {'mode': 'standard'}
            client = boto3.client('s3', region_name=key[0], endpoint_url=key[1], config=Config(**options))
            _clients[key] = client
    return client


def _require_bucket() -> str:
    bucket = s3_bucket()
    if not bucket:
        raise ServiceRequestError(message='AWS_S3_STORAGE_BUCKET is not configured.')
    return bucket


def _azure_error(exc):
    """Translate a botocore failure into the azure.core type callers catch."""
    from botocore.exceptions import (
        ClientError, ConnectTimeoutError, EndpointConnectionError, NoCredentialsError,
        ReadTimeoutError, ResponseStreamingError,
    )

    if isinstance(exc, ClientError):
        error = exc.response.get('Error') or {}
        code = str(error.get('Code') or '')
        status = (exc.response.get('ResponseMetadata') or {}).get('HTTPStatusCode')
        if status == 404 or code in ('NoSuchKey', 'NotFound', '404', 'NoSuchBucket'):
            azure_code = 'ContainerNotFound' if code == 'NoSuchBucket' else 'BlobNotFound'
            result = ResourceNotFoundError(message=f'The specified object does not exist.\nErrorCode:{azure_code}')
        elif status == 412 or code in ('PreconditionFailed', 'ConditionalRequestConflict'):
            azure_code = 'BlobAlreadyExists'
            result = ResourceExistsError(message=f'The specified blob already exists.\nErrorCode:{azure_code}')
        elif status == 403 or code in ('AccessDenied', 'InvalidAccessKeyId', 'SignatureDoesNotMatch', 'ExpiredToken'):
            azure_code = 'AuthorizationFailure'
            result = ClientAuthenticationError(message=f'S3 refused the request ({code or status}).\nErrorCode:{azure_code}')
        else:
            azure_code = code or 'S3Error'
            result = HttpResponseError(message=f'S3 request failed ({code or status}).\nErrorCode:{azure_code}')
        result.status_code = status
        result.error_code = azure_code
        return result
    if isinstance(exc, NoCredentialsError):
        return ClientAuthenticationError(message='No AWS credentials are available for S3.')
    if isinstance(exc, (ReadTimeoutError, ResponseStreamingError)):
        return ServiceResponseError(message=f'S3 response failed ({type(exc).__name__}).')
    if isinstance(exc, (ConnectTimeoutError, EndpointConnectionError)):
        return ServiceRequestError(message=f'S3 is unreachable ({type(exc).__name__}).')
    return ServiceRequestError(message=f'S3 request failed ({type(exc).__name__}).')


@contextmanager
def _translated():
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        yield
    except (ClientError, BotoCoreError) as exc:
        raise _azure_error(exc) from exc
