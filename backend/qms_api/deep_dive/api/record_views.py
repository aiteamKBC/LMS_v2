"""Deep Dive record list, summaries, ILR contact and detail endpoints."""
from django.db import DatabaseError
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from login.permissions import staff_only
from qms_api.deep_dive.api.request_values import _actor, _body
from qms_api.deep_dive.domain.record_fields import (
    EDITABLE_FIELDS,
    FIELD_MAP,
    _bil_overrides,
    _operational_overrides,
    _text,
)
from qms_api.deep_dive.domain.record_payload import _serialize
from qms_api.deep_dive.infrastructure.ilr_reads import _ilr_contact
from qms_api.deep_dive.infrastructure.learner_context import (
    _lms_context,
    _lms_summary_context,
    _reviewer_names,
)
from qms_api.deep_dive.infrastructure.learner_matching import _directory_rows_for_records
from qms_api.models import DeepDiveRecord


@staff_only()
def deep_dive_records(request):
    if request.method != "GET":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        rows = list(DeepDiveRecord.objects.all()[:10000])
        context = _lms_context(row.lms_learner_id for row in rows)
        reviewer_names = _reviewer_names(rows)
    except DatabaseError:
        return JsonResponse({"error": "Deep Dive records could not be loaded."}, status=502)
    return JsonResponse({"count": len(rows), "records": [_serialize(row, context, reviewer_names) for row in rows]})


@staff_only()
def deep_dive_record_summaries(request):
    if request.method != "GET":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        rows = list(DeepDiveRecord.objects.all()[:10000])
        context = _lms_summary_context(row.lms_learner_id for row in rows)
        reviewer_names = _reviewer_names(rows)
        learners = _directory_rows_for_records(rows)
    except DatabaseError:
        return JsonResponse({"error": "Deep Dive records could not be loaded."}, status=502)
    return JsonResponse({"count": len(rows), "records": [
        {**_serialize(row, context, reviewer_names), "lmsLearner": learners.get(str(row.id))} for row in rows
    ]})


@staff_only()
def deep_dive_ilr_contact(request, record_id):
    if request.method != "GET":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        record = DeepDiveRecord.objects.get(pk=record_id)
        contact = _ilr_contact(record)
    except DeepDiveRecord.DoesNotExist:
        return JsonResponse({"error": "Deep Dive record not found."}, status=404)
    except DatabaseError:
        return JsonResponse({"error": "ILR contact details could not be loaded."}, status=502)
    return JsonResponse(contact)


@csrf_exempt
@staff_only()
def deep_dive_record_detail(request, record_id):
    try:
        record = DeepDiveRecord.objects.get(pk=record_id)
    except DeepDiveRecord.DoesNotExist:
        return JsonResponse({"error": "Deep Dive record not found."}, status=404)
    if request.method == "GET":
        context = _lms_context([record.lms_learner_id], include_review_calendar=True)
        return JsonResponse({"record": _serialize(record, context, _reviewer_names([record]))})
    if request.method != "PATCH":
        return JsonResponse({"error": "Method not allowed."}, status=405)
    try:
        payload = _body(request)
        expected_version = int(payload.get("expectedVersion", record.version))
        if expected_version != record.version:
            return JsonResponse({"error": "This Deep Dive record changed in another window. Reload it before saving."}, status=409)
        if payload.get("markReviewed") is True:
            record.reviewed_by = _actor(request)
            record.reviewed_at = timezone.now()
            record.version += 1
            record.updated_by = record.reviewed_by
            record.save(update_fields=["reviewed_by", "reviewed_at", "version", "updated_by", "updated_at"])
            context = _lms_context([record.lms_learner_id], include_review_calendar=True)
            return JsonResponse({"record": _serialize(record, context, _reviewer_names([record]))})
        updates = {
            FIELD_MAP[key]: _text(payload[key], 10000 if key == "notes" else 511 if key == "fullName" else 255)
            for key in EDITABLE_FIELDS
            if key in payload
        }
        if "operational" in payload:
            updates["operational_overrides"] = _operational_overrides(payload["operational"])
            existing_compliance = (record.operational_overrides or {}).get("compliance")
            if isinstance(existing_compliance, dict):
                updates["operational_overrides"]["compliance"] = dict(existing_compliance)
        if "bilRecord" in payload:
            updates["operational_overrides"] = _bil_overrides(
                updates.get("operational_overrides", record.operational_overrides), payload["bilRecord"],
            )
        if not updates:
            return JsonResponse({"error": "No editable Deep Dive fields were supplied."}, status=400)
        for attr, value in updates.items():
            setattr(record, attr, value)
        record.version += 1
        record.updated_by = _actor(request)
        record.save(update_fields=[*updates.keys(), "version", "updated_by", "updated_at"])
    except (ValueError, TypeError):
        return JsonResponse({"error": "The edit payload is invalid."}, status=400)
    except DatabaseError:
        return JsonResponse({"error": "Deep Dive record could not be saved."}, status=502)
    context = _lms_context([record.lms_learner_id], include_review_calendar=True)
    return JsonResponse({"record": _serialize(record, context, _reviewer_names([record]))})
