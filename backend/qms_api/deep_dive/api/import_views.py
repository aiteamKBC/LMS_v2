"""Deep Dive workbook import and monthly sync endpoints."""
from django.db import DatabaseError, IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from login.permissions import staff_only
from qms_api.deep_dive.api.request_values import _actor, _body
from qms_api.deep_dive.application.monthly_sync import _sync_created_users
from qms_api.deep_dive.domain.record_fields import _raw_text, _text
from qms_api.deep_dive.domain.record_payload import _serialize
from qms_api.deep_dive.infrastructure.learner_context import _lms_context, _reviewer_names
from qms_api.deep_dive.infrastructure.learner_matching import _lms_matches
from qms_api.models import DeepDiveRecord


@csrf_exempt
@staff_only(writes_only=True)
def deep_dive_import(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        payload = _body(request)
        source_file_name = _text(payload.get("sourceFileName"), 255)
        source_file_hash = _text(payload.get("sourceFileHash"), 64)
        records = payload.get("records")
        if not isinstance(records, list) or len(records) > 10000:
            raise ValueError("Deep Dive import must contain between 1 and 10,000 rows.")
        if not records:
            raise ValueError("Deep Dive import contains no learner rows.")
        normalized = []
        for row in records:
            if not isinstance(row, dict):
                continue
            identity = _text(row.get("identityKey"), 255)
            full_name = _text(row.get("fullName"), 511)
            if not identity or not full_name:
                continue
            normalized.append({
                "identityKey": identity, "sourceSheet": _text(row.get("sourceSheet"), 128),
                "sourceRow": row.get("sourceRow"), "firstName": _text(row.get("firstName")),
                "surname": _text(row.get("surname")), "fullName": full_name,
                "dateOfBirth": _text(row.get("dateOfBirth"), 32), "uln": _text(row.get("uln"), 64),
                "qualification": _text(row.get("qualification")), "level": _text(row.get("level"), 64),
                "startDate": _text(row.get("startDate"), 32), "practicalEndDate": _text(row.get("practicalEndDate"), 32),
                "apprenticeshipEndDate": _text(row.get("apprenticeshipEndDate"), 32),
                "plannedGatewayDate": _text(row.get("plannedGatewayDate"), 32), "plannedEpaDate": _text(row.get("plannedEpaDate"), 32),
                "observer": _text(row.get("observer")) or _raw_text(row.get("raw"), "observer", "Observer"),
                "reviewedBy": _text(row.get("reviewedBy")) or _raw_text(row.get("raw"), "reviewedBy", "reviewed by", "Reviewed by", "reviewer"),
                "notes": _text(row.get("notes"), 10000) or _raw_text(row.get("raw"), "notes", "Notes", "note", "Note"),
                "raw": row.get("raw") if isinstance(row.get("raw"), dict) else {},
                "reference": _text(row.get("reference")), "email": _text(row.get("email")),
            })
        if not normalized:
            raise ValueError("Deep Dive import contains no usable learner rows.")
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)

    matches = _lms_matches(normalized)
    actor = _actor(request)
    saved = []
    try:
        with transaction.atomic():
            for row in normalized:
                values = {
                    "source_file_name": source_file_name, "source_file_hash": source_file_hash,
                    "source_sheet": row["sourceSheet"], "source_row": row["sourceRow"],
                    "lms_learner_id": matches.get(row["identityKey"]), "first_name": row["firstName"],
                    "surname": row["surname"], "full_name": row["fullName"], "date_of_birth": row["dateOfBirth"],
                    "uln": row["uln"], "qualification": row["qualification"], "level": row["level"],
                    "start_date": row["startDate"], "practical_end_date": row["practicalEndDate"],
                    "apprenticeship_end_date": row["apprenticeshipEndDate"], "planned_gateway_date": row["plannedGatewayDate"],
                    "planned_epa_date": row["plannedEpaDate"], "raw": row["raw"], "updated_by": actor,
                }
                # A workbook without these optional QMS columns must not erase
                # review ownership that was entered in the detail editor.
                if row["observer"]:
                    values["observer"] = row["observer"]
                if row["reviewedBy"]:
                    values["reviewed_by"] = row["reviewedBy"]
                if row["notes"]:
                    values["notes"] = row["notes"]
                record, created = DeepDiveRecord.objects.update_or_create(identity_key=row["identityKey"], defaults=values)
                if not created:
                    record.version += 1
                    record.save(update_fields=["version", "updated_at", "updated_by", *values.keys()])
                saved.append(record)
    except DatabaseError:
        return JsonResponse({"error": "Deep Dive rows could not be saved."}, status=502)
    context = _lms_context(row.lms_learner_id for row in saved)
    reviewer_names = _reviewer_names(saved)
    return JsonResponse({"count": len(saved), "matched": sum(1 for row in saved if row.lms_learner_id is not None), "records": [_serialize(row, context, reviewer_names) for row in saved]})


@csrf_exempt
@staff_only(writes_only=True)
def deep_dive_sync(request):
    """Keep the monthly Created_users batch at 30 learners of any status.

    This copies existing learner rows into Deep Dive only. It never creates or
    changes an enrolment user, and the identity key makes retries idempotent.
    """
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    month_key = timezone.localdate().strftime("%Y-%m")
    try:
        run, added, remaining, complete = _sync_created_users(month_key, _actor(request))
    except IntegrityError:
        return JsonResponse({"error": f"Deep Dive sync already ran for {month_key}.", "month": month_key}, status=409)
    except DatabaseError:
        return JsonResponse({"error": "Learner or ILR data could not be read, or Deep Dive rows could not be saved."}, status=502)
    if complete:
        return JsonResponse({"error": f"Deep Dive already has 30 learners for {month_key}.", "month": month_key, "added": run.added_count}, status=409)
    context = _lms_context(record.lms_learner_id for record in added)
    reviewer_names = _reviewer_names(added)
    return JsonResponse({"month": month_key, "added": len(added), "remaining": remaining, "records": [_serialize(record, context, reviewer_names) for record in added], "runId": run.id})
