"""A scoped learner's enrolment, compliance, monthly logs, evidence, inclusion and eligibility records.

Moved from login/advanced_admin.py unchanged.
"""
from uuid import UUID

from django.conf import settings
from django.db import DatabaseError, connections
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_ADVANCED_ADMIN
from learner_api.models import EnrolmentUser
from login.learner_review.domain.review_values import _json_data, _preview_document
from login.learner_review.infrastructure.learner_scope import _profile_in_scope
from login.permissions import require_access


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_enrolment(request, profile_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'summary': {}, 'answers': {}, 'wizardDraft': {}, 'completed': False})
    from enrolment_api.models import ExtendedIlr
    try:
        source = EnrolmentUser.all_learners.get(pk=profile.enrolment_id)
        ilr = (ExtendedIlr.objects.filter(learner_kind='commercial',
                                          enrolment_id=source.id).order_by('-updated_at').first())
    except (EnrolmentUser.DoesNotExist, DatabaseError):
        return JsonResponse({'error': 'Enrolment record is unavailable.'}, status=503)
    return JsonResponse({
        'summary': {'programme': source.programme, 'cohort': source.cohort,
                    'group': source.group, 'organisation': source.organization,
                    'employer': source.employer, 'startDate': source.start_date,
                    'endDate': source.end_date, 'status': source.programme_status,
                    'onboardingStatus': source.onboarding_status},
        'answers': _preview_document(_json_data(ilr.answers) or {}) if ilr else {},
        'wizardDraft': _preview_document(_json_data(ilr.wizard_draft) or {}) if ilr else {},
        'completed': bool(ilr.completed) if ilr else False,
    })


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_compliance(request, profile_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'items': []})
    try:
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''select id, "Doc_type", "Doc_name", "Signed", "Generated_at"
                from enrolment."Enrolment_Documents"
                where "Learner_kind"=%s and "Learner_id"=%s
                order by "Generated_at" desc''', ['commercial', profile.enrolment_id])
            rows = cursor.fetchall()
    except DatabaseError:
        return JsonResponse({'error': 'Compliance documents are unavailable.'}, status=503)
    from enrolment_api.documents import DOC_TYPES
    return JsonResponse({'items': [
        {'id': str(row[0]), 'type': DOC_TYPES.get(row[1], row[1]),
         'filename': row[2], 'signed': bool(row[3]),
         'generatedAt': row[4].isoformat() if row[4] else None}
        for row in rows
    ]})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_compliance_file(request, profile_id, document_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'error': 'Document not found.'}, status=404)
    try:
        document_id = UUID(str(document_id))
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''select "Container", "Blob_name"
                from enrolment."Enrolment_Documents"
                where id=%s and "Learner_kind"=%s and "Learner_id"=%s''',
                [str(document_id), 'commercial', profile.enrolment_id])
            row = cursor.fetchone()
    except (ValueError, DatabaseError):
        return JsonResponse({'error': 'Document not found.'}, status=404)
    if row is None:
        return JsonResponse({'error': 'Document not found.'}, status=404)
    from learner_api.evidence_storage import azure_configured, get_download_sas
    if not azure_configured():
        return JsonResponse({'error': 'Document storage is unavailable.'}, status=503)
    return JsonResponse({'url': get_download_sas(row[0], row[1])})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_monthly_logs(request, profile_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'months': [], 'totalMonths': 0, 'completedMonths': 0})
    from learner_api import canonical_learning, monthly_logs
    from old_otjh import service as old_service
    try:
        owner = canonical_learning.require_profile(profile.enrolment_id)
        learner = {**owner, 'id': profile.enrolment_id,
                   'aptem_id': profile.aptem_id, 'name': profile.full_name,
                   'programme': profile.programme,
                   '_canonical_profile': owner, '_profile': owner, '_view_as': True}
        result = monthly_logs.summary_data(learner, include_open=True)
    except old_service.ServiceError as error:
        return JsonResponse({'error': str(error)}, status=error.status)
    except DatabaseError:
        return JsonResponse({'error': 'Monthly logs are unavailable.'}, status=503)
    return JsonResponse({'months': result['months'], 'totalMonths': result['total_months'],
                         'completedMonths': result['completed_months'],
                         'trainingPlanTotals': result['training_plan_totals']})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_evidence(request, profile_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'items': []})
    try:
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''select id, original_filename, content_type, size_bytes,
                status, scan_result, section_ref, uploaded_at
                from "Learner".evidence_files
                where learner_kind=%s and learner_profile_id=%s
                order by uploaded_at desc''', [profile.learner_type, profile.pk])
            rows = cursor.fetchall()
    except DatabaseError:
        return JsonResponse({'error': 'Evidence records are unavailable.'}, status=503)
    return JsonResponse({'items': [
        {'id': str(row[0]), 'filename': row[1], 'contentType': row[2],
         'sizeBytes': row[3], 'status': row[4], 'scanResult': row[5],
         'sectionRef': row[6], 'uploadedAt': row[7].isoformat() if row[7] else None}
        for row in rows
    ]})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_evidence_download(request, profile_id, file_id):
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Evidence not found.'}, status=404)
    try:
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''select blob_name from "Learner".evidence_files
                where id=%s and learner_kind=%s and learner_profile_id=%s and status='approved' ''',
                [str(file_id), profile.learner_type, profile.pk])
            row = cursor.fetchone()
    except DatabaseError:
        return JsonResponse({'error': 'Evidence record is unavailable.'}, status=503)
    if not row:
        return JsonResponse({'error': 'Evidence not found.'}, status=404)
    from learner_api.evidence_storage import azure_configured, get_download_sas
    if not azure_configured():
        return JsonResponse({'error': 'Evidence storage is not configured.'}, status=503)
    return JsonResponse({'url': get_download_sas(settings.AZURE_APPROVED_CONTAINER, row[0])})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_inclusion(request, profile_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    from coach_api.support_tickets import (
        SupportTicketsUnavailable, TICKET_COLUMNS, _connect,
        _serialize_evidence, _serialize_notes, serialize_ticket,
    )
    import psycopg
    try:
        with _connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('''select id, status, overall_risk_level, progress_tier,
                    programme, organization_name, coach_name, created_at, updated_at, master_report,
                    technology_report, visual_hearing_report, dyslexia_report,
                    adhd_report, social_anxiety_report, mood_learning_capacity_report,
                    notes, evidence, is_archived from public.learner_inclusiveness_reports
                    where learner_id=%s order by created_at desc''', [profile.aptem_id])
                reports = cursor.fetchall()
                cursor.execute('''select id, source_report_id, subject, details,
                    category, risk_level, status, progress_tier, created_at,
                    updated_at, notes, evidence, is_archived from public.inclusion_tickets
                    where learner_id=%s order by created_at desc''', [profile.aptem_id])
                tickets = cursor.fetchall()
                identity_email = (profile.email or '').strip().lower()
                if identity_email:
                    cursor.execute(f'''select {TICKET_COLUMNS} from public.support_tickets
                        where lower(trim(email))=%s order by created_at desc''',
                        [identity_email])
                    support_tickets = cursor.fetchall()
                else:
                    support_tickets = []
    except (SupportTicketsUnavailable, psycopg.Error):
        return JsonResponse({'error': 'Inclusion source is unavailable.'}, status=503)
    def iso(value):
        return value.isoformat() if value else None

    report_items = []
    for row in reports:
        master = _json_data(row['master_report'])
        master = master if isinstance(master, dict) else {}
        report_items.append({
            'id': str(row['id']), 'status': row['status'],
            'riskLevel': row['overall_risk_level'], 'progressTier': row['progress_tier'],
            'programme': row['programme'], 'organisation': row['organization_name'],
            'coach': row['coach_name'], 'archived': bool(row['is_archived']),
            'createdAt': iso(row['created_at']), 'updatedAt': iso(row['updated_at']),
            'reportHeader': master.get('reportHeader'),
            'overview': master.get('overview'),
            'executiveSummary': master.get('executiveSummary'),
            'keyFindings': master.get('keyFindings'),
            'supportPlan': master.get('supportPlan'),
            'priorityActions': master.get('priorityActions'),
            'riskRoadmap': master.get('riskRoadmap'),
            'reviewTimeline': master.get('reviewTimeline'),
            'managerBrief': master.get('managerBrief'),
            'professionalNote': master.get('professionalNote'),
            'sections': {
                'Technology': _json_data(row['technology_report']),
                'Visual and hearing': _json_data(row['visual_hearing_report']),
                'Dyslexia': _json_data(row['dyslexia_report']),
                'ADHD': _json_data(row['adhd_report']),
                'Social anxiety': _json_data(row['social_anxiety_report']),
                'Mood and learning': _json_data(row['mood_learning_capacity_report']),
            },
            'notes': _serialize_notes(row['notes']),
            'evidence': _serialize_evidence(row['evidence']),
        })
    ticket_items = [
        {'id': str(row['id']), 'sourceReportId': row['source_report_id'],
         'subject': row['subject'], 'details': row['details'],
         'category': row['category'], 'riskLevel': row['risk_level'],
         'status': row['status'], 'progressTier': row['progress_tier'],
         'archived': bool(row['is_archived']),
         'createdAt': iso(row['created_at']), 'updatedAt': iso(row['updated_at']),
         'notes': _serialize_notes(row['notes']),
         'evidence': _serialize_evidence(row['evidence'])}
        for row in tickets
    ]
    response = JsonResponse({
        'reports': report_items, 'tickets': ticket_items,
        'supportTickets': [
            {**serialize_ticket(row, read_only=True), 'archived': bool(row['is_archived'])}
            for row in support_tickets
        ],
    })
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_inclusion_report_pdf(request, profile_id, report_id):
    """Download only a saved screening report belonging to the scoped learner."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    from coach_api.support_tickets import SupportTicketsUnavailable, _connect
    from login.inclusion_report_pdf import build_inclusion_report_pdf
    import psycopg

    try:
        with _connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute('''select master_report, learner_name, learner_email,
                    programme, organization_name, created_at
                    from public.learner_inclusiveness_reports
                    where id=%s and learner_id=%s''', [report_id, profile.aptem_id])
                row = cursor.fetchone()
    except (SupportTicketsUnavailable, psycopg.Error):
        return JsonResponse({'error': 'Inclusion source is unavailable.'}, status=503)
    if not row:
        return JsonResponse({'error': 'Report not found for this learner.'}, status=404)
    master = _json_data(row['master_report'])
    if not isinstance(master, dict) or not master:
        return JsonResponse({'error': 'Saved report is unavailable.'}, status=404)
    try:
        pdf = build_inclusion_report_pdf(
            master, fallback_name=row['learner_name'],
            fallback_email=row['learner_email'], fallback_programme=row['programme'],
            fallback_organisation=row['organization_name'],
            fallback_date=row['created_at'],
        )
    except (ValueError, TypeError, RuntimeError):
        return JsonResponse({'error': 'Could not render the saved report.'}, status=503)
    date = row['created_at'].date().isoformat() if row['created_at'] else 'undated'
    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="inclusiveness-report-{profile_id}-{date}.pdf"'
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_eligibility(request, profile_id):
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    from learner_api.models import EnrolmentReview
    from learner_api.review_history import _review_rows, _sections_by_review, _serialize_review
    try:
        native = EnrolmentReview.objects.filter(
            learner_kind='commercial', enrolment_id=profile.enrolment_id,
            review_type='eligibility-review',
        ).only('event_key', 'review_label', 'scheduled_date', 'status',
               'form_answers', 'section_status', 'form_completed').order_by('-scheduled_date')
        native_rows = [{
            'eventKey': row.event_key, 'label': row.review_label,
            'date': row.scheduled_date.isoformat() if row.scheduled_date else None,
            'status': row.status, 'answers': row.form_answers or {},
            'sectionStatus': row.section_status or {}, 'completed': row.form_completed,
        } for row in native]
        with connections['default'].cursor() as cursor:
            all_imported = _review_rows(cursor, profile.id, None)
            imported = [row for row in all_imported
                        if 'eligibility' in (row['review_type'] or '').casefold()]
            sections = _sections_by_review(cursor, [row['id'] for row in imported])
        imported_rows = [_serialize_review(row, sections, historical_presentation=True)
                         for row in imported]
        imported_rows = [row for row in imported_rows
                         if not row.get('aptemLearnerId') or row['aptemLearnerId'] == str(profile.aptem_id)]
    except DatabaseError:
        return JsonResponse({'error': 'Eligibility records are unavailable.'}, status=503)
    return JsonResponse({'native': native_rows, 'imported': imported_rows})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_eligibility_form(request, profile_id, event_key):
    """Read one native eligibility form for the scoped learner without starting it."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Eligibility review not found.'}, status=404)
    from learner_api.models import EnrolmentReview
    from learner_api.review_form import _serialize_form

    try:
        review = EnrolmentReview.objects.filter(
            learner_kind='commercial', enrolment_id=profile.enrolment_id,
            review_type='eligibility-review', event_key=event_key,
        ).first()
        if review is None:
            return JsonResponse({'error': 'Eligibility review not found.'}, status=404)
        learner = EnrolmentUser.all_learners.get(pk=profile.enrolment_id)
        response = JsonResponse(_serialize_form(review, learner, None))
    except (EnrolmentUser.DoesNotExist, DatabaseError):
        return JsonResponse({'error': 'Eligibility review is unavailable.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
