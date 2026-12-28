"""Read-only, version-checked S3 access for Quality Hub curriculum documents."""
from contextlib import closing
from typing import NamedTuple
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import CommandError

from config import blob_storage
from learner_api.assignment_content import MAX_DOWNLOAD
from .hub_sources import digest


def require_s3(*, learner=False):
    if not blob_storage.s3_enabled():
        raise CommandError('Quality Hub attachments require S3 storage.')
    if not (blob_storage.s3_bucket() and settings.AZURE_STORAGE_ACCOUNT and settings.AZURE_CURRICULUM_CONTAINER):
        raise CommandError('Missing S3 bucket or curriculum namespace.')
    if learner and not settings.AZURE_APPROVED_CONTAINER:
        raise CommandError('Missing approved evidence namespace.')
    endpoint = settings.AWS_S3_STORAGE_ENDPOINT_URL
    if endpoint:
        try:
            url = urlsplit(endpoint)
            valid = (url.scheme == 'https' and url.hostname and url.username is None
                     and not url.query and not url.fragment and not any(c.isspace() for c in endpoint)
                     and url.port != 0)
        except ValueError:
            valid = False
        if not valid:
            raise CommandError('Invalid AWS_S3_STORAGE_ENDPOINT_URL. Use an HTTPS endpoint or leave empty for AWS.')


def preflight(*, learner=False):
    """Run before a file-enabled command starts reading or indexing records."""
    require_s3(learner=learner)
    try:
        import boto3
        credentials = boto3.Session().get_credentials()
        if credentials is None:
            raise CommandError('S3 credentials unavailable. Check the AWS profile or task role.')
        credentials.get_frozen_credentials()
    except CommandError:
        raise
    except Exception as exc:
        raise CommandError(f'S3 credentials check failed ({type(exc).__name__}).') from None


class FileStamp(NamedTuple):
    location: str
    etag: str
    size: int


def _location(path):
    require_s3()
    prefix = 'curriculum_component_uploads/'
    tail = path.removeprefix(prefix)
    if tail == path or len(tail.split('/')) != 3 or any(s in ('', '.', '..') for s in tail.split('/')):
        raise ValueError('Invalid curriculum object')
    key = blob_storage.object_key(settings.AZURE_STORAGE_ACCOUNT, settings.AZURE_CURRICULUM_CONTAINER, tail)
    return dict(Bucket=blob_storage.s3_bucket(), Key=key)


def _client():
    return blob_storage.s3_client(connect_timeout=5, read_timeout=30, retry_total=1)


def content_stamp(path):
    location = _location(path)
    props = _client().head_object(**location)
    size = props['ContentLength']
    if 0 < size <= MAX_DOWNLOAD and props.get('ETag'):
        return FileStamp(digest(location), props['ETag'], size)
    return None


def curriculum_bytes(path, stamp):
    location = _location(path)
    if stamp.location != digest(location) or not 0 < stamp.size <= MAX_DOWNLOAD:
        raise ValueError('Unexpected S3 object')
    result = _client().get_object(**location, IfMatch=stamp.etag, Range=f'bytes=0-{stamp.size - 1}')
    with closing(result['Body']) as stream:
        if result.get('ETag') != stamp.etag or result['ContentLength'] != stamp.size:
            raise ValueError('S3 version changed')
        return stream.read(stamp.size + 1)
