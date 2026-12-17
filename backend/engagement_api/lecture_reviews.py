"""Quality review of uncertain lecturers. No change to attendance, answers or mail."""
import json
import logging

from django.db import DatabaseError, connection, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.csrf import csrf_protect

from learner_api.constants import ACCESS_CURRICULUM
from login.permissions import authenticate_request, require_access

from . import lecture_visitors
from .lecture_attribution import ATTENDANCE, TABLE, decide, evidence, teaching_directory, visiting_speakers
from .models import FeedbackDelivery, FeedbackForm
from .quality_tickets import TEST_FORM_TITLE_PATTERN

logger = logging.getLogger(__name__)


def _teachers(directory):
    return {pk: name for staff in directory.values() for pk, name in staff.items()}


def _speaker_choices(delivery, revision, reason, directory):
    """Bind each choice to the reviewed lecture. Return no raw Teams IDs or email."""
    if delivery.status != 'open' or delivery.tutor_name or not delivery.attendance_reference:
        return {}
    records, artifacts = evidence(delivery.occurrence_key)
    choices = {}

    def add(name, visitor=None):
        binding = [delivery.pk, revision, delivery.occurrence_key, delivery.attendance_reference,
                   delivery.group_id, name]
        if visitor:
            binding.extend([visitor.identity_digest, visitor.email_digest, visitor.name])
        key = salted_hmac('feedback.lecture.speaker', json.dumps(binding), algorithm='sha256').hexdigest()
        choices[key] = (name, visitor)

    if reason == 'staff_identity_ambiguous':
        # Older reviews may already have enough evidence for a single label.
        decision = decide(records, artifacts, directory)
        if decision.state == 'verified' and decision.reason == 'shared_teaching_label':
            add(decision.name)
    speakers, _ = visiting_speakers(delivery, records, artifacts, directory, review=True)
    for visitor in speakers.values():
        name = lecture_visitors.feedback_name(delivery, visitor)
        if name:
            add(name, visitor)
    return choices


def _queue():
    with connection.cursor() as cursor:
        cursor.execute(f'''SELECT a.delivery_id, d.session_title, d.starts_at, a.scheduled_name,
              a.reason, a.revision, d.group_name
            FROM {TABLE} a JOIN "Feedback".feedback_deliveries d ON d.id=a.delivery_id
            JOIN "Feedback".feedback_forms f ON f.id=d.form_id
            WHERE a.state='review' AND d.attendance_source=%s AND d.status<>'cancelled'
              AND f.form_type='post_lecture' AND f.title !~* %s
            ORDER BY d.starts_at DESC, a.delivery_id DESC''', [ATTENDANCE, TEST_FORM_TITLE_PATTERN])
        rows = [dict(id=pk, session=title, startsAt=start, scheduled=scheduled,
                     reason=reason, revision=revision, group=group)
                for pk, title, start, scheduled, reason, revision, group in cursor.fetchall()]
    directory = teaching_directory() if rows else {}
    teachers = sorted(_teachers(directory).items(), key=lambda pair: pair[1].casefold())
    if rows and lecture_visitors.installed():
        deliveries = FeedbackDelivery.objects.filter(status='open', tutor_name='').exclude(
            attendance_reference='').in_bulk([row['id'] for row in rows])
        for row in rows:
            delivery = deliveries.get(row['id'])
            if not delivery:
                continue
            try:
                with transaction.atomic():
                    choices = _speaker_choices(delivery, row['revision'], row['reason'], directory)
            except (DatabaseError, ValueError, TypeError, KeyError, AttributeError) as exc:
                # Keep staff review available if a single saved report is incomplete.
                logger.warning('Speaker lookup failed for feedback delivery %s (%s)', delivery.pk, type(exc).__name__)
                row['speakersUnavailable'] = True
                continue
            row['speakers'] = [
                {'key': key, 'name': name, 'visiting': bool(visitor),
                 'displayName': visitor.name if visitor else name}
                for key, (name, visitor) in choices.items()
            ]
    return JsonResponse({'lectures': rows, 'teachers': [{'id': pk, 'name': name} for pk, name in teachers]})


def _confirm(body, actor):
    if (not isinstance(body, dict) or ('staffId' in body) == ('speakerKey' in body)
            or any(type(body.get(k)) is not int or not 0 < body[k] < 2**53 for k in ('deliveryId', 'revision'))):
        return JsonResponse({'error': 'Select a lecture and a teacher.'}, status=400)
    if 'speakerKey' in body:
        if not isinstance(body['speakerKey'], str) or len(body['speakerKey']) != 64:
            return JsonResponse({'error': 'Select a speaker from this lecture.'}, status=400)
    else:
        staff_id = body['staffId']
        if type(staff_id) is not int or not 0 < staff_id < 2**53:
            return JsonResponse({'error': 'Select a lecture and a teacher.'}, status=400)
        name = _teachers(teaching_directory()).get(staff_id)
        if not name:
            return JsonResponse({'error': 'Select an active tutor or coach.'}, status=400)
    with transaction.atomic(), connection.cursor() as cursor:
        forms = FeedbackForm.objects.filter(form_type='post_lecture').exclude(title__iregex=TEST_FORM_TITLE_PATTERN)
        delivery = FeedbackDelivery.objects.select_for_update().filter(
            pk=body['deliveryId'], attendance_source=ATTENDANCE, form_id__in=forms.values('id'),
        ).exclude(status='cancelled').first()
        if not delivery:
            return JsonResponse({'error': 'Lecture not found.'}, status=404)
        cursor.execute(f"""SELECT reason FROM {TABLE} WHERE delivery_id=%s AND state='review'
            AND revision=%s FOR UPDATE""", [delivery.pk, body['revision']])
        row = cursor.fetchone()
        if not row:
            return JsonResponse({'error': 'This review has changed. Reload the list.'}, status=409)
        reason = row[0]
        if 'speakerKey' in body:
            choices = _speaker_choices(delivery, body['revision'], reason, teaching_directory())
            choice = choices.get(body['speakerKey'])
            if not choice:
                return JsonResponse({'error': 'This speaker is no longer available. Reload the list.'}, status=409)
            name, visitor = choice
            if visitor and lecture_visitors.feedback_name(delivery, visitor, remember=True) != name:
                transaction.set_rollback(True)
                return JsonResponse({'error': 'The visiting lecturer has changed. Reload the list.'}, status=409)
            reason = 'visiting_lecturer' if visitor else 'shared_teaching_label'
        cursor.execute(f"""UPDATE {TABLE} SET state='confirmed',resolved_name=%s,reason=%s,
            reviewed_by=%s,updated_at=now(),revision=revision+1,next_check_at=NULL
            WHERE delivery_id=%s AND state='review' AND revision=%s""",
                       [name, reason, actor.pk, delivery.pk, body['revision']])
        if cursor.rowcount != 1:
            transaction.set_rollback(True)
            return JsonResponse({'error': 'This review has changed. Reload the list.'}, status=409)
        FeedbackDelivery.objects.filter(pk=delivery.pk).update(tutor_name=name, updated_at=timezone.now())
    return JsonResponse({'confirmed': delivery.pk, 'teacher': name})


@csrf_protect
@require_access(ACCESS_CURRICULUM)
def review(request):
    try:
        if request.method == 'GET':
            result = _queue()
        elif request.method == 'POST':
            if len(request.body) > 1024:
                return JsonResponse({'error': 'Request too large.'}, status=413)
            result = _confirm(json.loads(request.body), authenticate_request(request))
        else:
            return JsonResponse({'error': 'Method not allowed.'}, status=405)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'The review data is invalid.'}, status=400)
    except DatabaseError:
        return JsonResponse({'error': 'Could not verify the lecturer. Reload the review list.'}, status=503)
    result['Cache-Control'] = 'private, no-store'
    return result
