"""Which object storage backend STORAGE_BACKEND selects (Azure Blob by default, or S3), the
S3 bucket, and whether objects for an account can be read and written.
"""
from __future__ import annotations

from django.conf import settings


def storage_backend() -> str:
    return (getattr(settings, 'STORAGE_BACKEND', '') or 'azure').strip().lower()


def s3_enabled() -> bool:
    return storage_backend() == 's3'


def s3_bucket() -> str:
    return (getattr(settings, 'AWS_S3_STORAGE_BUCKET', '') or '').strip()


def storage_configured(account_name, account_key='') -> bool:
    """Whether objects for ``account_name`` can be read and written.

    Azure needs the account key; S3 needs only the bucket (credentials come
    from the task role) plus the account name, which namespaces the keys.
    """
    if s3_enabled():
        return bool(account_name and s3_bucket())
    return bool(account_name and account_key)
