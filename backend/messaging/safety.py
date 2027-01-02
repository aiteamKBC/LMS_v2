"""Reporting a message, blocking a learner, and reviewing reports."""
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone

from login.models import LoginAccount

from . import files, images, voices
from .members import LEARNER, AccessError, authenticate_reviewer
from .models import Attachment, Block, Message, Report, Thread
from .views import PAGE_SIZE, endpoint, error, number, only, read_json, thread_for


@endpoint('POST')
def report(request, person, directory, message_id):
    message = Message.objects.filter(pk=message_id).first()
    # Only a message this person can read now. A guessed id looks the same as a missing one.
    if message is None:
        raise AccessError()
    thread_for(message.thread_id, person, directory)
    data = read_json(request)
    only(data, 'reason', 'note')
    reason, note = data['reason'], data.get('note', '')
    if reason not in Report.REASONS or not isinstance(note, str) or len(note) > 500 or '\x00' in note:
        raise ValueError
    if message.account_id == person.account_id:
        return error('You cannot report your own message.', 400)
    saved, created = Report.objects.get_or_create(message=message, account_id=person.account_id, defaults={
        'reporter_name': person.name, 'reason': reason, 'note': note.strip(), 'body': message.body})
    return JsonResponse({'id': saved.pk, 'createdAt': saved.created_at.isoformat()}, status=201 if created else 200)


def _learner(person):
    if person.kind != LEARNER:
        raise AccessError('Only learners can block each other.')


@endpoint('GET', 'POST')
def blocks(request, person, directory):
    _learner(person)
    if request.method == 'GET':
        rows = list(Block.objects.filter(blocker_id=person.subject_id).order_by('-created_at', '-pk'))
        names = directory.learners([row.blocked_id for row in rows])
        return JsonResponse({'blocks': [{
            'id': str(row.blocked_id), 'name': names[row.blocked_id].name if row.blocked_id in names else 'Former classmate',
            'createdAt': row.created_at.isoformat()} for row in rows]})
    data = read_json(request)
    only(data, 'recipientId')
    other = directory.learner(number(data['recipientId']))
    if not person.group_id or other.group_id != person.group_id or other.subject_id == person.subject_id:
        raise AccessError()
    first, second = sorted([person.subject_id, other.subject_id])
    with transaction.atomic():
        # Wait for a message already being saved, so none can appear after the block.
        list(Thread.objects.select_for_update().filter(kind=Thread.PEER, learner_a=first, learner_b=second).order_by('pk'))
        _, created = Block.objects.get_or_create(blocker_id=person.subject_id, blocked_id=other.subject_id)
    return JsonResponse({'id': str(other.subject_id), 'blocked': True}, status=201 if created else 200)


@endpoint('DELETE')
def unblock(request, person, directory, learner_id):
    # Allowed after either learner has moved group, and when there is nothing to undo.
    _learner(person)
    Block.objects.filter(blocker_id=person.subject_id, blocked_id=learner_id).delete()
    return JsonResponse({'id': str(learner_id), 'blocked': False})


def _describe(rows, directory):
    groups = directory.group_names({row.message.thread.group_id for row in rows})
    closers = dict(LoginAccount.objects.filter(pk__in={row.closed_by for row in rows if row.closed_by})
                   .values_list('pk', 'display_name'))
    pictures = images.for_messages([row.message for row in rows])
    return [{
        'id': row.pk, 'reason': row.reason, 'note': row.note, 'reportedBy': row.reporter_name,
        'createdAt': row.created_at.isoformat(),
        'message': {'body': row.body, 'images': pictures.get(row.message_id, []), 'voice': voices.describe(row.message), 'file': files.describe(row.message),
                    'sender': row.message.sender_name, 'senderRole': row.message.sender_role,
                    'createdAt': row.message.created_at.isoformat()},
        'conversation': {'kind': row.message.thread.kind, 'group': groups.get(row.message.thread.group_id, '')},
        'closedAt': row.closed_at.isoformat() if row.closed_at else None,
        'closedBy': (closers.get(row.closed_by) or 'Staff') if row.closed_by else None,
    } for row in rows]


@endpoint('GET', who=authenticate_reviewer)
def reports(request, account, directory):
    status = request.GET.get('status', 'open')
    if status not in ('open', 'closed'):
        raise ValueError
    rows = Report.objects.filter(closed_at__isnull=status == 'open').select_related('message__thread').order_by('-pk')
    before = number(request.GET.get('before') or 0)
    if before:
        rows = rows.filter(pk__lt=before)
    rows = list(rows[:PAGE_SIZE + 1])
    more, rows = len(rows) > PAGE_SIZE, rows[:PAGE_SIZE]
    return JsonResponse({'reports': _describe(rows, directory), 'before': rows[-1].pk if more else None})


@endpoint('POST', who=authenticate_reviewer)
def close(request, account, directory, report_id):
    row = Report.objects.select_related('message__thread').filter(pk=report_id).first()
    if row is None:
        return error('Report not found.', 404)
    if account.pk in (row.message.account_id, row.account_id):
        return error('A report you are part of must be closed by another reviewer.', 403)
    # The first reviewer to close it stays on the record.
    Report.objects.filter(pk=report_id, closed_at__isnull=True).update(closed_at=timezone.now(), closed_by=account.pk)
    row.refresh_from_db(fields=['closed_at', 'closed_by'])
    return JsonResponse(_describe([row], directory)[0])


@endpoint('GET', who=authenticate_reviewer)
def image(request, account, directory, report_id, image_id):
    """A picture in a reported message, also after its sender deleted it."""
    row = Report.objects.filter(pk=report_id).first()
    found = row and Attachment.objects.select_related('message').filter(pk=image_id, message_id=row.message_id).first()
    if not found:
        return error('Picture not found.', 404)
    return images.respond(found, request.GET.get('size') == 'small', cache=False)


@endpoint('GET', who=authenticate_reviewer)
def voice(request, account, directory, report_id):
    """A reported voice message, also after its sender deleted it."""
    row = Report.objects.select_related('message').filter(pk=report_id, message__voice_id__isnull=False).first()
    if row is None:
        return error('Voice message not found.', 404)
    return voices.respond(row.message, cache=False)


@endpoint('GET', who=authenticate_reviewer)
def file(request, account, directory, report_id):
    """A reported document, also after its sender deleted it."""
    row = Report.objects.select_related('message').filter(pk=report_id, message__file_id__isnull=False).first()
    if row is None:
        return error('File not found.', 404)
    return files.respond(row.message)
