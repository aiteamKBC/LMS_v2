"""Private, short-lived recovery of verified output after a failed Bunny PUT.

Normal successful uploads do not write S3. No Microsoft source, identity data,
face embeddings or transcript text is stored here.
"""
from datetime import timedelta
from functools import lru_cache
import logging
import os

from django.utils import timezone

from .tutor_video_policy import VERSION, binding, instant
from .tutor_video_vision import PrivacyReview

MAX_BYTES = 6 * 1024 ** 3
log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _s3():
    import boto3
    from botocore.config import Config
    return boto3.Session(region_name=os.environ.get('AWS_DEFAULT_REGION')).client('s3', config=Config(
        connect_timeout=10, read_timeout=60,
        retries={'mode': 'standard', 'total_max_attempts': 3}))


def location(asset, receipt):
    from .tutor_video_jobs import re_full_sha
    bucket = os.environ.get('TUTOR_VIDEO_CACHE_BUCKET', '')
    if not bucket:
        return None
    if (receipt.get('version') != VERSION or receipt.get('binding') != binding(asset)
            or receipt.get('library_id') != asset.library_id or receipt.get('collection_id') != asset.collection_id
            or receipt.get('decode_verified') is not True or not re_full_sha(receipt.get('output_sha256'))):
        raise PrivacyReview('prepared_cache_receipt_mismatch')
    return bucket, 'prepared/' + binding(asset) + '/' + receipt['output_sha256'] + '.mp4'


def save(asset, output, receipt, heartbeat):
    destination = location(asset, receipt)
    if not destination or output.stat().st_size > MAX_BYTES:
        return receipt
    bucket, key = destination
    client = _s3()
    upload = client.create_multipart_upload(Bucket=bucket, Key=key,
        ServerSideEncryption='AES256', ContentType='video/mp4',
        Metadata={'binding': binding(asset), 'output-sha256': receipt['output_sha256']})
    identifier = upload['UploadId']
    parts = []
    try:
        with output.open('rb') as stream:
            while block := stream.read(16 * 1024 ** 2):
                number = len(parts) + 1
                part = client.upload_part(Bucket=bucket, Key=key, UploadId=identifier,
                                          PartNumber=number, Body=block)
                parts.append({'ETag': part['ETag'], 'PartNumber': number})
                heartbeat()
        client.complete_multipart_upload(Bucket=bucket, Key=key, UploadId=identifier,
                                         MultipartUpload={'Parts': parts})
    except Exception:
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            client.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=identifier)
        except (BotoCoreError, ClientError):
            pass  # Lifecycle also aborts incomplete uploads after one day.
        raise
    return {**receipt, 'cache_until': (timezone.now() + timedelta(days=1)).isoformat()}


def restore(asset, receipt, output, heartbeat):
    if not receipt or not receipt.get('cache_until'):
        return False
    destination = location(asset, receipt)
    expires = instant(receipt.get('cache_until'))
    if not destination or expires is None or expires <= timezone.now():
        return False
    from botocore.exceptions import BotoCoreError, ClientError
    bucket, key = destination
    try:
        response = _s3().get_object(Bucket=bucket, Key=key)
    except ClientError as failure:
        if failure.response.get('Error', {}).get('Code') in ('NoSuchKey', '404', 'AccessDenied', '403'):
            # This least-privilege role deliberately has no ListBucket; S3
            # can return 403 for a missing cache key. The optional cache must
            # not strand a source which can still be revalidated and prepared.
            log.warning('Prepared tutor cache is unavailable; the Microsoft source will be revalidated.')
            return False
        raise
    except BotoCoreError:
        log.warning('Prepared tutor cache could not be read; the Microsoft source will be revalidated.')
        return False
    with response['Body'] as stream:
        if (response.get('ContentLength') != receipt.get('output_bytes')
                or response.get('ContentLength', MAX_BYTES + 1) > MAX_BYTES
                or response.get('Metadata', {}).get('binding') != binding(asset)
                or response.get('Metadata', {}).get('output-sha256') != receipt['output_sha256']):
            raise PrivacyReview('prepared_cache_metadata_mismatch')
        with output.open('wb') as target:
            transferred = 0
            while block := stream.read(1024 * 1024):
                transferred += len(block)
                if transferred > MAX_BYTES:
                    raise PrivacyReview('prepared_cache_size_limit')
                target.write(block)
                heartbeat()
    from .tutor_video_pipeline import sha256
    if sha256(output) != receipt['output_sha256'] or output.stat().st_size != receipt['output_bytes']:
        raise PrivacyReview('prepared_cache_hash_mismatch')
    return True


def discard(asset, receipt):
    if not receipt.get('cache_until'):
        return receipt
    destination = location(asset, receipt)
    result = {key: value for key, value in receipt.items() if key != 'cache_until'}
    if destination:
        from botocore.exceptions import BotoCoreError, ClientError
        try:
            _s3().delete_object(Bucket=destination[0], Key=destination[1])
        except (BotoCoreError, ClientError):
            # Successful Bunny publication is preserved; the bucket lifecycle
            # remains the backstop when immediate cleanup is unavailable.
            result['cache_cleanup'] = 'pending_expiry'
    return result
