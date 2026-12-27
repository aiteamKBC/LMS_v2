"""Read-time recovery from an existing, byte-verified original. No storage writes."""

import hashlib
from urllib.parse import urlsplit

import httpx

from django.core.cache import cache

from .contract import ExportError

# Audit: the complete existing file begins with every byte of the truncated copy.
# Bind both complete byte hashes so a later author edit can never select stale data.
RECOVERIES = {
    "MOD-2026091512020150578265761A284979/COMP-20261019092224821D2CY10/Chapter_05_Part_2_Targeting_Measurement_and_AdTech_Evaluation-20261019092239947159.pdf": {
        "bytes": 342890,
        "sha256": "7a0a0f779820a80e39183d783d475fda4250dd1496045cfd24a515611dfe0558",
        "replacement": "MOD-20260915120636149383B681A6F2D5CF/COMP-20261017103152436F1WORA/Chapter_05_Part_2_Targeting_Measurement_and_AdTech_Evaluation-20261017103314444363.pdf",
        "replacement_bytes": 371483,
        "replacement_sha256": "971c8c01d829f15f8e45ae2e51ca8ee9735ed74bb1708f07f79d6f596e3b498b",
    },
    "MOD-20260912132513706682/COMP-20260913195100076TFDJM0/P1_-_Social_Media_Analytics_Sentiment_and_Campaign_Insight-20260915121553736755.pdf": {
        "bytes": 3551232,
        "sha256": "b537c5778b916b4955bde3112a4e6fb186e5185a025bbe90309a79cc8455f429",
        "replacement": "https://kentbusinesscollege.org/wp-content/uploads/2026/11/P1-Social-Media-Analytics-Sentiment-and-Campaign-Insight.pdf",
        "replacement_bytes": 9175758,
        "replacement_sha256": "5525468eb2de40e85a33765f31763b49d04245718c3c6dfd4cafd0e4b66d5fba",
    },
}


def public_bytes(record):
    parts = urlsplit(record["replacement"])
    if (
        parts.scheme != "https"
        or parts.hostname != "kentbusinesscollege.org"
        or parts.username
        or parts.password
        or parts.port not in (None, 443)
        or not parts.path.startswith("/wp-content/uploads/")
        or parts.query
        or parts.fragment
    ):
        raise ExportError("asset_recovery_unavailable", 503)
    try:
        with httpx.Client(
            timeout=httpx.Timeout(20, connect=5),
            trust_env=False,
            follow_redirects=False,
        ) as client:
            with client.stream("GET", record["replacement"]) as response:
                if response.status_code != 200:
                    raise ValueError()
                data = bytearray()
                for chunk in response.iter_bytes(65536):
                    if len(data) + len(chunk) > record["replacement_bytes"]:
                        raise ValueError()
                    data.extend(chunk)
        if len(data) != record["replacement_bytes"]:
            raise ValueError()
        return bytes(data)
    except (httpx.HTTPError, ValueError):
        raise ExportError("asset_recovery_unavailable", 503) from None


def resolve(blob):
    record = RECOVERIES.get(blob)
    if not record:
        return blob
    from curriculum_api.upload_storage import container_name
    from learner_api.evidence_storage import _service_client

    container = _service_client(retry_total=1).get_container_client(container_name())
    original = container.get_blob_client(blob)
    properties = original.get_blob_properties()
    if properties.size != record["bytes"]:
        return blob
    source = original.download_blob(offset=0, length=record["bytes"]).readall()
    if hashlib.sha256(source).hexdigest() != record["sha256"]:
        return blob
    public = record["replacement"].startswith("https://")
    if public:
        replacement = None
        replacement_version = record["replacement_sha256"]
    else:
        replacement = container.get_blob_client(record["replacement"])
        replacement_properties = replacement.get_blob_properties()
        if replacement_properties.size != record["replacement_bytes"]:
            raise ExportError("asset_recovery_unavailable", 503)
        replacement_version = replacement_properties.etag
    identity = f"{blob}:{properties.etag}:{replacement_version}"
    key = "export-file-recovery:" + hashlib.sha256(identity.encode()).hexdigest()
    cached = cache.get(key)
    if cached:
        return record["replacement"]
    complete = (
        public_bytes(record)
        if public
        else replacement.download_blob(
            offset=0, length=record["replacement_bytes"]
        ).readall()
    )
    if (
        hashlib.sha256(complete).hexdigest() != record["replacement_sha256"]
        or not complete.startswith(source)
        or not complete.startswith(b"%PDF-")
        or b"%%EOF" not in complete[-2048:]
    ):
        raise ExportError("asset_recovery_unavailable", 503)
    cache.set(key, "verified", timeout=240)
    return record["replacement"]
