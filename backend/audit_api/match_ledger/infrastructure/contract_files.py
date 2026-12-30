"""Preview URLs and signature dates for contract files in blob storage.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import datetime
import io
import mimetypes
import re
import time
from urllib.parse import quote, unquote, urlparse

from django.conf import settings

from audit_api.match_ledger.domain.contract_dates import _contract_signature_dates_from_text
from config import blob_storage

try:
    from azure.storage.blob import BlobSasPermissions, generate_blob_sas
except ImportError:  # pragma: no cover - exercised only when optional Azure SDK is absent.
    BlobSasPermissions = None
    generate_blob_sas = None

try:
    from learner_api.evidence_storage import download_blob_bytes
except ImportError:  # pragma: no cover - optional storage helper in slim test envs.
    download_blob_bytes = None


def _contract_blob_from_azure_path(value):
    """Parse `az://account/container/blob` contract references."""
    text = str(value or "").strip()
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme == "az":
        account = (parsed.netloc or "").strip()
        path = parsed.path.lstrip("/")
        if "/" not in path:
            return None
        container, blob_name = path.split("/", 1)
        configured_account = getattr(settings, "AZURE_STORAGE_ACCOUNT", "")
        if configured_account and account and account.lower() != configured_account.lower():
            return None
        return container, unquote(blob_name)
    if parsed.scheme == "https" and parsed.hostname:
        configured_account = getattr(settings, "AZURE_STORAGE_ACCOUNT", "")
        expected_host = f"{configured_account}.blob.core.windows.net".lower()
        if configured_account and parsed.hostname.lower() != expected_host:
            return None
        path = parsed.path.lstrip("/")
        if "/" not in path:
            return None
        container, blob_name = path.split("/", 1)
        return container, unquote(blob_name)
    return None


def _safe_contract_filename(document_name, blob_name):
    blob_filename = unquote(blob_name.rsplit("/", 1)[-1]) if blob_name else ""
    filename = blob_filename or str(document_name or "contract").strip() or "contract"
    filename = re.sub(r'[\r\n"\\]+', " ", filename).strip()
    return filename or "contract"


def _contract_preview_url(azure_path, document_name):
    location = _contract_blob_from_azure_path(azure_path)
    if not location:
        return ""
    account_name = getattr(settings, "AZURE_STORAGE_ACCOUNT", "")
    account_key = getattr(settings, "AZURE_STORAGE_KEY", "")
    s3_mode = blob_storage.s3_enabled()
    if not blob_storage.storage_configured(account_name, account_key) or (
            not s3_mode and (generate_blob_sas is None or BlobSasPermissions is None)):
        return ""

    container, blob_name = location
    filename = _safe_contract_filename(document_name, blob_name)
    content_type = mimetypes.guess_type(filename)[0] or mimetypes.guess_type(blob_name)[0] or "application/octet-stream"
    if s3_mode:
        return blob_storage.presigned_read_url(
            account_name, container, blob_name, ttl_minutes=30,
            content_type=content_type, content_disposition=f'inline; filename="{filename}"',
        )
    token = generate_blob_sas(
        account_name=account_name,
        container_name=container,
        blob_name=blob_name,
        account_key=account_key,
        permission=BlobSasPermissions(read=True),
        expiry=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=30),
        content_type=content_type,
        content_disposition=f'inline; filename="{filename}"',
    )
    return f"https://{account_name}.blob.core.windows.net/{container}/{quote(blob_name, safe='/')}?{token}"


_CONTRACT_SIGNATURE_CACHE_TTL_SECONDS = 600
_contract_signature_cache = {}


def _extract_contract_text(filename, data):
    extension = "." + str(filename or "").rsplit(".", 1)[-1].lower() if "." in str(filename or "") else ""
    if extension == ".pdf":
        try:
            import fitz

            document = fitz.open(stream=data, filetype="pdf")
            lines = []
            for page_index in range(min(len(document), 30)):
                page = document[page_index]
                text = re.sub(r"\s+", " ", page.get_text("text") or "").strip()
                if text:
                    lines.append(f"Page {page_index + 1}: {text}")
            text = "\n".join(lines)
            if text:
                return text
        except Exception:
            pass
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            lines = []
            for page in reader.pages[:10]:
                text = re.sub(r"\s+", " ", page.extract_text() or "").strip()
                if text:
                    lines.append(text)
            return "\n".join(lines)
        except Exception:
            return ""
    if extension == ".docx":
        try:
            from docx import Document

            document = Document(io.BytesIO(data))
            lines = []
            for paragraph in document.paragraphs:
                text = re.sub(r"\s+", " ", paragraph.text).strip()
                if text:
                    lines.append(text)
            for table in document.tables:
                for row in table.rows:
                    values = [re.sub(r"\s+", " ", cell.text).strip() for cell in row.cells if cell.text.strip()]
                    if values:
                        lines.append(" | ".join(values))
            return "\n".join(lines)
        except Exception:
            return ""
    if extension in {".txt", ".csv"}:
        return data.decode("utf-8-sig", errors="replace")
    return ""


def _contract_signature_dates(azure_path, document_name):
    location = _contract_blob_from_azure_path(azure_path)
    if not location or download_blob_bytes is None:
        return {"learner_signed_date": None, "fully_signed_date": None}
    now = time.monotonic()
    cached = _contract_signature_cache.get(str(azure_path))
    if cached and now < cached["expires_at"]:
        return cached["value"]

    result = {"learner_signed_date": None, "fully_signed_date": None}
    try:
        container, blob_name = location
        filename = _safe_contract_filename(document_name, blob_name)
        data = download_blob_bytes(container, blob_name)
        text = _extract_contract_text(filename, data)
        result = _contract_signature_dates_from_text(text)
    except Exception:
        result = {"learner_signed_date": None, "fully_signed_date": None}

    _contract_signature_cache[str(azure_path)] = {
        "expires_at": now + _CONTRACT_SIGNATURE_CACHE_TTL_SECONDS,
        "value": result,
    }
    return result
