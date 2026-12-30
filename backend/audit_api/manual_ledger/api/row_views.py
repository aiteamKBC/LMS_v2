"""Create, edit, delete and bulk-save ledger rows, and auto-import a month.

Moved from audit_api/manual_ledger_views.py unchanged.
"""
import json
from old_otjh.service import ServiceError

from audit_api.db_source import resolve
from audit_api.last_audit_ledger_views import CONNECTION_ALIAS, _as_int, _connection, _dict_rows
from audit_api.manual_ledger.domain.ledger_rules import (
    _actor,
    _hours_completion_assignment,
    _month_label,
)
from audit_api.manual_ledger.domain.ledger_values import (
    ATTENDANCE_SESSION_HOURS,
    CATEGORIES,
    PATCHABLE_FIELDS,
    ROW_COLUMNS,
)
from audit_api.manual_ledger.domain.row_payloads import _row_payload
from audit_api.manual_ledger.domain.row_validation import (
    _parse_source_ref,
    _valid_date,
    _valid_hours,
    _valid_month,
    _valid_title,
    _validate_new_row,
    _validate_patch_values,
)
from audit_api.manual_ledger.infrastructure.import_candidates import (
    _assignment_import_values,
    _collect_import_candidates,
)
from audit_api.manual_ledger.infrastructure.ledger_documents import (
    _attach_assignment_evidence_docs,
    _documents_by_row,
)
from audit_api.manual_ledger.infrastructure.ledger_reads import (
    _activity_durations,
    _attendance_modules,
    _group_names,
    _load_learner,
    _month_is_signed_off,
)
from audit_api.manual_ledger.infrastructure.ledger_tables import (
    INSERT_ROW_PREFIX,
    INSERT_ROW_SQL,
    MANUAL_ROWS,
    ROW_VALUES_PLACEHOLDER,
    _ensure_manual_tables,
    _insert_params,
)
from django.db import DatabaseError, IntegrityError, connections, transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from learner_api.canonical_learning import profile_by_aptem


@csrf_exempt
def rows(request: HttpRequest) -> JsonResponse:
    """List/create/update/soft-delete the employee-arranged activity rows."""
    if request.method == "GET":
        try:
            aptem_id = _as_int(request.GET.get("aptem_id"), minimum=1)
        except (TypeError, ValueError):
            return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
        if aptem_id is None:
            return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
        month = (request.GET.get("month") or "").strip()
        conditions = ["aptem_id = %s", "deleted_at IS NULL"]
        params = [aptem_id]
        if month:
            conditions.append("month = %s")
            params.append(month)
        try:
            with _connection().cursor() as cursor:
                _ensure_manual_tables(cursor)
                cursor.execute(
                    f"""
                    SELECT {ROW_COLUMNS} FROM {MANUAL_ROWS}
                    WHERE {' AND '.join(conditions)}
                    ORDER BY activity_date NULLS LAST, id
                    """,
                    params,
                )
                row_data = _dict_rows(cursor)
                documents = _documents_by_row(
                    cursor, [int(row["id"]) for row in row_data
                             if row["category"] == "assignment"],
                )
                group_names = _group_names(cursor, [row.get("group_id") for row in row_data])
                attendance_modules = _attendance_modules(
                    cursor, [row.get("source_ref") for row in row_data
                             if row["category"] == "attendance"],
                )
                activity_durations = _activity_durations(
                    cursor, [row.get("activity_id") for row in row_data],
                )
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not read the manual ledger.", "details": str(error)},
                status=503,
            )
        items = [
            _row_payload(
                row,
                documents.get(int(row["id"])),
                source_course=group_names.get(row.get("group_id")),
                module=attendance_modules.get((row.get("source_ref") or "")[4:]),
                duration_minutes=activity_durations.get(row.get("activity_id")),
            )
            for row in row_data
        ]
        return JsonResponse({
            "aptem_id": aptem_id,
            "month": month or None,
            "count": len(items),
            "planned_sum": round(sum(item["planned_hours"] for item in items), 2),
            # Claimed hours = accepted rows only, matching the summary tiles.
            "actual_sum": round(sum(item["actual_hours"] for item in items if item["accepted"]), 2),
            "not_accepted_sum": round(sum(item["actual_hours"] for item in items if not item["accepted"]), 2),
            "rows": items,
        })

    if request.method not in {"POST", "PATCH", "DELETE"}:
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": "Request body must be JSON."}, status=400)

    if request.method == "POST":
        try:
            aptem_id = int(body.get("aptem_id"))
            month = _valid_month(body.get("month"))
            category = str(body.get("category") or "").strip().lower()
            if category not in CATEGORIES:
                raise ValueError(f"category must be one of: {', '.join(sorted(CATEGORIES))}")
            source_ref, group_id, activity_id = _parse_source_ref(category, body.get("source_ref"))
            title = _valid_title(body.get("title"))
            activity_date = _valid_date(body.get("activity_date"))
            planned = _valid_hours(body.get("planned_hours"), "planned_hours")
            actual = _valid_hours(body.get("actual_hours"), "actual_hours")
            timestamp_label = str(body.get("timestamp_label") or "").strip()[:100]
            completion_note = str(body.get("completion_note") or "").strip()[:200] or None
            accepted = body.get("accepted") is not False
        except (TypeError, ValueError) as error:
            return JsonResponse({"error": str(error) or "Invalid payload."}, status=400)
        try:
            with _connection().cursor() as cursor:
                learner = _load_learner(cursor, aptem_id)
                if not learner:
                    return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
                _ensure_manual_tables(cursor)
                cursor.execute(
                    f"""
                    INSERT INTO {MANUAL_ROWS} (
                        aptem_id, learner_id, month, category, source_ref,
                        group_id, activity_id, title, activity_date,
                        planned_hours, actual_hours, timestamp_label,
                        completion_note, accepted, created_by
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING {ROW_COLUMNS}
                    """,
                    [
                        aptem_id, learner.get("learner_id"), month, category,
                        source_ref, group_id, activity_id, title, activity_date,
                        planned, actual, timestamp_label, completion_note,
                        accepted, _actor(body.get("created_by")),
                    ],
                )
                created = _dict_rows(cursor)[0]
        except IntegrityError:
            return JsonResponse(
                {"error": f"This activity is already on the learner's {_month_label(month)} report."},
                status=409,
            )
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not save the manual row.", "details": str(error)},
                status=503,
            )
        return JsonResponse(_row_payload(created), status=201)

    try:
        row_id = int(body.get("id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "id (int) is required"}, status=400)

    if request.method == "DELETE":
        try:
            with _connection().cursor() as cursor:
                _ensure_manual_tables(cursor)
                cursor.execute(
                    f"""
                    UPDATE {MANUAL_ROWS}
                    SET deleted_at = now(), updated_at = now(), updated_by = %s
                    WHERE id = %s AND deleted_at IS NULL
                    """,
                    [_actor(body.get("updated_by")), row_id],
                )
                if cursor.rowcount == 0:
                    return JsonResponse({"error": "Manual row was not found."}, status=404)
        except DatabaseError as error:
            return JsonResponse(
                {"error": "Could not delete the manual row.", "details": str(error)},
                status=503,
            )
        return JsonResponse({"ok": True, "id": row_id})

    # PATCH
    patch = body.get("patch")
    if not isinstance(patch, dict) or not patch:
        return JsonResponse({"error": "patch (object) is required"}, status=400)
    unknown = set(patch) - PATCHABLE_FIELDS
    if unknown:
        return JsonResponse(
            {"error": f"patch cannot change: {', '.join(sorted(unknown))}",
             "editable": sorted(PATCHABLE_FIELDS)},
            status=400,
        )
    try:
        values = {}
        if "title" in patch:
            values["title"] = _valid_title(patch["title"])
        if "activity_date" in patch:
            values["activity_date"] = _valid_date(patch["activity_date"])
        if "month" in patch:
            values["month"] = _valid_month(patch["month"])
        if "planned_hours" in patch:
            values["planned_hours"] = _valid_hours(patch["planned_hours"], "planned_hours")
        if "actual_hours" in patch:
            values["actual_hours"] = _valid_hours(patch["actual_hours"], "actual_hours")
        if "timestamp_label" in patch:
            values["timestamp_label"] = str(patch["timestamp_label"] or "").strip()[:100]
        if "accepted" in patch:
            values["accepted"] = bool(patch["accepted"])
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)
    assignments = ", ".join(f"{field} = %s" for field in values)
    note_sql, note_params = _hours_completion_assignment(values)
    try:
        with _connection().cursor() as cursor:
            _ensure_manual_tables(cursor)
            cursor.execute(
                f"""
                UPDATE {MANUAL_ROWS}
                SET {assignments}{note_sql}, updated_by = %s, updated_at = now()
                WHERE id = %s AND deleted_at IS NULL
                RETURNING {ROW_COLUMNS}
                """,
                [*values.values(), *note_params, _actor(body.get("updated_by")), row_id],
            )
            updated = _dict_rows(cursor)
            if not updated:
                return JsonResponse({"error": "Manual row was not found."}, status=404)
            documents = _documents_by_row(cursor, [row_id])
    except IntegrityError:
        return JsonResponse(
            {"error": "The learner already has this activity on that month's report."},
            status=409,
        )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not update the manual row.", "details": str(error)},
            status=503,
        )
    return JsonResponse(_row_payload(updated[0], documents.get(row_id)))


@csrf_exempt
def rows_auto_import(request: HttpRequest) -> JsonResponse:
    """Fill one learner-month with everything the sources already hold, so the
    journal opens pre-arranged and the employee only adds what is missing.

    Inserted per month: every register attendance session (attended
    2.5h/2.5h, absent 2.5h/0h), EVERY LMS activity dated inside the month —
    completed or not, the row's completion note carries the learner's real
    state (0h/0h — hours stay the employee's call) — and the learner's
    completed Aptem assignments (hours from the source).

    Idempotent by design: a source_ref ever filed for the month — even one the
    employee later deleted — is never re-inserted, so deletions stay
    respected; the live unique index guards races on top. Signed-off months
    and months past the ledger cap are left untouched.
    """
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        body = json.loads(request.body or b"{}")
        aptem_id = int(body.get("aptem_id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    try:
        month = _valid_month(body.get("month"))
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)
    actor = _actor(body.get("created_by")) or "auto-import"

    if _month_is_signed_off(aptem_id, month):
        return JsonResponse({
            "ok": True, "aptem_id": aptem_id, "month": month,
            "attendance_source": None, "created": 0, "skipped_existing": 0,
            "locked": True,
        })

    alias = resolve(CONNECTION_ALIAS)
    created = skipped_existing = 0
    attendance_source = None
    try:
        with transaction.atomic(using=alias):
            with connections[alias].cursor() as cursor:
                learner = _load_learner(cursor, aptem_id)
                if not learner:
                    return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
                from learner_api.finalization_locks import lock_scopes
                canonical_owner = profile_by_aptem(aptem_id, cursor=cursor)
                learner['learner_id'] = canonical_owner['id']
                lock_scopes(cursor, [(canonical_owner['id'], month)])
                candidates = _collect_import_candidates(cursor, aptem_id, month, learner)
                attendance_source = candidates["attendance_source"]

                pending = []
                for item in candidates["attendance"]:
                    pending.append({
                        "month": month,
                        "category": "attendance",
                        "source_ref": item["source_ref"],
                        "group_id": None,
                        "activity_id": None,
                        "title": _valid_title(item["title"]),
                        "activity_date": _valid_date(item["activity_date"]),
                        "planned_hours": ATTENDANCE_SESSION_HOURS,
                        "actual_hours": ATTENDANCE_SESSION_HOURS if item["attended"] else 0.0,
                        "timestamp_label": item["timestamp_label"],
                        "completion_note": None,
                        "accepted": True,
                    })
                for item in candidates["activities"]:
                    date_iso = item.get("activity_date") or ""
                    if not date_iso.startswith(month):
                        continue
                    # Only what the learner actually COMPLETED is filed
                    # automatically. Activities the LMS shows as unfinished stay
                    # out of the report and remain offered in "Add" → Retrieve,
                    # so filing them is always the employee's own decision.
                    if item["completion"]["state"] != "completed":
                        continue
                    pending.append({
                        "month": month,
                        "category": item["category"],
                        "source_ref": item["source_ref"],
                        "group_id": item.get("group_id"),
                        "activity_id": item.get("activity_id"),
                        "title": _valid_title(item["title"]),
                        "activity_date": _valid_date(date_iso),
                        "planned_hours": 0.0,
                        "actual_hours": 0.0,
                        "timestamp_label": "input",
                        "completion_note": item["completion"]["state"],
                        "accepted": True,
                    })
                pending.extend(_assignment_import_values(aptem_id, month))

                # Refs ever filed for this learner — deleted rows included, ANY
                # month — stay out: re-adding what an employee removed would
                # undo their work, and a row moved onto another month must not
                # reappear in its source-date month as a duplicate.
                cursor.execute(
                    f"""
                    SELECT source_ref FROM {MANUAL_ROWS}
                    WHERE aptem_id = %s AND source_ref IS NOT NULL
                    """,
                    [aptem_id],
                )
                ever_filed = {row[0] for row in cursor.fetchall()}

                seen = set()
                batch = []
                for values in pending:
                    ref = values["source_ref"]
                    if ref in ever_filed or ref in seen:
                        skipped_existing += 1
                        continue
                    seen.add(ref)
                    batch.append(values)
                if batch:
                    # One multi-VALUES statement: a month is dozens of rows and
                    # the database is remote, so per-row round trips dominate.
                    params = []
                    for values in batch:
                        params.extend(_insert_params(aptem_id, learner.get("learner_id"), values, actor))
                    cursor.execute(
                        INSERT_ROW_PREFIX
                        + ", ".join([ROW_VALUES_PLACEHOLDER] * len(batch))
                        + """
                        ON CONFLICT (aptem_id, month, source_ref)
                            WHERE deleted_at IS NULL AND source_ref IS NOT NULL
                            DO NOTHING
                        """,
                        params,
                    )
                    created = cursor.rowcount
                    skipped_existing += len(batch) - created
                # Keep UNTOUCHED assignment rows in step with the source:
                # status, submission time and hours refresh on every open.
                # "Untouched" = never edited by a human (updated_at still equals
                # created_at); the refresh deliberately leaves updated_at alone
                # so the row stays refreshable, and any employee edit freezes it.
                for values in pending:
                    if values["category"] != "assignment":
                        continue
                    cursor.execute(
                        f"""
                        UPDATE {MANUAL_ROWS}
                        SET completion_note = %s, activity_time = %s,
                            planned_hours = %s, actual_hours = %s,
                            updated_by = 'auto-refresh'
                        WHERE aptem_id = %s AND month = %s AND source_ref = %s
                          AND deleted_at IS NULL
                          AND (updated_by IS NULL OR updated_by = 'auto-refresh')
                          AND updated_at = created_at
                          AND (completion_note IS DISTINCT FROM %s
                               OR activity_time IS DISTINCT FROM %s::time
                               OR planned_hours IS DISTINCT FROM %s::numeric
                               OR actual_hours IS DISTINCT FROM %s::numeric)
                        """,
                        [
                            values["completion_note"], values.get("activity_time"),
                            values["planned_hours"], values["actual_hours"],
                            aptem_id, month, values["source_ref"],
                            values["completion_note"], values.get("activity_time"),
                            values["planned_hours"], values["actual_hours"],
                        ],
                    )
                # Give every assignment row its Azure-mirrored evidence files
                # as documents (also heals rows filed before this feature).
                _attach_assignment_evidence_docs(cursor, aptem_id, month)
    except ServiceError as error:
        return JsonResponse({"error": str(error), "code": error.code}, status=error.status)
    except IntegrityError as error:
        return JsonResponse(
            {"error": "The auto-import collided with an existing row.", "details": str(error)},
            status=409,
        )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not auto-import the month.", "details": str(error)},
            status=503,
        )
    return JsonResponse({
        "ok": True,
        "aptem_id": aptem_id,
        "month": month,
        "attendance_source": attendance_source,
        "created": created,
        "skipped_existing": skipped_existing,
        "locked": False,
    })


@csrf_exempt
def rows_bulk(request: HttpRequest) -> JsonResponse:
    """Persist the journal's draft in one transaction: creates (retrieved or
    typed rows), whitelisted updates and soft deletes together.  Creates that
    collide with the live unique (aptem_id, month, source_ref) guard are
    skipped and reported rather than failing the batch."""
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        body = json.loads(request.body or b"{}")
        aptem_id = int(body.get("aptem_id"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "aptem_id (int) is required"}, status=400)
    actor = _actor(body.get("updated_by") or body.get("created_by"))
    creates = body.get("creates") or []
    updates = body.get("updates") or []
    deletes = body.get("deletes") or []
    if not isinstance(creates, list) or not isinstance(updates, list) or not isinstance(deletes, list):
        return JsonResponse({"error": "creates, updates and deletes must be lists"}, status=400)

    validated_creates = []
    try:
        for index, item in enumerate(creates):
            values = _validate_new_row(item)
            validated_creates.append((str(item.get("key") or f"create-{index}"), values))
        validated_updates = []
        for item in updates:
            row_id = int(item.get("id"))
            validated_updates.append((row_id, _validate_patch_values(item.get("patch"))))
        delete_ids = [int(value) for value in deletes]
    except (TypeError, ValueError) as error:
        return JsonResponse({"error": str(error) or "Invalid payload."}, status=400)

    alias = resolve(CONNECTION_ALIAS)
    created, skipped, missing, conflicts = [], [], [], []
    updated_count = deleted_count = 0
    try:
        with transaction.atomic(using=alias):
            with connections[alias].cursor() as cursor:
                learner = _load_learner(cursor, aptem_id)
                if not learner:
                    return JsonResponse({"error": f"no Aptem learner {aptem_id}"}, status=404)
                _ensure_manual_tables(cursor)
                from learner_api.finalization_locks import lock_scopes
                canonical_owner = profile_by_aptem(aptem_id, cursor=cursor)
                learner['learner_id'] = canonical_owner['id']
                affected_ids = sorted(set(delete_ids + [row_id for row_id, _ in validated_updates]))
                cursor.execute(f'SELECT learner_id,month FROM {MANUAL_ROWS} WHERE aptem_id=%s AND id=ANY(%s)',
                               [aptem_id, affected_ids])
                original_scopes = sorted(cursor.fetchall())
                scopes = list(original_scopes)
                scopes.extend((int(learner['learner_id']), values['month']) for _, values in validated_creates)
                scopes.extend((int(learner['learner_id']), values['month']) for _, values in validated_updates if 'month' in values)
                lock_scopes(cursor, scopes)
                cursor.execute(f'SELECT learner_id,month FROM {MANUAL_ROWS} WHERE aptem_id=%s AND id=ANY(%s)',
                               [aptem_id, affected_ids])
                if sorted(cursor.fetchall()) != original_scopes:
                    raise ServiceError('Journal scope changed. Reload before saving.', 'record_changed', 409)
                for key, values in validated_creates:
                    cursor.execute(
                        INSERT_ROW_SQL
                        + f"""
                        ON CONFLICT (aptem_id, month, source_ref)
                            WHERE deleted_at IS NULL AND source_ref IS NOT NULL
                            DO NOTHING
                        RETURNING {ROW_COLUMNS}
                        """,
                        _insert_params(aptem_id, learner.get("learner_id"), values, actor),
                    )
                    inserted = _dict_rows(cursor)
                    if inserted:
                        created.append({"key": key, "row": _row_payload(inserted[0])})
                    else:
                        skipped.append({"key": key, "source_ref": values["source_ref"]})
                for row_id, values in validated_updates:
                    if not values:
                        continue
                    if "month" in values:
                        # Moving a sourced row onto a month that already lists
                        # the same source_ref would trip the live unique index
                        # and roll back the whole save — skip it and report it
                        # instead, so the rest of the draft still lands.
                        cursor.execute(
                            f"""
                            SELECT 1 FROM {MANUAL_ROWS} other
                            WHERE other.aptem_id = %s AND other.month = %s
                              AND other.deleted_at IS NULL AND other.id <> %s
                              AND other.source_ref IS NOT NULL
                              AND other.source_ref = (
                                  SELECT source_ref FROM {MANUAL_ROWS} WHERE id = %s
                              )
                            """,
                            [aptem_id, values["month"], row_id, row_id],
                        )
                        if cursor.fetchone():
                            conflicts.append(row_id)
                            continue
                    assignments = ", ".join(f"{field} = %s" for field in values)
                    note_sql, note_params = _hours_completion_assignment(values)
                    cursor.execute(
                        f"""
                        UPDATE {MANUAL_ROWS}
                        SET {assignments}{note_sql}, updated_by = %s, updated_at = now()
                        WHERE id = %s AND aptem_id = %s AND deleted_at IS NULL
                        """,
                        [*values.values(), *note_params, actor, row_id, aptem_id],
                    )
                    if cursor.rowcount:
                        updated_count += 1
                    else:
                        missing.append(row_id)
                if delete_ids:
                    cursor.execute(
                        f"""
                        UPDATE {MANUAL_ROWS}
                        SET deleted_at = now(), updated_at = now(), updated_by = %s
                        WHERE id = ANY(%s) AND aptem_id = %s AND deleted_at IS NULL
                        """,
                        [actor, delete_ids, aptem_id],
                    )
                    deleted_count = cursor.rowcount
                # Attach Azure evidence documents to any newly saved Aptem
                # assignment rows, month by month (refs look like asg:<id>).
                for month in sorted({values["month"] for _, values in validated_creates
                                     if str(values.get("source_ref") or "").startswith("asg:")}):
                    _attach_assignment_evidence_docs(cursor, aptem_id, month)
    except ServiceError as error:
        return JsonResponse({"error": str(error), "code": error.code}, status=error.status)
    except IntegrityError as error:
        return JsonResponse(
            {"error": "A change collided with an existing row.", "details": str(error)},
            status=409,
        )
    except DatabaseError as error:
        return JsonResponse(
            {"error": "Could not save the journal changes.", "details": str(error)},
            status=503,
        )
    return JsonResponse({
        "ok": True,
        "created": created,
        "skipped": skipped,
        "updated": updated_count,
        "deleted": deleted_count,
        "missing": missing,
        "conflicts": conflicts,
    })
