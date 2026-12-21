"""Documents attached to ledger rows, Aptem evidence docs and the assignment upload container.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import re

from audit_api.last_audit_ledger_views import _dict_rows
from audit_api.manual_ledger.domain.ledger_rules import _report_display_name
from audit_api.manual_ledger.infrastructure.ledger_tables import MANUAL_ROWS
from learner_api import evidence_storage, journal_documents
from learner_api.canonical_learning import profile_by_aptem


# Aptem evidence files, already mirrored to Azure by the fetch service — the
# source that lets ANY assignment row carry an in-system preview.
EVIDENCE_ITEMS = '"fetching_evidence"."evidence_items"'
EVIDENCE_CONTAINER = "fetch-aptem-evidences"
ASSIGNMENT_CONTAINER = "learner-assignments"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
# Azure-mirrored Aptem docs carry the evidence id as a filename prefix
# ("<folder>/<evidence_id>-<filename>"); hand uploads follow no such scheme.
_EVIDENCE_BLOB_RE = re.compile(r"(?:^|/)(\d+)-([^/]+)$")


def _evidence_doc_identity(row):
    """(evidence_group, doc_kind) pairing a mirrored Aptem submission with its
    assessor marking report; hand-uploaded files are (None, "upload")."""
    if row.get("uploaded_by") != "aptem-evidence" or row.get("container") != EVIDENCE_CONTAINER:
        return None, "upload"
    match = _EVIDENCE_BLOB_RE.search(str(row.get("blob_name") or ""))
    if not match:
        return None, "upload"
    kind = "report" if match.group(2).lower().startswith("assessmentreport") else "evidence"
    return match.group(1), kind


def _doc_payload(row, *, with_sas=True):
    url = None
    if with_sas and evidence_storage.azure_configured():
        try:
            url = evidence_storage.get_read_sas(row["container"], row["blob_name"])
        except Exception:
            url = None
    evidence_group, doc_kind = _evidence_doc_identity(row)
    return {
        "id": int(row["id"]),
        "manual_activity_id": int(row["manual_activity_id"]),
        "display_name": row["display_name"],
        "content_type": row.get("content_type"),
        "size_bytes": int(row["size_bytes"]) if row.get("size_bytes") is not None else None,
        "uploaded_by": row.get("uploaded_by"),
        "uploaded_at": row["uploaded_at"].isoformat() if row.get("uploaded_at") else None,
        "download_url": url,
        "evidence_group": evidence_group,
        "doc_kind": doc_kind,
    }


_DOC_KIND_RANK = {"evidence": 0, "report": 1}


def _paired_docs(docs):
    """Each Aptem evidence file immediately followed by its marking report.
    The sync inserts everything in one transaction, so uploaded_at ties and
    the stored order is arbitrary; hand uploads keep upload order at the end."""
    mirrored = [doc for doc in docs if doc["evidence_group"] is not None]
    uploads = [doc for doc in docs if doc["evidence_group"] is None]
    mirrored.sort(key=lambda doc: (int(doc["evidence_group"]), _DOC_KIND_RANK.get(doc["doc_kind"], 2), doc["id"]))
    return mirrored + uploads


def _documents_by_row(cursor, row_ids):
    if not row_ids:
        return {}
    grouped = {}
    for row in journal_documents.read(cursor, row_ids=list(row_ids)):
        grouped.setdefault(int(row["manual_activity_id"]), []).append(_doc_payload(row))
    return {row_id: _paired_docs(docs) for row_id, docs in grouped.items()}


_container_checked = False


def _ensure_assignment_container():
    """Create the container once per process; Azure ignores re-creates."""
    global _container_checked
    if _container_checked:
        return
    try:
        evidence_storage._service_client().create_container(ASSIGNMENT_CONTAINER)
    except Exception:
        pass  # already exists (or a transient failure the upload will surface)
    _container_checked = True


def _attach_assignment_evidence_docs(cursor, aptem_id, month):
    """File the Azure-mirrored Aptem evidence files (submission + assessor
    report) as documents on the month's assignment rows, keyed by the
    ``asg:<component_id>`` source ref. Idempotent — existing documents are
    never duplicated — and it also heals rows added before this feature."""
    owner = profile_by_aptem(aptem_id, cursor=cursor)
    cursor.execute(
        f"""
        SELECT id, source_ref FROM {MANUAL_ROWS}
        WHERE learner_id = %s AND month = %s AND deleted_at IS NULL
          AND category = 'assignment' AND source_ref LIKE 'asg:%%'
        """,
        [owner["id"], month],
    )
    rows_by_component = {}
    for row_id, source_ref in cursor.fetchall():
        try:
            rows_by_component[int(str(source_ref).split(":", 1)[1])] = int(row_id)
        except (IndexError, ValueError):
            continue
    if not rows_by_component:
        return 0
    cursor.execute(
        f"""
        SELECT component_id, evidence_id, evidence_name, file_blob, report_blob
        FROM {EVIDENCE_ITEMS}
        WHERE learner_id = %s AND component_id = ANY(%s)
          AND (file_blob IS NOT NULL OR report_blob IS NOT NULL)
        ORDER BY evidence_id
        """,
        [aptem_id, list(rows_by_component)],
    )
    inserted = 0
    for item in _dict_rows(cursor):
        row_id = rows_by_component.get(int(item["component_id"]) if item.get("component_id") is not None else -1)
        if row_id is None:
            continue
        evidence_label = str(item.get("evidence_name") or f"Evidence {item.get('evidence_id')}")
        for blob, label in (
            (item.get("file_blob"), evidence_label),
            (item.get("report_blob"), _report_display_name(evidence_label, item.get("report_blob"))),
        ):
            if not blob:
                continue
            created = journal_documents.create(cursor, row_id, learner_id=owner["id"],
                container=EVIDENCE_CONTAINER, blob_name=blob, display_name=label[:200],
                uploaded_by='aptem-evidence', mirrored=True)
            inserted += int(created is not None)
    return inserted
