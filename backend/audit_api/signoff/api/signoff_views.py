"""Monthly audit sign-off endpoint.

Moved from audit_api/views.py unchanged; views re-exports every name, so urls,
management commands and patches on audit_api.views keep working.
"""
import json

from audit_api.db_source import resolve
from audit_api.learner_audit.api.access import _error, _has_audit_permission
from audit_api.learner_audit.application.audit_payload import _build_audit_payload
from audit_api.learner_audit.domain.audit_values import AUDIT_VERSION
from audit_api.learner_audit.domain.value_parsing import _text
from audit_api.learner_audit.infrastructure.audit_tables import (
    AUDIT_SCHEMA,
    SIGNOFF_TABLE,
    _learner_match_select_sql,
    _require_learner_match,
    _rows_from_cursor,
)
from audit_api.signoff.domain.signoff_values import _signoff_row
from audit_api.signoff.infrastructure.signoff_store import _ensure_signoff_table
from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt


@csrf_exempt
def learner_signoff(request, learner_id):
    if not _has_audit_permission(request, write=request.method != "GET"):
        return _error("Authentication or audit permission is required.", 403)

    month_key = (request.GET.get("month") or "").strip() or "all"
    try:
        with connections[resolve("enrolment")].cursor() as cur:
            _require_learner_match(cur)
            cur.execute(
                f"""
                select {_learner_match_select_sql()}
                from "{AUDIT_SCHEMA}".learner_match
                where aptem_id::text = %s
                """,
                [str(learner_id)],
            )
            rows = _rows_from_cursor(cur)
            if not rows:
                return _error("Learner audit record was not found.", 404)
            audit_payload = _build_audit_payload(rows[0])
            programme_key = audit_payload["learner"]["programme_key"]
            snapshot_hash = audit_payload["snapshot_hash"]
            _ensure_signoff_table(cur)

            if request.method == "GET":
                cur.execute(
                    f"""
                    select * from "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}"
                    where learner_id = %s and programme_key = %s and report_month = %s
                    """,
                    [str(learner_id), programme_key, month_key],
                )
                signoffs = {"learner": None, "coach": None}
                for row in _rows_from_cursor(cur):
                    signoffs[row["signer_role"]] = _signoff_row(row, snapshot_hash)
                return JsonResponse({"learnerId": str(learner_id), "month": month_key, "signoffs": signoffs})

            if request.method != "POST":
                return _error("Method not allowed.", 405)

            try:
                payload = json.loads(request.body.decode("utf-8") or "{}")
            except ValueError:
                return _error("Invalid JSON body.", 400)

            report_month = _text(payload.get("monthKey") or month_key or "all")
            roles = payload.get("roles") if isinstance(payload.get("roles"), dict) else {}
            if not roles:
                roles = {
                    "learner": {
                        "signerName": payload.get("learnerSignerName"),
                        "signature": payload.get("learnerSignature"),
                        "confirmed": payload.get("learnerConfirmed"),
                        "signedAt": payload.get("learnerSignedAt"),
                    },
                    "coach": {
                        "signerName": payload.get("coachSignerName"),
                        "signature": payload.get("coachSignature"),
                        "confirmed": payload.get("coachConfirmed"),
                        "signedAt": payload.get("coachSignedAt"),
                    },
                }

            for role in ("learner", "coach"):
                role_payload = roles.get(role) or {}
                cur.execute(
                    f"""
                    insert into "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}" (
                        learner_id, programme_key, report_month, signer_role, signer_name,
                        review_confirmed, signature_data, signed_at, snapshot_hash, audit_version, updated_at
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
                    on conflict (learner_id, programme_key, report_month, signer_role) do update set
                        signer_name = excluded.signer_name,
                        review_confirmed = excluded.review_confirmed,
                        signature_data = excluded.signature_data,
                        signed_at = excluded.signed_at,
                        snapshot_hash = excluded.snapshot_hash,
                        audit_version = excluded.audit_version,
                        updated_at = now()
                    """,
                    [
                        str(learner_id),
                        programme_key,
                        report_month,
                        role,
                        _text(role_payload.get("signerName")),
                        bool(role_payload.get("confirmed")),
                        _text(role_payload.get("signature")),
                        role_payload.get("signedAt") or None,
                        snapshot_hash,
                        AUDIT_VERSION,
                    ],
                )

            cur.execute(
                f"""
                select * from "{AUDIT_SCHEMA}"."{SIGNOFF_TABLE}"
                where learner_id = %s and programme_key = %s and report_month = %s
                """,
                [str(learner_id), programme_key, report_month],
            )
            signoffs = {"learner": None, "coach": None}
            for row in _rows_from_cursor(cur):
                signoffs[row["signer_role"]] = _signoff_row(row, snapshot_hash)
            return JsonResponse({"learnerId": str(learner_id), "month": report_month, "signoffs": signoffs})
    except KeyError:
        return _error("The enrolment database connection is not configured.", 500)
    except DatabaseError as exc:
        return _error(f"Database error: {exc}", 502)
