"""Contract signature dates from blob storage, with an in-process and a table cache.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import io
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlparse

from django.conf import settings
from django.db import DatabaseError
from manual_audit_api.common import db_is_read_only
from manual_audit_api.match_ledger.domain.contract_dates import (
    _NO_SIGNATURE_DATES,
    _contract_signature_dates_from_text,
)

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


def _ensure_signature_cache_table(cur):
    if db_is_read_only(cur):
        return
    cur.execute(
        '''
        create table if not exists "Manual_audit".contract_signature_cache (
            azure_path text primary key,
            learner_signed_date text,
            fully_signed_date text,
            extracted_at timestamp with time zone not null default now()
        )
        '''
    )


def _download_signature_dates(azure_path, document_name):
    """Download one contract blob and extract its signature dates.

    Returns (result, persistable): persistable is False on a download/parse
    failure so a transient Azure error never lands in the durable cache.
    """
    location = _contract_blob_from_azure_path(azure_path)
    if not location or download_blob_bytes is None:
        return dict(_NO_SIGNATURE_DATES), False
    try:
        container, blob_name = location
        filename = _safe_contract_filename(document_name, blob_name)
        data = download_blob_bytes(container, blob_name)
        text = _extract_contract_text(filename, data)
        return _contract_signature_dates_from_text(text), True
    except Exception:
        return dict(_NO_SIGNATURE_DATES), False


def _contract_signature_dates_many(cursor, items):
    """Resolve signature dates for many (azure_path, document_name) pairs.

    Layered lookup: in-process cache -> "Manual_audit".contract_signature_cache
    (a signed document at a fixed azure_path is immutable, so durable hits never
    expire) -> parallel Azure downloads for the misses only. The profile page
    used to take ~15s per cold load because every contract PDF was downloaded
    sequentially with only a 10-minute in-process cache.
    """
    wanted = {}
    for azure_path, document_name in items:
        key = str(azure_path or "")
        if key and key not in wanted and _contract_blob_from_azure_path(azure_path):
            wanted[key] = (azure_path, document_name)
    results = {}
    if not wanted:
        return results

    now = time.monotonic()
    for key in list(wanted):
        cached = _contract_signature_cache.get(key)
        if cached and now < cached["expires_at"]:
            results[key] = cached["value"]
            del wanted[key]
    if not wanted:
        return results

    _ensure_signature_cache_table(cursor)
    cursor.execute(
        '''
        select azure_path, learner_signed_date, fully_signed_date
        from "Manual_audit".contract_signature_cache
        where azure_path = any(%s)
        ''',
        [list(wanted)],
    )
    for azure_path, learner_signed, fully_signed in cursor.fetchall():
        value = {"learner_signed_date": learner_signed, "fully_signed_date": fully_signed}
        results[azure_path] = value
        _contract_signature_cache[azure_path] = {
            "expires_at": now + _CONTRACT_SIGNATURE_CACHE_TTL_SECONDS,
            "value": value,
        }
        wanted.pop(azure_path, None)
    if not wanted:
        return results

    if download_blob_bytes is None:
        for key in wanted:
            results[key] = dict(_NO_SIGNATURE_DATES)
        return results

    with ThreadPoolExecutor(max_workers=min(6, len(wanted))) as executor:
        downloads = {
            key: executor.submit(_download_signature_dates, azure_path, document_name)
            for key, (azure_path, document_name) in wanted.items()
        }
    for key, future in downloads.items():
        value, persistable = future.result()
        results[key] = value
        _contract_signature_cache[key] = {
            "expires_at": now + _CONTRACT_SIGNATURE_CACHE_TTL_SECONDS,
            "value": value,
        }
        if persistable:
            # Cache misses must never break the profile read: while Neon has
            # the endpoint read-only this insert fails, but the value is
            # already served from the in-process cache above.
            try:
                cursor.execute(
                    '''
                    insert into "Manual_audit".contract_signature_cache
                        (azure_path, learner_signed_date, fully_signed_date, extracted_at)
                    values (%s, %s, %s, now())
                    on conflict (azure_path) do update set
                        learner_signed_date = excluded.learner_signed_date,
                        fully_signed_date = excluded.fully_signed_date,
                        extracted_at = now()
                    ''',
                    [key, value["learner_signed_date"], value["fully_signed_date"]],
                )
            except DatabaseError:
                pass
    return results
