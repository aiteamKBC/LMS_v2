"""Read exactly one sanitized worker snapshot; no media or production access."""
from functools import lru_cache
import gzip
import io
import json

REGION = 'eu-west-2'
BUCKET = 'lms-staging-files-824892928722'
KEY = '_system/video-worker/status-v1.json'
MAX_BYTES = 65536
MAX_JSON_BYTES = 1048576


@lru_cache(maxsize=1)
def s3_client():
    import boto3
    from botocore.config import Config
    return boto3.Session(region_name=REGION).client('s3', config=Config(
        connect_timeout=3, read_timeout=5, retries={'mode':'standard','total_max_attempts':2}))


def read_snapshot():
    response = s3_client().get_object(Bucket=BUCKET, Key=KEY)
    body = response['Body']
    try:
        content = body.read(MAX_BYTES+1)
    finally:
        body.close()
    if len(content) > MAX_BYTES:
        raise ValueError('Worker snapshot exceeds the fixed size limit.')
    if response.get('ContentEncoding')=='gzip':
        with gzip.GzipFile(fileobj=io.BytesIO(content)) as compressed:
            content=compressed.read(MAX_JSON_BYTES+1)
    if len(content)>MAX_JSON_BYTES:raise ValueError('Worker snapshot exceeds the expanded size limit.')
    return json.loads(content)
