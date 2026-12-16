"""Quality review of uncertain lecturers. No change to attendance, answers or mail."""
import json

from django.db import DatabaseError, connection, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect

from learner_api.constants import ACCESS_CURRICULUM
from login.permissions import authenticate_request, require_access

from .lecture_attribution import ATTENDANCE, TABLE, teaching_directory
from .models import FeedbackDelivery, FeedbackForm
from .quality_tickets import TEST_FORM_TITLE_PATTERN


def _teachers():
    return {pk: name for staff in teaching_directory().values() for pk, name in staff.items()}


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
    teachers = sorted(_teachers().items(), key=lambda pair: pair[1].casefold()) if rows else []
    return JsonResponse({'lectures': rows, 'teachers': [{'id': pk, 'name': name} for pk, name in teachers]})


def _confirm(body, actor):
    keys = ('deliveryId', 'revision', 'staffId')
    if not isinstance(body, dict) or any(type(body.get(k)) is not int or not 0 < body[k] < 2**53 for k in keys):
        return JsonResponse({'error': 'Select a lecture and a teacher.'}, status=400)
    name = _teachers().get(body['staffId'])
    if not name:
        return JsonResponse({'error': 'Select an active tutor or coach.'}, status=400)
    with transaction.atomic(), connection.cursor() as cursor:
        forms = FeedbackForm.objects.filter(form_type='post_lecture').exclude(title__iregex=TEST_FORM_TITLE_PATTERN)
        delivery = FeedbackDelivery.objects.select_for_update().filter(
            pk=body['deliveryId'], attendance_source=ATTENDANCE, form_id__in=forms.values('id'),
        ).exclude(status='cancelled').first()
        if not delivery:
            return JsonResponse({'error': 'Lecture not found.'}, status=404)
        cursor.execute(f"""UPDATE {TABLE} SET state='confirmed',resolved_name=%s,
            reviewed_by=%s,updated_at=now(),revision=revision+1,next_check_at=NULL
            WHERE delivery_id=%s AND state='review' AND revision=%s""",
                       [name, actor.pk, delivery.pk, body['revision']])
        if cursor.rowcount != 1:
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
