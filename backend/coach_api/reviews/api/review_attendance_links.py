"""Meeting-local, explicit Coach identity links; never edit Teams or Review answers."""
import json

from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from coach_api.auth import coach_access_required, authenticated_coach_email
from coach_api.models import CoachCalendarEvent, ReviewAttendanceLink
from coach_api.attendance.infrastructure.bound_actual_session import BoundSessionConflict
from coach_api.review_sources import ReviewIdentityConflict
from coach_api.reviews.domain.attendance_projection import (
    LinkConflict,
    digest,
    session_key,
    participant_evidence,
    attendance_seconds,
    public_link,
    expected_targets,
    project_attendance,
)
from coach_api.reviews.infrastructure.attendance_link_reads import saved_links, scoped_snapshot

__all__ = [
    'LinkConflict',
    'digest',
    'session_key',
    'participant_evidence',
    'attendance_seconds',
    'public_link',
    'expected_targets',
    'project_attendance',
    'saved_links',
    'attendance_for_display',
    'scoped_snapshot',
    'owned_context',
    'context_payload',
    'review_attendance_links',
]


def attendance_for_display(record, attendance):
    """Shared read-only presentation; never write corrected rows to Teams snapshots."""
    if record.event_type not in {'mcr', 'progress-review'}:
        return attendance
    try:
        links = saved_links(record)
    except DatabaseError:
        return {**attendance, 'linkWarning': 'Attendance corrections could not be loaded.'}
    return project_attendance(record, attendance, links) if links else attendance


def owned_context(request, event_key, *, lock=False):
    from coach_api.meetings.infrastructure.graph_snapshot import coach_meeting_artifact_record
    owner = authenticated_coach_email(request)
    overlay = None
    if event_key.startswith('imported-review:'):
        from coach_api.migrated_intelligence_views import _association
        overlay, record, _ = _association(request, event_key, lock=lock)
        if not overlay or not record:
            return None, None
    else:
        record = coach_meeting_artifact_record(owner, event_key)
        if record:
            from coach_api.reconciliation_links import for_calendar
            linked = for_calendar(record)
            if linked:
                from coach_api.migrated_intelligence_views import _association
                overlay, resolved, _ = _association(request, f'imported-review:{linked.aptem_review_id}', lock=lock)
                if not overlay or not resolved or resolved.pk != record.pk:
                    return None, None
                record = resolved
        if record and lock:
            record = CoachCalendarEvent.objects.using(record._state.db or 'default').select_for_update().filter(
                pk=record.pk, owner_email__iexact=owner).first()
    if not record or record.owner_email.casefold() != owner.casefold() or record.event_type not in {'mcr', 'progress-review'}:
        return None, None
    return record, overlay


def context_payload(record, snapshot, links):
    attendance = snapshot['attendance']
    learner_rows = [r for r in attendance.get('tracker', []) if r.get('expected') and r.get('role') == 'learner']
    key = session_key(record, attendance)
    active = [link for link in links if link.session_key == key and not link.revoked_at]
    linked_targets = {getattr(link, 'target_key', 'learner') for link in active}
    linked_people = {link.participant_key for link in active}
    targets = [{'key': target_key, 'role': row['role'],
                'name': row.get('displayName') or row.get('name') or row.get('email')}
               for target_key, row in expected_targets(attendance).items()
               if not row.get('attended') and target_key not in linked_targets]
    candidates = []
    if targets:
        for row in attendance.get('tracker', []):
            if row.get('expected') or not row.get('attended'):
                continue
            if sum(r.get('id') == row.get('id') for r in attendance.get('tracker', [])) != 1:
                continue
            try:
                evidence = participant_evidence(attendance, row)
            except LinkConflict:
                continue
            if digest(evidence) not in linked_people:
                candidates.append({'rowId': row['id'], 'key': digest(evidence)})
    return {
        'attendance': project_attendance(record, attendance, links),
        'version': digest([key, attendance, [(l.pk, l.revoked_at) for l in links]]),
        'learner': {'id': record.learner_id, 'name': learner_rows[0].get('displayName') or learner_rows[0].get('name')} if len(learner_rows) == 1 else None,
        'targets': targets,
        'candidates': candidates,
        'history': [public_link(link) for link in links],
        'activeLinks': [public_link(link) for link in links if not link.revoked_at],
    }


@coach_access_required
@csrf_protect
@require_http_methods(['GET', 'POST'])
def review_attendance_links(request, event_key):
    try:
        record, overlay = owned_context(request, event_key)
        if record is None:
            return JsonResponse({'detail': 'Review meeting not found for this coach.'}, status=404)
        db = record._state.db or 'default'
        if request.method == 'GET':
            result = context_payload(record, scoped_snapshot(record, overlay), saved_links(record))
            if overlay is None and record.status == 'in-progress':
                from coach_api.review_rescheduling import require_started_reschedule
                from coach_api.calendar_booking.application.reservations import LearnerCalendarConflict
                try:
                    require_started_reschedule(record, record.status)
                    result['canReschedule'] = True
                except LearnerCalendarConflict:
                    result['canReschedule'] = False
        else:
            try:
                payload = json.loads(request.body)
            except (ValueError, UnicodeDecodeError):
                return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
            if not isinstance(payload, dict) or payload.get('action') not in {'link', 'undo'}:
                return JsonResponse({'detail': 'Choose link or undo.'}, status=400)
            reason = payload.get('reason')
            if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
                return JsonResponse({'detail': 'Enter a reason between 3 and 500 characters.'}, status=400)
            with transaction.atomic(using=db):
                record, overlay = owned_context(request, event_key, lock=True)
                if record is None:
                    raise LinkConflict('Review ownership changed. Reload the Review.')
                snapshot, links = scoped_snapshot(record, overlay), saved_links(record)
                current = context_payload(record, snapshot, links)
                if payload.get('version') != current['version']:
                    raise LinkConflict('Attendance changed. Reload it before confirming.')
                if payload['action'] == 'undo':
                    link = next((l for l in links if l.pk == payload.get('linkId') and not l.revoked_at), None)
                    if not link:
                        raise LinkConflict('This attendance link is no longer active.')
                    link.revoked_by = authenticated_coach_email(request)
                    link.revoked_at = timezone.now()
                    link.revoke_reason = reason.strip()
                    link.save(using=db, update_fields=['revoked_by', 'revoked_at', 'revoke_reason'])
                else:
                    if 'learnerId' in payload and (type(payload['learnerId']) is not int or payload['learnerId'] != record.learner_id):
                        return JsonResponse({'detail': 'Only this Review learner can be selected.'}, status=400)
                    # Existing learner-only clients remain supported; never infer an employer.
                    target_key = payload.get('targetKey', 'learner' if payload.get('learnerId') == record.learner_id else None)
                    target = next((t for t in current['targets'] if t['key'] == target_key), None)
                    if target is None:
                        raise LinkConflict('Select an available expected participant from this Review.')
                    candidate = next((c for c in current['candidates'] if c['key'] == payload.get('participantKey')), None)
                    if candidate is None:
                        raise LinkConflict('This participant cannot be linked. Reload attendance.')
                    row = next(r for r in snapshot['attendance']['tracker'] if r['id'] == candidate['rowId'] and not r.get('expected'))
                    evidence = participant_evidence(snapshot['attendance'], row)
                    ReviewAttendanceLink.objects.using(db).create(calendar_event_id=record.pk,
                        learner_profile_id=record.learner_id, session_key=session_key(record, snapshot['attendance']),
                        target_key=target['key'], target_role=target['role'], target_name=str(target['name'] or '')[:255],
                        participant_key=candidate['key'], evidence=evidence, reason=reason.strip(),
                        confirmed_by=authenticated_coach_email(request))
                result = context_payload(record, snapshot, saved_links(record))
        response = JsonResponse(result)
        response['Cache-Control'] = 'private, no-store'
        return response
    except (LinkConflict, BoundSessionConflict, ReviewIdentityConflict) as exc:
        return JsonResponse({'detail': str(exc)}, status=409)
    except DatabaseError:
        return JsonResponse({'detail': 'Attendance correction storage is unavailable. No change was saved.'}, status=503)
