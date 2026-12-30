"""A scoped learner's coaching sessions, reviews, quality and review PDFs.

Moved from login/advanced_admin.py unchanged.
"""
from django.db import DatabaseError, connections
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_ADVANCED_ADMIN
from learner_api.models import EnrolmentUser
from login.learner_review.domain.review_values import _json_data, _review_signature_summary
from login.learner_review.infrastructure.coaching_source import (
    _attach_archived_review_ids,
    _coaching_connection_string,
    _scoped_aptem_pdf,
)
from login.learner_review.infrastructure.learner_scope import _profile_in_scope
from login.permissions import require_access


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_coaching_sessions(request, profile_id):
    """AI reports from the external coaching app, joined by exact Aptem ID."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    dsn = _coaching_connection_string()
    if not dsn:
        return JsonResponse({'error': 'Coaching session source is unavailable.'}, status=503)
    import psycopg
    from psycopg.rows import dict_row

    try:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10,
                             options='-c default_transaction_read_only=on') as connection:
            with connection.cursor() as cursor:
                cursor.execute('''select c.id, c.component_id, c.component_type,
                    c.planned_date, c.actual_start_at, c.session_status,
                    c.ai_status, r.ai_status as report_status, r.report
                    from public.all_sessions_cache c
                    left join public.report_ai r on r.session_id=c.id
                    where c.learner_id=%s and c.component_type=any(%s)
                    order by coalesce(c.actual_start_at::date,c.planned_date) desc nulls last,
                             c.id desc''', [profile.aptem_id,
                                          ['monthly_coaching', 'progress_review']])
                rows = cursor.fetchall()
    except (psycopg.Error, OSError):
        return JsonResponse({'error': 'Coaching session source is unavailable.'}, status=503)
    response = JsonResponse({'items': [
        {'id': str(row['id']), 'componentId': row['component_id'],
         'family': 'mcm' if row['component_type'] == 'monthly_coaching' else 'pr',
         'plannedDate': row['planned_date'].isoformat() if row['planned_date'] else None,
         'actualStartAt': row['actual_start_at'].isoformat() if row['actual_start_at'] else None,
         'status': row['session_status'], 'aiStatus': row['report_status'] or row['ai_status'],
         'report': _json_data(row['report']) if row['report_status'] == 'completed' else None}
        for row in rows
    ]})
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_coaching_reviews(request, profile_id):
    """Aptem PR and MCM components from the configured coaching database."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    dsn = _coaching_connection_string()
    if not dsn:
        return JsonResponse({'error': 'Coaching review source is unavailable.'}, status=503)
    import psycopg
    from psycopg.rows import dict_row

    try:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10,
                             options='-c default_transaction_read_only=on') as connection:
            with connection.cursor() as cursor:
                cursor.execute('''select id, component_type, component_name,
                    status, planned_date, completed_date, case_owner, manager_name,
                    learner_name, learner_email, program_name, group_name
                    from public.aptem_session_components
                    where learner_id=%s and (
                        (component_type='monthly_coaching' and status='Completed')
                        or (component_type='progress_review'
                            and status=any(%s)))
                    order by completed_date desc nulls last, id desc''',
                               [profile.aptem_id, ['Completed', 'Awaiting Signature']])
                rows = cursor.fetchall()
    except (psycopg.Error, OSError):
        return JsonResponse({'error': 'Coaching review source is unavailable.'}, status=503)

    groups = {'pr': [], 'mcm': []}
    for row in rows:
        family = 'mcm' if row['component_type'] == 'monthly_coaching' else 'pr'
        groups[family].append({
            'id': str(row['id']), 'componentId': row['id'],
            'aptemReviewId': '',
            'name': row['component_name'] or ('MCM' if family == 'mcm' else 'Progress Review'),
            'type': 'Monthly Coaching Meeting' if family == 'mcm' else 'Progress Review',
            'status': 'completed' if row['status'] == 'Completed' else 'awaiting-signature',
            'plannedDate': row['planned_date'].isoformat() if row['planned_date'] else None,
            'completedDate': row['completed_date'].isoformat() if row['completed_date'] else None,
            'coachName': row['case_owner'], 'managerName': row['manager_name'],
            'learnerName': row['learner_name'], 'learnerEmail': row['learner_email'],
            'programme': row['program_name'], 'group': row['group_name'],
            'sections': [], 'aiCoachingReport': None,
        })
    from learner_api.review_history import REVIEW_TYPES, _review_rows
    try:
        with connections['default'].cursor() as cursor:
            archive_rows = (_review_rows(cursor, profile.id, REVIEW_TYPES['monthly-coaching'])
                            + _review_rows(cursor, profile.id, None))
        _attach_archived_review_ids(groups, archive_rows, profile.aptem_id)
    except DatabaseError:
        groups['documentLookupError'] = 'Original Aptem PDF lookup is unavailable.'
    response = JsonResponse(groups)
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_coaching_session_detail(request, profile_id, session_id):
    """Read one learner's meeting evidence, without exposing other attendees."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    dsn = _coaching_connection_string()
    if not dsn:
        return JsonResponse({'error': 'Coaching session source is unavailable.'}, status=503)
    import psycopg
    from psycopg.rows import dict_row

    try:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10,
                             options='-c default_transaction_read_only=on') as connection:
            with connection.cursor() as cursor:
                cursor.execute('''select c.id, c.meeting_id, c.learner_name,
                    c.learner_email, c.program_name, c.group_name, c.coach_name,
                    c.manager_name, c.manager_email, c.component_type,
                    c.planned_date, c.actual_start_at, c.actual_end_at,
                    c.session_status, c.learner_attended, c.manager_attended_raw,
                    c.has_transcript, c.ai_status, r.ai_status as report_status,
                    r.report
                    from public.all_sessions_cache c
                    left join public.report_ai r on r.session_id=c.id
                    where c.id=%s and c.learner_id=%s
                    and c.component_type=any(%s)''',
                               [session_id, profile.aptem_id,
                                ['monthly_coaching', 'progress_review']])
                row = cursor.fetchone()
                if row is None:
                    return JsonResponse({'error': 'Meeting not found.'}, status=404)
                transcript = None
                attendance = None
                attendees = []
                if row['meeting_id']:
                    cursor.execute('''select content, duration_seconds, status
                        from public.meeting_transcripts where meeting_id=%s
                        order by updated_at desc limit 1''', [row['meeting_id']])
                    transcript = cursor.fetchone()
                    cursor.execute('''select id, status, total_participant_count,
                        meeting_start_at, meeting_end_at
                        from public.attendance_reports where meeting_id=%s
                        order by updated_at desc limit 1''', [row['meeting_id']])
                    attendance = cursor.fetchone()
                    if attendance:
                        cursor.execute('''select email, total_attendance_seconds,
                            intervals from public.attendance_records
                            where report_id=%s and (lower(email)=lower(%s)
                                or lower(email)=lower(%s))''',
                                       [attendance['id'], row['learner_email'],
                                        row['manager_email']])
                        attendees = cursor.fetchall()
    except (psycopg.Error, OSError):
        return JsonResponse({'error': 'Coaching session source is unavailable.'}, status=503)

    def attendee(email):
        return next(({'attended': True, 'durationSeconds': item['total_attendance_seconds'],
                      'intervals': _json_data(item['intervals'])}
                     for item in attendees if email and item['email'] and
                     item['email'].casefold() == email.casefold()), None)

    response = JsonResponse({
        'id': str(row['id']), 'learnerName': row['learner_name'],
        'learnerEmail': row['learner_email'], 'programme': row['program_name'],
        'group': row['group_name'], 'coachName': row['coach_name'],
        'managerName': row['manager_name'], 'managerEmail': row['manager_email'],
        'family': 'mcm' if row['component_type'] == 'monthly_coaching' else 'pr',
        'plannedDate': row['planned_date'].isoformat() if row['planned_date'] else None,
        'actualStartAt': row['actual_start_at'].isoformat() if row['actual_start_at'] else None,
        'actualEndAt': row['actual_end_at'].isoformat() if row['actual_end_at'] else None,
        'status': row['session_status'], 'meetingId': str(row['meeting_id']) if row['meeting_id'] else None,
        'learnerAttended': row['learner_attended'],
        'managerAttended': row['manager_attended_raw'],
        'transcript': {'content': transcript['content'], 'status': transcript['status'],
                       'durationSeconds': transcript['duration_seconds']} if transcript else None,
        'attendance': {'status': attendance['status'],
                       'participantCount': attendance['total_participant_count'],
                       'startAt': attendance['meeting_start_at'].isoformat()
                       if attendance['meeting_start_at'] else None,
                       'endAt': attendance['meeting_end_at'].isoformat()
                       if attendance['meeting_end_at'] else None,
                       'learner': attendee(row['learner_email']),
                       'manager': attendee(row['manager_email'])} if attendance else None,
        'aiStatus': row['report_status'] or row['ai_status'],
        'report': _json_data(row['report']) if row['report_status'] == 'completed' else None,
    })
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_quality(request, profile_id):
    """Match both QA sources by the learner roster ID and lecture date."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    import psycopg
    from psycopg.rows import dict_row
    from learner_api.attendance import _kbc_attendance_connection_string
    dsn = _kbc_attendance_connection_string()
    if not dsn:
        return JsonResponse({'error': 'Lecture quality source is not configured.'}, status=503)
    roster = '''exists (select 1 from jsonb_array_elements(
        case when jsonb_typeof(q.lms_students->'students')='array'
             then q.lms_students->'students' else '[]'::jsonb end
        ) student where student->>'ID'=%s)'''
    try:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=10) as connection:
            with connection.cursor() as cursor:
                cursor.execute(f'''select session_id, date as session_date, subject,
                    trainer, teaching_quality_rating, teaching_quality_comments,
                    overall_judgement, lms_module, duration_score,
                    engagement_score, met_count, partial_count, not_met_count,
                    strengths, areas_for_development, ksb_coverage,
                    duration, lms_students_count, null::integer as attended_count,
                    null::text as observation_state,
                    coalesce((select jsonb_agg(jsonb_build_object(
                        'order', i.checklist_order, 'item', i.checklist_item,
                        'status', i.status, 'evidence', i.evidence
                    ) order by i.checklist_order)
                    from public.qa_doctors_checklist_items i
                    where i.session_id=q.session_id), '[]'::jsonb) as checklist
                    from public.qa_doctors_sessions q where {roster} and date is not null
                    order by date desc''', [str(profile.aptem_id)])
                tutor = cursor.fetchall()
                cursor.execute(f'''select session_id, canonical_session_date as session_date,
                    subject, trainer, teaching_quality_rating,
                    teaching_quality_comments, overall_judgement, lms_module,
                    duration_score, engagement_score, met_count, partial_count,
                    not_met_count, strengths, areas_for_development, ksb_coverage,
                    duration, lms_students_count, attended_count,
                    case when render_status='RENDERED' then 'Observed'
                         when render_status='RENDERED_NON_DELIVERED' then 'Not delivered'
                         else null end as observation_state,
                    coalesce((select jsonb_agg(jsonb_build_object(
                        'order', i.checklist_order, 'item', i.checklist_item,
                        'status', i.status, 'evidence', i.evidence
                    ) order by i.checklist_order)
                    from public.lecture_qa_rendered_checklist_items i
                    where i.rendered_session_id=q.rendered_session_id), '[]'::jsonb) as checklist
                    from public.lecture_qa_rendered_sessions q where {roster}
                    and canonical_session_date is not null
                    order by canonical_session_date desc''', [str(profile.aptem_id)])
                lecture = cursor.fetchall()
    except (psycopg.Error, OSError):
        return JsonResponse({'error': 'Lecture quality source is unavailable.'}, status=503)
    def serialize(row, source):
        return {'source': source, 'sessionId': row['session_id'],
                'date': row['session_date'].isoformat(), 'subject': row['subject'],
                'trainer': row['trainer'], 'rating': row['teaching_quality_rating'],
                'comments': row['teaching_quality_comments'],
                'judgement': row['overall_judgement'], 'module': row['lms_module'],
                'durationScore': row['duration_score'],
                'engagementScore': row['engagement_score'],
                'metCount': row['met_count'], 'partialCount': row['partial_count'],
                'notMetCount': row['not_met_count'],
                'duration': row.get('duration'),
                'learnersEnrolled': row.get('lms_students_count'),
                'learnersAttended': row.get('attended_count'),
                'observationState': row.get('observation_state'),
                'checklist': _json_data(row.get('checklist')) or [],
                'strengths': _json_data(row['strengths']),
                'areasForDevelopment': _json_data(row['areas_for_development']),
                'ksbCoverage': _json_data(row['ksb_coverage'])}
    return JsonResponse({'tutor': [serialize(row, 'tutor') for row in tutor],
                         'lecture': [serialize(row, 'lecture') for row in lecture]})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_reviews(request, profile_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    from learner_api.review_history import REVIEW_TYPES, _review_rows, _sections_by_review, _serialize_review
    from coach_api.models import ImportedReviewInstance, MigratedReviewSignature
    try:
        with connections['default'].cursor() as cursor:
            groups = {}
            for family, category in (('pr', 'progress-review'), ('mcm', 'monthly-coaching')):
                rows = _review_rows(cursor, profile.id, REVIEW_TYPES[category])
                sections = _sections_by_review(cursor, [row['id'] for row in rows])
                groups[family] = [_serialize_review(row, sections, historical_presentation=True)
                                  for row in rows]
    except DatabaseError:
        return JsonResponse({'error': 'Review history is unavailable.'}, status=503)
    # A review is displayed only when its imported Aptem identity belongs to
    # this exact scoped learner, never on a name/date similarity.
    for family in groups:
        groups[family] = [row for row in groups[family]
                          if not row.get('aptemLearnerId') or row['aptemLearnerId'] == str(profile.aptem_id)]
    review_ids = [int(row['id']) for rows in groups.values() for row in rows]
    try:
        overlays = list(ImportedReviewInstance.objects.filter(
            learner_profile_id=profile.id, source_review_id__in=review_ids,
        ).only('id', 'source_review_id', 'meeting_intelligence', 'signature_requirements'))
        signed = {}
        for signature in MigratedReviewSignature.objects.filter(
            overlay_id__in=[item.id for item in overlays],
        ).values('overlay_id', 'role', 'signed_at'):
            signed.setdefault(signature['overlay_id'], {})[signature['role']] = signature['signed_at']
    except DatabaseError:
        return JsonResponse({'error': 'Review details are unavailable.'}, status=503)
    by_source = {item.source_review_id: item for item in overlays}
    for family, rows in groups.items():
        for row in rows:
            overlay = by_source.get(int(row['id']))
            intelligence = (overlay.meeting_intelligence or {}) if overlay else {}
            row['aiCoachingReport'] = intelligence.get('summary') or intelligence.get('aiSummaryOriginal')
            row['signatures'] = _review_signature_summary(
                family, overlay.signature_requirements if overlay else None,
                signed.get(overlay.id, {}) if overlay else None,
            )
    return JsonResponse(groups)


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_review_pdf(request, profile_id, aptem_review_id):
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Review document not found.'}, status=404)
    from learner_api.aptem_review_pdf import imported_review_for_source, original_review_pdf
    from login.aptem_signed_reviews import read_synced_review_pdf
    from coach_api.models import MigratedReviewDocument
    try:
        source = EnrolmentUser.all_learners.get(pk=profile.enrolment_id)
        review = imported_review_for_source(source, aptem_review_id, kind='commercial')
        if review is None or (review.get('aptemLearnerId') and
                              review['aptemLearnerId'] != str(profile.aptem_id)):
            return JsonResponse({'error': 'Review document not found.'}, status=404)
        local_pdf = MigratedReviewDocument.objects.filter(
            overlay__learner_profile_id=profile.id,
            overlay__source_review_id=int(review['id']),
        ).values_list('pdf_bytes', flat=True).first()
        content = (bytes(local_pdf) if local_pdf else
                   read_synced_review_pdf(review) or original_review_pdf(review))
    except (EnrolmentUser.DoesNotExist, DatabaseError):
        return JsonResponse({'error': 'Review document is unavailable.'}, status=503)
    if content is None:
        return JsonResponse({'error': 'Original review PDF is unavailable.'}, status=404)
    response = HttpResponse(content, content_type='application/pdf')
    response['Content-Disposition'] = 'inline; filename="review.pdf"'
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_original_review_pdf(request, profile_id, aptem_review_id):
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Review document not found.'}, status=404)
    try:
        review, content = _scoped_aptem_pdf(profile, aptem_review_id)
    except (EnrolmentUser.DoesNotExist, DatabaseError):
        return JsonResponse({'error': 'Original review PDF is unavailable.'}, status=503)
    if review is None or content is None:
        return JsonResponse({'error': 'Original review PDF is unavailable.'}, status=404)
    response = HttpResponse(content, content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="aptem-review.pdf"'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_review_pdf_signatures(request, profile_id, aptem_review_id):
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Review document not found.'}, status=404)
    try:
        review, content = _scoped_aptem_pdf(profile, aptem_review_id)
    except (EnrolmentUser.DoesNotExist, DatabaseError):
        return JsonResponse({'error': 'Original review PDF is unavailable.'}, status=503)
    if review is None or content is None:
        return JsonResponse({'error': 'Original review PDF is unavailable.'}, status=404)
    from login.aptem_review_signatures import progress_review_pdf_signatures
    response = JsonResponse({'signatures': progress_review_pdf_signatures(content)})
    response['Cache-Control'] = 'private, no-store'
    return response
