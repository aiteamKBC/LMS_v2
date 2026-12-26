"""S3 size and time limits: single-PUT and multipart part sizes, the largest CopyObject
source, the default download chunk, and the longest presigned URL lifetime.
"""
from __future__ import annotations

#: Below this size an upload is one PUT; above it, a multipart upload.
SINGLE_PUT_MAX_BYTES = 16 * 1024 * 1024
#: Part size for multipart uploads (S3 allows at most 10,000 parts: ~160 GiB).
MULTIPART_PART_BYTES = 16 * 1024 * 1024
#: S3 CopyObject handles sources up to 5 GiB; larger ones use a managed copy.
COPY_OBJECT_MAX_BYTES = 5 * 1024 * 1024 * 1024
DEFAULT_DOWNLOAD_CHUNK_BYTES = 4 * 1024 * 1024
#: SigV4 presigned URLs may not outlive seven days.
PRESIGN_MAX_SECONDS = 7 * 24 * 60 * 60
