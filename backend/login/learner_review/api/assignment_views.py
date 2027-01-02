"""A scoped learner's legacy and audit assignments, their marking and documents, and submissions.

Moved from login/advanced_admin.py unchanged.
"""
import json
from zoneinfo import ZoneInfo

from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_ADVANCED_ADMIN
from login.learner_review.domain.review_values import _admin_marking_submission, _json_data
from login.learner_review.infrastructure.assignment_evidence import (
    _ASSIGNMENT_CHECK_SQL,
    _FILE_ASSIGNMENT_EVIDENCE_SQL,
    _MISC_ASSIGNMENT_EVIDENCE_SQL,
    _assignment_evidence,
)
from login.learner_review.infrastructure.learner_scope import _profile_in_scope
from login.permissions import require_access


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_legacy_assignments(request, profile_id):
    """Classified Aptem assessments remain in their original Azure source."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'items': []})
    from learner_api.legacy_assignments import classified_rows, classified_submission
    from learner_api.legacy_marking import reviews_for_evidence

    try:
        rows = classified_rows('commercial', profile.enrolment_id)
        marks = reviews_for_evidence(profile.aptem_id, [row['evidence_id'] for row in rows])
    except DatabaseError:
        return JsonResponse({'error': 'Historical assessments are unavailable.'}, status=503)
    items = []
    for row in rows:
        item = classified_submission(row, 'commercial', profile.enrolment_id)
        item['legacyAssignment']['lmsReviews'] = marks.get(int(row['evidence_id']), [])
        items.append(item)
    response = JsonResponse({'items': items})
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_audit_assignments(request, profile_id):
    """Assignment check records and Misc File uploads grouped by month."""
    try:
        profile = _profile_in_scope(profile_id)
        if profile is None:
            return JsonResponse({'error': 'Learner not found.'}, status=404)
        with connections['enrolment'].cursor() as cursor:
            cursor.execute(f'''select a.id, a.title, a.assignment_month,
                       a.source_due_date,
                       coalesce(a.source_data->>'Category', a.source_data->>'category',
                                a.source_data->>'type', a.source_data->>'kind'),
                       a.source_data->>'categoryCode', a.source_data->>'activityId',
                       coalesce(a.source_data->>'evidence_id', a.source_data->>'EvidenceId'),
                       a.source_data->>'calendar_month', a.evidence_links
                from "Last_audit".assigments_check a
                where a.aptem_id = %s and {_ASSIGNMENT_CHECK_SQL}
                order by a.id''', [profile.aptem_id])
            check_rows = [{
                'id': row[0], 'title': row[1], 'assignment_month': row[2],
                'source_due_date': row[3], 'category': row[4],
                'category_code': row[5], 'activity_id': row[6],
                'evidence_id': row[7], 'calendar_month': row[8],
                'evidence_links': _json_data(row[9]),
            } for row in cursor.fetchall()]
            cursor.execute(f'''select e.evidence_id, e.component_id
                    from fetching_evidence.evidence_items e
                    where e.learner_id = %s and {_FILE_ASSIGNMENT_EVIDENCE_SQL}''',
                           [profile.aptem_id])
            component_by_evidence = {
                evidence_id: component_id for evidence_id, component_id
                in cursor.fetchall()
            }
            from login.assignment_check import group_assignment_records
            check_groups = group_assignment_records(check_rows, component_by_evidence)
            component_ids = sorted({group['linkedComponentId'] for group in check_groups
                                    if group['linkedComponentId'] is not None})
            evidence_ids = sorted({evidence_id for group in check_groups
                                   for evidence_id in group['evidenceIds']})
            cursor.execute(f'''select e.evidence_id, e.component_id, e.evidence_name,
                           e.evidence_status, e.submission_date, e.completed_date,
                           e.feedbacks, nullif(btrim(e.file_blob), '') is not null,
                           nullif(btrim(e.report_blob), '') is not null, e.note_content,
                           coalesce(v.admin_verified_ksb_codes, k.verified_ksb_codes, '[]'::jsonb),
                           e.spent_time, e.component_name,
                           ({_MISC_ASSIGNMENT_EVIDENCE_SQL}),
                           h.seconds, h.extraction_status
                    from fetching_evidence.evidence_items e
                    left join login."Advanced_admin_report_hours" h
                      on h.evidence_id = e.evidence_id
                     and h.report_hash = md5(e.report_blob)
                    left join lateral (
                        select r.verified_ksb_codes
                        from fetching_evidence.assignment_classification_results r
                        where r.learner_id = e.learner_id
                          and r.component_id = e.component_id
                          and r.evidence_id = e.evidence_id
                        order by r.run_id desc limit 1
                    ) k on true
                    left join lateral (
                        select evaluation->'admin_verified_ksb_codes' as admin_verified_ksb_codes
                        from fetching_evidence.assignment_classification_evaluations v
                        where v.learner_id = e.learner_id
                          and v.component_id = e.component_id
                          and v.evidence_id = e.evidence_id
                        order by v.run_id desc, v.id desc limit 1
                    ) v on true
                    where e.learner_id = %s
                      and {_FILE_ASSIGNMENT_EVIDENCE_SQL}
                      and (e.component_id = any(%s::bigint[])
                           or e.evidence_id = any(%s::bigint[])
                           or {_MISC_ASSIGNMENT_EVIDENCE_SQL})
                    order by e.submission_date desc nulls last, e.evidence_id desc''',
                    [profile.aptem_id, component_ids, evidence_ids])
            evidence_rows = cursor.fetchall()
            cursor.execute('''select component_id, planned_hours, actual_hours,
                                  assignment_month
                    from "Last_audit".learner_assignments
                    where aptem_id = %s and component_id = any(%s::bigint[])''',
                           [profile.aptem_id, component_ids])
            hours_by_component = {row[0]: row[1:] for row in cursor.fetchall()}
            check_ids = sorted({record_id for group in check_groups
                                for record_id in group['sourceRecordIds']})
            cursor.execute('''select check_record_id, decision, feedback, reviewed_by, reviewed_at
                from login."Advanced_admin_assignment_check_marks"
                where aptem_id=%s and check_record_id=any(%s::bigint[])
                order by reviewed_at, id''', [str(profile.aptem_id), check_ids])
            source_mark_rows = cursor.fetchall()
        from learner_api.legacy_marking import reviews_for_evidence
        marks = reviews_for_evidence(profile.aptem_id, [row[0] for row in evidence_rows])
    except (KeyError, DatabaseError):
        return JsonResponse({'error': 'Assignment records are unavailable.'}, status=503)

    evidence_by_component = {}
    evidence_by_id = {}
    misc_files = []
    source_marks = {}
    for record_id, decision, feedback, reviewed_by, reviewed_at in source_mark_rows:
        source_marks.setdefault(record_id, []).append({
            'decision': decision, 'feedback': feedback,
            'reviewedBy': reviewed_by, 'reviewedAt': reviewed_at.isoformat(),
        })
    for (evidence_id, component_id, name, status, submitted, completed,
         feedbacks, has_file, has_report, note, verified_codes,
         spent_time, component_name, is_misc, report_seconds, report_status) in evidence_rows:
        codes = _json_data(verified_codes)
        original_feedbacks = _json_data(feedbacks)
        evidence = {
            'id': evidence_id, 'name': name or '', 'status': status or '',
            'submittedAt': submitted.isoformat() if submitted else None,
            'completedAt': completed.isoformat() if completed else None,
            'feedbacks': original_feedbacks if isinstance(original_feedbacks, list) else [],
            'hasFile': has_file, 'hasReport': has_report, 'note': note or '',
            'verifiedKsbCodes': [code for code in codes if isinstance(code, str)] if isinstance(codes, list) else [],
            'reviews': marks.get(evidence_id, []),
        }
        evidence_by_component.setdefault(component_id, []).append((evidence, spent_time))
        evidence_by_id[evidence_id] = (evidence, spent_time)
        if is_misc:
            misc_files.append((evidence, component_id, component_name, submitted or completed,
                               report_seconds, report_status))
    items = []
    for group in check_groups:
        linked_component = group['linkedComponentId']
        linked = list(evidence_by_component.get(linked_component, [])) if linked_component else []
        known_ids = {evidence['id'] for evidence, _ in linked}
        for evidence_id in group['evidenceIds']:
            if evidence_id in evidence_by_id and evidence_id not in known_ids:
                linked.append(evidence_by_id[evidence_id])
                known_ids.add(evidence_id)
        accepted = [(evidence, minutes) for evidence, minutes in linked
                    if evidence['status'].strip().lower() == 'accepted']
        planned, actual, old_month = hours_by_component.get(linked_component, (None, None, None))
        if actual is None:
            recorded_minutes = [float(minutes) for _, minutes in accepted if minutes is not None]
            actual = sum(recorded_minutes) / 60 if recorded_minutes else None
        month = old_month.strftime('%Y-%m') if old_month else group['month']
        source_reviews = [review for record_id in group['sourceRecordIds']
                          for review in source_marks.get(record_id, [])]
        source_accepted = bool(source_reviews and
                               source_reviews[-1]['decision'] == 'accepted' and
                               group['sourceMarkId'] is not None)
        items.append({
            'componentId': group['componentId'], 'rowId': group['rowId'],
            'name': group['name'], 'type': 'Assignment', 'month': month,
            'monthSource': 'audit',
            'status': 'Completed' if accepted or source_accepted else
                      linked[0][0]['status'] if linked else 'Planned',
            'plannedHours': float(planned) if planned is not None else None,
            'actualHours': float(actual) if actual is not None else None,
            'evidence': [evidence for evidence, _ in linked],
            'sourceFiles': group['sourceFiles'],
            'sourceMarkId': group['sourceMarkId'],
            'sourceReviews': source_reviews,
        })
    linked_ids = {evidence['id'] for item in items for evidence in item['evidence']}
    misc_groups = {}
    for evidence, component_id, component_name, upload_date, report_seconds, report_status in misc_files:
        if evidence['id'] in linked_ids:
            continue
        month = (upload_date.astimezone(ZoneInfo('Europe/London')).strftime('%Y-%m')
                 if upload_date else None)
        title = (component_name or '').strip() or 'Miscellaneous'
        key = (month, title.casefold())
        group = misc_groups.setdefault(key, {
            'componentId': component_id or evidence['id'],
            'rowId': f'misc:{month or "undated"}:{component_id or evidence["id"]}',
            'name': title, 'type': 'Miscellaneous', 'month': month,
            'monthSource': 'upload', 'plannedHours': None,
            'evidence': [], '_reportSeconds': [], '_missingHours': 0,
            '_missingStatus': None,
        })
        group['evidence'].append(evidence)
        if evidence['status'].strip().lower() == 'accepted':
            if report_seconds is not None:
                group['_reportSeconds'].append(report_seconds)
            else:
                group['_missingHours'] += 1
                group['_missingStatus'] = group['_missingStatus'] or report_status or (
                    'missing_report' if not evidence['hasReport'] else 'not_synced')
    for group in misc_groups.values():
        reports = group.pop('_reportSeconds')
        group['missingReportHours'] = group.pop('_missingHours')
        group['reportHoursStatus'] = group.pop('_missingStatus') or 'parsed'
        group['actualHours'] = sum(reports) / 3600 if reports else None
        group['status'] = ('Completed' if group['evidence'] and all(
            evidence['status'].strip().lower() == 'accepted' for evidence in group['evidence'])
            else group['evidence'][0]['status'] or 'PendingAssessment')
        items.append(group)
    response = JsonResponse({'items': items})
    response['Cache-Control'] = 'private, no-store'
    return response


@require_access(ACCESS_ADVANCED_ADMIN)
def learner_audit_assignment_source_mark(request, profile_id, record_id):
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        profile = _profile_in_scope(profile_id)
        if profile is None:
            return JsonResponse({'error': 'Assignment not found.'}, status=404)
        with connections['enrolment'].cursor() as cursor:
            cursor.execute(f'''select a.id, a.title, a.evidence_links,
                       coalesce(a.source_data->>'Category', a.source_data->>'category',
                                a.source_data->>'type', a.source_data->>'kind'),
                       a.source_data->>'categoryCode', a.source_data->>'activityId'
                from "Last_audit".assigments_check a
                where a.id=%s and a.aptem_id=%s and {_ASSIGNMENT_CHECK_SQL}''',
                [record_id, profile.aptem_id])
            row = cursor.fetchone()
        from login.assignment_check import _source_files, assignment_record
        if row is None or not assignment_record({
                'title': row[1], 'category': row[3],
                'category_code': row[4], 'activity_id': row[5],
        }) or not any(file['url'] for file in _source_files(_json_data(row[2]))):
            return JsonResponse({'error': 'Assignment file not found.'}, status=404)
    except DatabaseError:
        return JsonResponse({'error': 'Assignment record is unavailable.'}, status=503)
    if request.content_type != 'application/json':
        return JsonResponse({'error': 'JSON is required.'}, status=400)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON.'}, status=400)
    from learner_api.legacy_marking import DECISIONS
    decision = str(payload.get('decision') or '').strip().lower() if isinstance(payload, dict) else ''
    feedback = payload.get('feedback') if isinstance(payload, dict) else None
    if decision not in DECISIONS or not isinstance(feedback, str) or not feedback.strip() or len(feedback) > 20000:
        return JsonResponse({'error': 'Choose a valid decision and write feedback.'}, status=400)
    actor = request.login_account
    reviewed_by = f"{(actor.display_name or actor.email or 'Advanced Admin').strip()} (Advanced Admin)"[:255]
    try:
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''insert into login."Advanced_admin_assignment_check_marks"
                (aptem_id, check_record_id, decision, feedback, reviewed_by, reviewer_account_id)
                values (%s,%s,%s,%s,%s,%s) returning id, reviewed_at''',
                [str(profile.aptem_id), record_id, decision, feedback.strip(), reviewed_by, actor.id])
            mark_id, reviewed_at = cursor.fetchone()
    except DatabaseError:
        return JsonResponse({'error': 'Assignment marking is unavailable.'}, status=503)
    response = JsonResponse({'id': mark_id, 'status': decision,
                             'reviewedAt': reviewed_at.isoformat()}, status=201)
    response['Cache-Control'] = 'private, no-store'
    return response


@require_access(ACCESS_ADVANCED_ADMIN)
def learner_audit_assignment_mark(request, profile_id, evidence_id):
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        profile = _profile_in_scope(profile_id)
        if profile is None or _assignment_evidence(profile, evidence_id) is None:
            return JsonResponse({'error': 'Assignment evidence not found.'}, status=404)
    except DatabaseError:
        return JsonResponse({'error': 'Assignment evidence is unavailable.'}, status=503)
    if request.content_type != 'application/json':
        return JsonResponse({'error': 'JSON is required.'}, status=400)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON.'}, status=400)
    from learner_api.legacy_marking import DECISIONS
    decision = str(payload.get('decision') or '').strip().lower() if isinstance(payload, dict) else ''
    feedback = payload.get('feedback') if isinstance(payload, dict) else None
    if decision not in DECISIONS or not isinstance(feedback, str) or not feedback.strip() or len(feedback) > 20000:
        return JsonResponse({'error': 'Choose a valid decision and write feedback.'}, status=400)
    actor = request.login_account
    reviewed_by = f"{(actor.display_name or actor.email or 'Advanced Admin').strip()} (Advanced Admin)"[:255]
    try:
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''insert into login."Advanced_admin_legacy_marks"
                (aptem_id, evidence_id, decision, feedback, reviewed_by, reviewer_account_id)
                values (%s,%s,%s,%s,%s,%s) returning id, reviewed_at''',
                [str(profile.aptem_id), evidence_id, decision, feedback.strip(), reviewed_by, actor.id])
            mark_id, reviewed_at = cursor.fetchone()
    except DatabaseError:
        return JsonResponse({'error': 'Assignment marking is unavailable.'}, status=503)
    return JsonResponse({'id': mark_id, 'status': decision,
                         'reviewedAt': reviewed_at.isoformat()}, status=201)


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_audit_assignment_document(request, profile_id, evidence_id, part):
    if part not in {'file', 'report'}:
        return JsonResponse({'error': 'Invalid assignment document request.'}, status=400)
    try:
        profile = _profile_in_scope(profile_id)
        row = _assignment_evidence(profile, evidence_id) if profile else None
    except DatabaseError:
        return JsonResponse({'error': 'Assignment document is unavailable.'}, status=503)
    if row is None or not row[2 if part == 'file' else 3]:
        return JsonResponse({'error': 'Assignment document not found.'}, status=404)
    from learner_api.evidence_storage import azure_configured, get_read_sas
    if not azure_configured():
        return JsonResponse({'error': 'Document storage is not configured.'}, status=503)
    try:
        return JsonResponse({'url': get_read_sas('fetch-aptem-evidences',
                            row[2 if part == 'file' else 3])})
    except Exception:
        return JsonResponse({'error': 'Could not open the assignment document.'}, status=503)


@require_access(ACCESS_ADVANCED_ADMIN)
def learner_legacy_marking(request, profile_id, evidence_id):
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)
    if request.content_type != 'application/json':
        return JsonResponse({'error': 'JSON is required.'}, status=400)
    try:
        payload = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON.'}, status=400)
    from learner_api.legacy_marking import DECISIONS
    decision = str(payload.get('decision') or '').strip().lower() if isinstance(payload, dict) else ''
    feedback = payload.get('feedback') if isinstance(payload, dict) else None
    # The coach marking workspace requires written feedback for every decision.
    if decision not in DECISIONS or not isinstance(feedback, str) or not feedback.strip() or len(feedback) > 20000:
        return JsonResponse({'error': 'Choose a valid decision and write feedback.'}, status=400)
    from learner_api.legacy_assignments import classified_rows
    activity_id = f'aptem:{profile.aptem_id}:evidence:{evidence_id}'
    try:
        rows = classified_rows('commercial', profile.enrolment_id, activity_id)
        if len(rows) != 1 or int(rows[0]['evidence_id']) != evidence_id:
            return JsonResponse({'error': 'Assessment not found.'}, status=404)
        actor = request.login_account
        reviewed_by = f"{(actor.display_name or actor.email or 'Advanced Admin').strip()} (Advanced Admin)"[:255]
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''insert into login."Advanced_admin_legacy_marks"
                (aptem_id, evidence_id, decision, feedback, reviewed_by, reviewer_account_id)
                values (%s,%s,%s,%s,%s,%s) returning id, reviewed_at''',
                [str(profile.aptem_id), evidence_id, decision, feedback.strip(), reviewed_by, actor.id])
            mark_id, reviewed_at = cursor.fetchone()
    except DatabaseError:
        return JsonResponse({'error': 'Historical marking is unavailable.'}, status=503)
    response = JsonResponse({'id': mark_id, 'status': decision, 'reviewedAt': reviewed_at.isoformat()}, status=201)
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_legacy_assignment_document(request, profile_id, evidence_id, part):
    """Issue a short-lived URL only after checking both learner and evidence."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Assignment document not found.'}, status=404)
    if part not in {'file', 'report'}:
        return JsonResponse({'error': 'Invalid assignment document request.'}, status=400)
    from learner_api.legacy_assignments import classified_rows
    from learner_api.evidence_storage import azure_configured, get_download_sas, get_read_sas

    activity_id = f'aptem:{profile.aptem_id}:evidence:{evidence_id}'
    try:
        rows = classified_rows('commercial', profile.enrolment_id, activity_id)
    except DatabaseError:
        return JsonResponse({'error': 'Assignment document is unavailable.'}, status=503)
    if len(rows) != 1 or rows[0]['evidence_id'] != evidence_id:
        return JsonResponse({'error': 'Assignment document not found.'}, status=404)
    blob = rows[0].get(f'{part}_blob')
    if not blob:
        return JsonResponse({'error': 'Assignment document not found.'}, status=404)
    if not azure_configured():
        return JsonResponse({'error': 'Document storage is not configured.'}, status=503)
    filename = rows[0]['evidence_name'] if part == 'file' else 'Assessment report.pdf'
    try:
        response = JsonResponse({
            'url': get_read_sas('fetch-aptem-evidences', blob),
            'downloadUrl': get_download_sas('fetch-aptem-evidences', blob, filename=filename),
        })
    except Exception:
        return JsonResponse({'error': 'Could not open the assignment document.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response


@require_access(ACCESS_ADVANCED_ADMIN)
def learner_submissions(request, profile_id, submission_id=None):
    """The coach's submission/decision contract, limited to one approved learner."""
    if request.method not in {'GET', 'PATCH'}:
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        profile = _profile_in_scope(profile_id)
        if profile is None:
            return JsonResponse({'error': 'Learner not found.'}, status=404)
        if profile.enrolment_id is None:
            return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)
        from coach_api.marking.infrastructure.queue_sql import MARKING_QUEUE_COLUMNS, MARKING_QUEUE_EXCLUDE_DRAFTS_SQL
        from coach_api.marking.application.serializers import serialize_marking_submission
        from learner_api.submission_audit import (
            SUBMISSION_AUDIT_COLUMNS, SUBMISSION_AUDIT_SQL, record_submission_row,
        )
        if request.method == 'GET':
            with connections['enrolment'].cursor() as cursor:
                clause = ' and id = %s' if submission_id else ''
                args = [profile.pk, profile.learner_type, *([str(submission_id)] if submission_id else [])]
                cursor.execute(f'''select {MARKING_QUEUE_COLUMNS}
                    from "Learner".learning_reflection_submissions
                    where learner_id = %s and learner_kind = %s and {MARKING_QUEUE_EXCLUDE_DRAFTS_SQL}{clause}
                    order by submitted_at desc nulls last, id desc''', args)
                columns = [column[0] for column in cursor.description]
                rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
            if submission_id:
                return JsonResponse({'item': _admin_marking_submission(rows[0], serialize_marking_submission)}, status=200) if rows else JsonResponse({'error': 'Submission not found.'}, status=404)
            return JsonResponse({'items': [_admin_marking_submission(row, serialize_marking_submission) for row in rows]})

        if submission_id is None:
            return JsonResponse({'error': 'Choose a submission.'}, status=400)
        if request.content_type != 'application/json':
            return JsonResponse({'error': 'JSON is required.'}, status=400)
        try:
            payload = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'error': 'Invalid decision.'}, status=400)
        decision = str(payload.get('decision') or '').strip().lower()
        feedback = payload.get('feedback', '')
        if (decision not in {'accepted', 'partial', 'referred', 'escalated', 'rejected'}
                or not isinstance(feedback, str) or len(feedback) > 20000
                or (decision != 'accepted' and not feedback.strip())):
            return JsonResponse({'error': 'Choose a valid decision and provide required feedback.'}, status=400)
        account = request.login_account
        actor = (account.display_name or account.email or 'Advanced Admin').strip()
        reviewed_by = f'{actor} (Advanced Admin)'[:255]
        from learner_api.feedback_amendments import replaced_feedback_sql
        archive, archive_params = replaced_feedback_sql(feedback, reviewed_by)
        with connections['enrolment'].cursor() as cursor:
            cursor.execute(f'''update "Learner".learning_reflection_submissions
                set status=%s, coach_feedback=%s, reviewed_by=%s, reviewed_at=%s, full_submission={archive}
                where id=%s and learner_id=%s and learner_kind=%s and {MARKING_QUEUE_EXCLUDE_DRAFTS_SQL}
                returning {SUBMISSION_AUDIT_SQL}''',
                [decision, feedback, reviewed_by, timezone.now(), *archive_params, str(submission_id), profile.pk, profile.learner_type])
            updated = cursor.fetchone()
        if not updated:
            return JsonResponse({'error': 'Submission not found.'}, status=404)
        record_submission_row(updated)
        row = dict(zip(SUBMISSION_AUDIT_COLUMNS, updated))
        from learner_api.marking_tally import refresh_tally_for_submission
        refresh_tally_for_submission(row['learner_kind'], row['learner_id'])
        return JsonResponse({'id': str(row['id']), 'status': row['status'],
                             'reviewedAt': row['reviewed_at'].isoformat() if row['reviewed_at'] else None})
    except DatabaseError:
        return JsonResponse({'error': 'Marking records are unavailable.'}, status=503)
