"""Certificate template, enrolment documents and the report drill-down behind each figure.

Moved from login/platform_admin.py unchanged.
"""
import json

from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET
from login.admin_console.api.responses import _error, _json_dict, _paging, _reject_cross_site
from login.admin_console.domain.console_rules import _iso, _sanitized_layout_config
from login.admin_console.domain.report_drills import (
    DRILL_LIMIT,
    DRILL_METRICS,
    _drill_count_sql,
    _drill_rows_sql,
    _drill_value,
)
from login.admin_console.infrastructure.console_reads import _optional_rows, _rows
from login.models import ROLE_ADMIN
from login.permissions import require_role


@csrf_exempt
@require_role(ROLE_ADMIN)
def certificate_template(request):
    """Read or save the global learner progress-certificate template."""
    if request.method not in {"GET", "POST"}:
        return _error("Method not allowed.", 405)
    if request.method == "POST":
        rejected = _reject_cross_site(request)
        if rejected:
            return rejected
        try:
            payload = json.loads(request.body or b"{}")
        except (TypeError, ValueError):
            return _error("Invalid JSON.", 400)
        title = str(payload.get("title") or "").strip()[:200]
        body = str(payload.get("bodyText") or "").strip()[:2000]
        try:
            threshold = float(payload.get("minimumProgress", 85))
        except (TypeError, ValueError):
            return _error("Minimum progress must be a number.", 400)
        if not title or not body or not 0 <= threshold <= 100:
            return _error("Title, body text and a progress value from 0 to 100 are required.", 400)
        publish = bool(payload.get("publish"))
        actor = request.login_account.email
        layout = _sanitized_layout_config(payload.get("layoutConfig"))
        try:
            with transaction.atomic(using="enrolment"), connections["enrolment"].cursor() as cursor:
                cursor.execute('SELECT COALESCE(MAX(version),0)+1 FROM "Learner".certificate_templates WHERE certificate_type=%s', ["progress-achievement"])
                version = cursor.fetchone()[0]
                superseded_count = 0
                if publish:
                    cursor.execute('UPDATE "Learner".certificate_templates SET status=%s, updated_at=now() WHERE certificate_type=%s AND status=%s', ["archived", "progress-achievement", "published"])
                    # Existing awards keep their identity and status. Their display
                    # reads the published template, with per-certificate corrections.
                cursor.execute('''INSERT INTO "Learner".certificate_templates
                    (name,certificate_type,version,status,title,body_text,minimum_progress,require_final_test,layout_config,created_by,published_by,published_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,CASE WHEN %s THEN now() END)
                    RETURNING id,published_at''',
                    [str(payload.get("name") or "Progress certificate")[:160], "progress-achievement", version,
                     "published" if publish else "draft", title, body, threshold, False,
                     json.dumps(layout), actor, actor if publish else "", publish])
                template_id, published_at = cursor.fetchone()
                cursor.execute('INSERT INTO "Learner".certificate_audit_logs (actor_email,action,template_id,details) VALUES (%s,%s,%s,%s::jsonb)', [actor, "published" if publish else "draft-saved", template_id, json.dumps({"version": version, "supersededCertificates": superseded_count})])
                return JsonResponse({"template": {
                    "id": template_id,
                    "name": str(payload.get("name") or "Progress certificate")[:160],
                    "version": version,
                    "status": "published" if publish else "draft",
                    "title": title,
                    "bodyText": body,
                    "minimumProgress": threshold,
                    "requireFinalTest": False,
                    "layoutConfig": layout,
                    "publishedAt": published_at.isoformat() if published_at else None,
                }})
        except DatabaseError:
            return _error("Certificate tables are not installed. Run learner_api/sql/certificate_management.sql in Neon.", 503)
    try:
        with connections["enrolment"].cursor() as cursor:
            cursor.execute('''SELECT id,name,version,status,title,body_text,minimum_progress,require_final_test,layout_config,published_at
                FROM "Learner".certificate_templates
                ORDER BY CASE status WHEN 'published' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END, version DESC
                LIMIT 1''')
            row = cursor.fetchone()
            cursor.execute('''SELECT id,name,version,status,title,body_text,minimum_progress,require_final_test,layout_config,published_at
                FROM "Learner".certificate_templates
                WHERE certificate_type=%s
                ORDER BY version DESC
                LIMIT 100''', ["progress-achievement"])
            rows = cursor.fetchall()
    except DatabaseError:
        return _error("Certificate tables are not installed. Run learner_api/sql/certificate_management.sql in Neon.", 503)
    templates = [
        {"id": item[0], "name": item[1], "version": item[2], "status": item[3], "title": item[4], "bodyText": item[5], "minimumProgress": float(item[6]), "requireFinalTest": False, "layoutConfig": _json_dict(item[8]), "publishedAt": item[9].isoformat() if item[9] else None}
        for item in rows
    ]
    if not row:
        return JsonResponse({"template": None, "templates": templates})
    return JsonResponse({"template": {"id": row[0], "name": row[1], "version": row[2], "status": row[3], "title": row[4], "bodyText": row[5], "minimumProgress": float(row[6]), "requireFinalTest": False, "layoutConfig": _json_dict(row[8]), "publishedAt": row[9].isoformat() if row[9] else None}, "templates": templates})


@require_GET
@require_role(ROLE_ADMIN)
def documents(request):
    """Every generated compliance document, newest first.

    The per-learner document API (``enrolment_api.documents``) answers "what does
    this learner have"; the console needs the opposite view — what exists across
    the platform, and how much of it is still unsigned. Filters: ``docType``,
    ``signed`` (yes|no), ``q`` over learner name and document name.
    """
    page, size = _paging(request)

    where, params = [], []
    doc_type = (request.GET.get("docType") or "").strip()
    if doc_type:
        where.append('"Doc_type" = %s')
        params.append(doc_type)

    signed = (request.GET.get("signed") or "").strip().lower()
    if signed == "yes":
        where.append('COALESCE("Signed", false) = true')
    elif signed == "no":
        where.append('COALESCE("Signed", false) = false')

    term = (request.GET.get("q") or "").strip()
    if term:
        where.append('("Learner_name" ILIKE %s OR "Doc_name" ILIKE %s)')
        params += [f"%{term}%", f"%{term}%"]

    clause = f"WHERE {' AND '.join(where)}" if where else ""

    error, counted = _optional_rows(
        f'SELECT count(*) AS n FROM enrolment."Enrolment_Documents" {clause}', params
    )
    total = counted[0]["n"] if counted else 0

    _, rows = _optional_rows(
        f'''SELECT id, "Learner_kind", "Learner_id", "Learner_name", "Doc_type",
                   "Doc_name", "Container", "Size_bytes", "Signed",
                   "Generated_at", "Learner_signed_at", "Employer_signed_at"
            FROM enrolment."Enrolment_Documents" {clause}
            ORDER BY "Generated_at" DESC NULLS LAST
            LIMIT %s OFFSET %s''',
        params + [size, (page - 1) * size],
    )
    _, type_rows = _optional_rows(
        'SELECT DISTINCT "Doc_type" FROM enrolment."Enrolment_Documents" '
        'WHERE "Doc_type" IS NOT NULL ORDER BY "Doc_type"'
    )

    return JsonResponse({
        "available": error is None,
        "error": error,
        "count": total,
        "page": page,
        "pageSize": size,
        "docTypes": [r["Doc_type"] for r in type_rows],
        "results": [{
            "id": str(r["id"]),
            "learnerKind": r["Learner_kind"],
            "learnerId": r["Learner_id"],
            "learnerName": r["Learner_name"],
            "docType": r["Doc_type"],
            "docName": r["Doc_name"],
            "container": r["Container"],
            "sizeBytes": r["Size_bytes"],
            "signed": bool(r["Signed"]),
            "generatedAt": _iso(r["Generated_at"]),
            "learnerSignedAt": _iso(r["Learner_signed_at"]),
            "employerSignedAt": _iso(r["Employer_signed_at"]),
        } for r in rows],
    })


@require_GET
@require_role(ROLE_ADMIN)
def report_drill(request):
    """Where one platform-report figure comes from: its query, and its rows.

    The report names a source table against every number. This answers the next
    question -- which records actually make it up -- by re-running the same
    predicate and returning a sample, alongside the SQL, so a figure can be
    checked by hand rather than taken on trust.

    Read-only by construction, and no request input reaches SQL: the metric key
    selects a fixed entry from DRILL_METRICS and the statement is assembled from
    that entry alone.
    """
    key = (request.GET.get("metric") or "").strip()
    spec = DRILL_METRICS.get(key)
    if not spec:
        return _error("Unknown metric.", 404, code="unknown_metric")

    count_sql = _drill_count_sql(spec)
    rows_sql = _drill_rows_sql(spec, DRILL_LIMIT)

    try:
        with transaction.atomic(using="enrolment"):
            with connections["enrolment"].cursor() as cur:
                cur.execute(count_sql)
                row = cur.fetchone()
                total = int(row[0]) if row and row[0] is not None else 0
            rows = _rows(rows_sql)
    except DatabaseError as exc:
        # The source table is absent on this database -- the same state the
        # report itself reports by dropping a section, so it is said plainly
        # rather than shown as an empty result.
        return JsonResponse({
            "metric": key,
            "label": spec["label"],
            "table": spec["table"],
            "available": False,
            "error": str(exc),
            "countSql": count_sql,
            "rowsSql": rows_sql,
        })

    return JsonResponse({
        "metric": key,
        "label": spec["label"],
        "table": spec["table"],
        "predicate": spec.get("predicate") or None,
        "note": spec.get("note"),
        "available": True,
        "total": total,
        "shown": len(rows),
        "limit": DRILL_LIMIT,
        "countSql": count_sql,
        "rowsSql": rows_sql,
        "columns": list(rows[0].keys()) if rows else [],
        "rows": [{k: _drill_value(v) for k, v in r.items()} for r in rows],
    })
