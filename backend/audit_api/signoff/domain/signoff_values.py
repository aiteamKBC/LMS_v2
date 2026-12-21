"""Sign-off row payload; no I/O.

Moved from audit_api/views.py unchanged.
"""

def _signoff_row(row, current_hash):
    if not row:
        return None
    stale = bool(row.get("snapshot_hash") and row.get("snapshot_hash") != current_hash)
    return {
        "id": row.get("id"),
        "signer_role": row.get("signer_role"),
        "signer_name": row.get("signer_name") or "",
        "review_confirmed": bool(row.get("review_confirmed")),
        "signature_data": row.get("signature_data") or "",
        "signed_at": row.get("signed_at"),
        "snapshot_hash": row.get("snapshot_hash"),
        "audit_version": row.get("audit_version"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "is_stale": stale,
        "status_message": "Signature requires renewal - audit data changed after sign-off." if stale else "",
    }
