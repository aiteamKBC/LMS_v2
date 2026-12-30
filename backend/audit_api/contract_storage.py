"""Where audited contract documents are stored and how a stored path is read.

Owned by audit_api; its views and learner_api's training-plan contract reader use it.
"""
import os
from urllib.parse import unquote, urlsplit

from django.conf import settings

from config import blob_storage

try:
    from azure.storage.blob import BlobServiceClient
except ImportError:  # pragma: no cover - handled at runtime when Azure is not installed.
    BlobServiceClient = None


def azure_service_client():
    """The configured blob service (S3 or Azure) the audited documents are read from."""
    if blob_storage.s3_enabled():
        # S3 keys are namespaced by the Azure account the stored paths name.
        account = azure_connection_parts().get("AccountName") or getattr(settings, "AZURE_STORAGE_ACCOUNT", "")
        if not account or not blob_storage.s3_bucket():
            raise RuntimeError("S3 storage is not configured (AWS_S3_STORAGE_BUCKET / AZURE_STORAGE_ACCOUNT).")
        return blob_storage.S3BlobServiceClient(account)
    if BlobServiceClient is None:
        raise RuntimeError("The azure-storage-blob package is not installed.")
    connection_string = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "").strip()
    if not connection_string:
        raise RuntimeError("AZURE_STORAGE_CONNECTION_STRING is not configured.")
    return BlobServiceClient.from_connection_string(connection_string)


def azure_connection_parts():
    connection_string = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "").strip()
    parts = {}
    for chunk in connection_string.split(";"):
        if "=" in chunk:
            key, value = chunk.split("=", 1)
            parts[key] = value
    return parts


def parse_contract_azure_path(value):
    """Return the fixed contract container/blob stored in an ``az://`` URI."""
    parsed = urlsplit(str(value or "").strip())
    if parsed.scheme.lower() != "az" or not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("Invalid contract Azure path.")

    path = unquote(parsed.path).lstrip("/")
    try:
        container, blob_name = path.split("/", 1)
    except ValueError as exc:
        raise ValueError("Invalid contract Azure path.") from exc

    blob_parts = blob_name.replace("\\", "/").split("/")
    if (
        container != "contracts"
        or not blob_name.startswith("aptem_cv_contracts_probe/")
        or any(part in {"", ".", ".."} for part in blob_parts)
    ):
        raise ValueError("Invalid contract Azure path.")
    return container, blob_name
