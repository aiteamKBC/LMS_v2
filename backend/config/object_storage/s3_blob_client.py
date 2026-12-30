"""One object in S3 behind the Azure BlobClient API: properties, download, single-PUT and
multipart upload, delete and copies, plus the Azure-shaped downloader.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from azure.core.exceptions import (
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
    ServiceRequestError,
    ServiceResponseError,
)
from azure.storage.blob import ContentSettings
from urllib.parse import quote, urlparse

from config.object_storage.azure_names import _parse_azure_blob_url, object_key
from config.object_storage.s3_limits import (
    COPY_OBJECT_MAX_BYTES,
    MULTIPART_PART_BYTES,
    SINGLE_PUT_MAX_BYTES,
)
from config.object_storage.s3_session import _require_bucket, _translated
from config.object_storage.s3_values import (
    _as_reader,
    _blob_properties,
    _content_settings_from,
    _put_args,
    _read_exactly,
)


class S3BlobClient:
    def __init__(self, service, container, blob_name):
        self._service = service
        self.account_name = service.account_name
        self.container_name = container
        self.blob_name = blob_name
        self.key = object_key(self.account_name, container, blob_name)
        self.url = f'{service.url}{quote(container, safe="")}/{quote(blob_name, safe="/~")}'

    def _client(self, kwargs=None):
        return self._service._client(kwargs)

    # -- reads ---------------------------------------------------------
    def exists(self, **kwargs) -> bool:
        try:
            self._head(kwargs)
        except ResourceNotFoundError:
            return False
        return True

    def _head(self, kwargs=None):
        with _translated():
            return self._client(kwargs).head_object(Bucket=_require_bucket(), Key=self.key)

    def _not_found(self, error):
        """Report ContainerNotFound when nothing at all lives under the prefix."""
        prefix = object_key(self.account_name, self.container_name, 'x')[:-1]
        try:
            with _translated():
                listing = self._client().list_objects_v2(Bucket=_require_bucket(), Prefix=prefix, MaxKeys=1)
        except Exception:  # The original not-found error is the meaningful one.
            return error
        if not listing.get('KeyCount'):
            result = ResourceNotFoundError(message='The specified container does not exist.\nErrorCode:ContainerNotFound')
            result.status_code = 404
            result.error_code = 'ContainerNotFound'
            return result
        return error

    def get_blob_properties(self, **kwargs):
        try:
            response = self._head(kwargs)
        except ResourceNotFoundError as error:
            raise self._not_found(error) from error
        return _blob_properties(self.container_name, self.blob_name, response)

    def download_blob(self, offset=None, length=None, *, encoding=None, **kwargs):
        try:
            return S3BlobDownloader(self, offset, length, encoding, kwargs)
        except ResourceNotFoundError as error:
            raise self._not_found(error) from error

    # -- writes --------------------------------------------------------
    def upload_blob(self, data, blob_type=None, length=None, metadata=None, *, overwrite=False,
                    content_settings=None, progress_hook=None, encoding='UTF-8', **kwargs):
        reader = _as_reader(data, length=length, encoding=encoding)
        args = _put_args(content_settings, metadata)
        if not overwrite:
            args['IfNoneMatch'] = '*'
        client = self._client(kwargs)
        bucket = _require_bucket()
        first = _read_exactly(reader, SINGLE_PUT_MAX_BYTES + 1)
        if len(first) <= SINGLE_PUT_MAX_BYTES:
            with _translated():
                response = client.put_object(Bucket=bucket, Key=self.key, Body=first, **args)
            if progress_hook:
                progress_hook(len(first), len(first))
            return {'etag': response.get('ETag'), 'last_modified': None}
        return self._multipart(client, bucket, reader, first, args, progress_hook, length)

    def _multipart(self, client, bucket, reader, first, args, progress_hook, total):
        conditional = {k: args.pop(k) for k in ('IfNoneMatch',) if k in args}
        with _translated():
            upload_id = client.create_multipart_upload(Bucket=bucket, Key=self.key, **args)['UploadId']
        try:
            parts, number, sent = [], 1, 0
            pending = first
            while pending:
                body, pending = pending[:MULTIPART_PART_BYTES], pending[MULTIPART_PART_BYTES:]
                if len(pending) < MULTIPART_PART_BYTES:
                    pending += _read_exactly(reader, MULTIPART_PART_BYTES * 2 - len(pending))
                with _translated():
                    etag = client.upload_part(Bucket=bucket, Key=self.key, UploadId=upload_id,
                                              PartNumber=number, Body=body)['ETag']
                parts.append({'ETag': etag, 'PartNumber': number})
                sent += len(body)
                number += 1
                if progress_hook:
                    progress_hook(sent, total)
            with _translated():
                response = client.complete_multipart_upload(
                    Bucket=bucket, Key=self.key, UploadId=upload_id,
                    MultipartUpload={'Parts': parts}, **conditional,
                )
        except BaseException:
            try:
                client.abort_multipart_upload(Bucket=bucket, Key=self.key, UploadId=upload_id)
            except Exception:  # Abort is best effort; the bucket lifecycle rule cleans up.
                pass
            raise
        return {'etag': response.get('ETag'), 'last_modified': None}

    def delete_blob(self, delete_snapshots=None, **kwargs):
        # S3 deletes are idempotent; Azure reports a missing blob, so check first.
        self.get_blob_properties(**kwargs)
        with _translated():
            self._client(kwargs).delete_object(Bucket=_require_bucket(), Key=self.key)

    def start_copy_from_url(self, source_url, metadata=None, **kwargs):
        source = _parse_azure_blob_url(source_url)
        if source is None:
            self.upload_blob_from_url(source_url, overwrite=True, **kwargs)
        else:
            self._copy_object(object_key(*source), overwrite=True, kwargs=kwargs)
        return {'copy_status': 'success', 'copy_id': None}

    def upload_blob_from_url(self, source_url, *, overwrite=False, content_settings=None, **kwargs):
        source = _parse_azure_blob_url(source_url)
        if source is not None:
            return self._copy_object(object_key(*source), overwrite=overwrite,
                                     content_settings=content_settings, kwargs=kwargs)
        parsed = urlparse(str(source_url or ''))
        if parsed.scheme != 'https' or not parsed.hostname:
            raise ValueError('Copy sources must be HTTPS URLs.')
        if not overwrite and self.exists():
            raise ResourceExistsError(message='The specified blob already exists.\nErrorCode:BlobAlreadyExists')
        timeout = kwargs.get('read_timeout') or kwargs.get('timeout') or 600
        try:
            # The URL may be pre-authenticated: never log it or put it in errors.
            response = urllib.request.urlopen(urllib.request.Request(str(source_url)), timeout=timeout)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            raise HttpResponseError(message=f'The copy source returned HTTP {status}.') from None
        except OSError as error:
            raise ServiceRequestError(message=f'The copy source could not be read ({type(error).__name__}).') from None
        with response:
            if content_settings is None:
                content_settings = ContentSettings(content_type=response.headers.get_content_type())
            try:
                return self.upload_blob(response, overwrite=overwrite, content_settings=content_settings,
                                        **{k: v for k, v in kwargs.items() if k in ('connection_timeout', 'read_timeout')})
            except OSError as error:
                raise ServiceResponseError(
                    message=f'The copy source stream failed ({type(error).__name__}).') from None

    def _copy_object(self, source_key, *, overwrite, content_settings=None, kwargs=None):
        bucket = _require_bucket()
        client = self._client(kwargs)
        with _translated():
            head = client.head_object(Bucket=bucket, Key=source_key)
        conditional = {} if overwrite else {'IfNoneMatch': '*'}
        if int(head.get('ContentLength') or 0) <= COPY_OBJECT_MAX_BYTES:
            args = {}
            if content_settings is not None:
                args = _put_args(content_settings, head.get('Metadata'))
                args['MetadataDirective'] = 'REPLACE'
            with _translated():
                response = client.copy_object(Bucket=bucket, Key=self.key,
                                              CopySource={'Bucket': bucket, 'Key': source_key},
                                              **args, **conditional)
            return {'etag': (response.get('CopyObjectResult') or {}).get('ETag'), 'copy_status': 'success'}
        if not overwrite and self.exists():
            raise ResourceExistsError(message='The specified blob already exists.\nErrorCode:BlobAlreadyExists')
        extra = _put_args(content_settings or _content_settings_from(head), head.get('Metadata'))
        with _translated():
            client.copy({'Bucket': bucket, 'Key': source_key}, bucket, self.key, ExtraArgs=extra)
        return {'etag': None, 'copy_status': 'success'}

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()


class S3BlobDownloader:
    """Azure ``StorageStreamDownloader`` surface over ``get_object``."""

    def __init__(self, blob_client, offset, length, encoding, kwargs):
        self.name = blob_client.blob_name
        self.container = blob_client.container_name
        self._encoding = encoding
        self._chunk_bytes = blob_client._service._chunk_bytes
        request = {'Bucket': _require_bucket(), 'Key': blob_client.key}
        if offset is not None or length is not None:
            start = int(offset or 0)
            request['Range'] = f'bytes={start}-' if length is None else f'bytes={start}-{start + int(length) - 1}'
        client = blob_client._client(kwargs)
        try:
            with _translated():
                response = client.get_object(**request)
        except HttpResponseError as error:
            if getattr(error, 'status_code', None) != 416:
                raise
            # Azure returns an empty body for a ranged read of an empty blob.
            head = blob_client._head(kwargs)
            if int(head.get('ContentLength') or 0) != 0:
                raise
            response = dict(head, Body=None, ContentLength=0)
        self._body = response.get('Body')
        self.size = int(response.get('ContentLength') or 0)
        total = self.size
        content_range = response.get('ContentRange') or ''
        if '/' in content_range and content_range.rsplit('/', 1)[1].isdigit():
            total = int(content_range.rsplit('/', 1)[1])
        self.properties = _blob_properties(self.container, self.name, response, size=total)

    def chunks(self):
        if self._body is None:
            return
        try:
            with _translated():
                for chunk in self._body.iter_chunks(chunk_size=self._chunk_bytes):
                    if chunk:
                        yield chunk
        finally:
            self.close()

    def __iter__(self):
        return self.chunks()

    def readall(self):
        content = b''.join(self.chunks())
        return content.decode(self._encoding) if self._encoding else content

    def content_as_bytes(self, max_concurrency=1):
        return b''.join(self.chunks())

    def content_as_text(self, max_concurrency=1, encoding='UTF-8'):
        return self.content_as_bytes().decode(encoding)

    def readinto(self, stream):
        count = 0
        for chunk in self.chunks():
            stream.write(chunk)
            count += len(chunk)
        return count

    def close(self):
        if self._body is not None:
            self._body.close()
