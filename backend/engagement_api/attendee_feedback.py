"""Independent spreadsheet feedback; learner ownership and private guest links."""
from __future__ import annotations

import logging
import csv
from io import BytesIO, StringIO
from itertools import islice

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Case, When, Value, IntegerField
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse
from django.utils import timezone

from .assignment_notices import queue_attendee_recipient
from openpyxl import load_workbook

from login import email_azure
from login.models import LoginAccount
from login.security import generate_token, hash_token

from . import response_emails
from .event_feedback import MAX_ROWS, MAX_UPLOAD_BYTES, TOKEN_TTL, event_feedback_link
from .event_emails import EVENT_LOGO_CID, event_logo_attachment
from .attendee_emails import clean_copy, render_invitation, saved_copy
from .helpers import json_body, json_error
from .models import FeedbackEventRecipient, FeedbackForm
from .permissions import require_staff

logger = logging.getLogger(__name__)
FORM_TYPE = 'attendee_feedback'
HEADERS = {
    'name': {'name', 'full name', 'attendee name', 'الاسم'},
    'email': {'email', 'email address', 'البريد', 'البريد الإلكتروني'},
    'organization': {'organization', 'organisation', 'company', 'المؤسسة', 'الشركة'},
}


def learner_matches(emails):
    rows = LoginAccount.objects.filter(subject_type='learner').annotate(
        normalized_email=Lower(Trim('email')),
    ).filter(normalized_email__in=emails).values_list('normalized_email', 'subject_id')
    matches = {}
    for email, learner_id in rows:
        matches.setdefault(email, set()).add(str(learner_id))
    return matches


def parse_attendees(upload, *, form_id=None):
    """Every nonblank row is an attendee; this never records curriculum attendance."""
    if upload is None or not 0 < upload.size <= MAX_UPLOAD_BYTES:
        raise ValueError('Choose an Excel .xlsx or UTF-8 CSV file up to 5 MB.')
    suffix = str(upload.name).rsplit('.', 1)[-1].lower()
    if suffix not in {'xlsx', 'csv'}:
        raise ValueError('Upload an Excel .xlsx or CSV file.')
    try:
        if suffix == 'xlsx':
            workbook = load_workbook(BytesIO(upload.read()), read_only=True, data_only=True)
            try:
                rows = list(islice(workbook.active.iter_rows(values_only=True), MAX_ROWS + 2))
            finally:
                workbook.close()
        else:
            rows = list(islice(csv.reader(StringIO(upload.read().decode('utf-8-sig'))), MAX_ROWS + 2))
    except Exception as exc:
        raise ValueError('The spreadsheet could not be read. CSV files must use UTF-8 encoding.') from exc
    if not rows:
        raise ValueError('The spreadsheet is empty.')
    if len(rows) - 1 > MAX_ROWS:
        raise ValueError(f'Spreadsheets can contain at most {MAX_ROWS} data rows.')
    headers = [' '.join(str(cell or '').strip().casefold().replace('_', ' ').split()) for cell in rows[0]]
    columns = {}
    for key, aliases in HEADERS.items():
        positions = [index for index, header in enumerate(headers) if header in aliases]
        if len(positions) > 1 or (key != 'organization' and not positions):
            raise ValueError(f'The spreadsheet needs one {key.title()} column. Organization is optional.')
        columns[key] = positions[0] if positions else None
    attendees, errors, seen = [], [], set()
    for number, row in enumerate(rows[1:], start=2):
        def cell(key):
            index = columns[key]
            return str(row[index] if index is not None and index < len(row) and row[index] is not None else '').strip()
        name, email, organization = cell('name'), cell('email').casefold(), cell('organization')
        if not any((name, email, organization)):
            continue
        problems = []
        if not name or len(name) > 255:
            problems.append('name is required and must be at most 255 characters')
        try:
            validate_email(email)
            if len(email) > 320:
                raise ValidationError('Email too long')
        except ValidationError:
            problems.append('email is invalid')
        if len(organization) > 255:
            problems.append('organization must be at most 255 characters')
        if email in seen:
            problems.append('email is duplicated')
        seen.add(email)
        if problems:
            errors.append({'row': number, 'error': ', '.join(problems)})
        else:
            attendees.append({'row': number, 'name': name, 'email': email, 'organization': organization})
    if not attendees and not errors:
        raise ValueError('Add at least one attendee to the spreadsheet.')
    matches = learner_matches([item['email'] for item in attendees])
    existing = dict(FeedbackEventRecipient.objects.filter(
        form_id=form_id, attendee_email__in=[item['email'] for item in attendees],
    ).values_list('attendee_email', 'enrolment_id')) if form_id is not None else {}
    for item in attendees:
        if item['email'] in existing:
            item['learnerId'] = existing[item['email']] or None
            continue
        ids = matches.get(item['email'], set())
        if len(ids) > 1:
            errors.append({'row': item['row'], 'error': 'email matches more than one learner; resolve the accounts before importing'})
        item['learnerId'] = next(iter(ids)) if len(ids) == 1 else None
    return {'attendees': attendees, 'errors': errors, 'attendeeCount': len(attendees),
            'organizationSupplied': columns['organization'] is not None,
            'learnerCount': sum(bool(item['learnerId']) for item in attendees),
            'guestCount': sum(not item['learnerId'] for item in attendees)}


@transaction.atomic
def import_attendees(form_id, preview):
    form = FeedbackForm.objects.select_for_update().get(pk=form_id, form_type=FORM_TYPE, status='published', is_current=True)
    if preview['errors']:
        raise ValueError('Fix the spreadsheet errors before importing.')
    if form.sections.filter(questions__question_type='photo_upload').exists():
        raise ValueError('Online Event Feedback does not support photo uploads.')
    created = 0
    for item in preview['attendees']:
        # Additive import: never revoke people omitted from a later spreadsheet,
        # reassign an existing response, or requeue an invitation already sent.
        recipient, added = FeedbackEventRecipient.objects.get_or_create(
            form=form, attendee_email=item['email'],
            defaults={'attendee_name': item['name'], 'organization': item['organization'],
                      'enrolment_id': item['learnerId'] or '', 'attendance_source': 'spreadsheet',
                      'attendance_reference': f'row:{item["row"]}',
                      'invite_status': 'sent' if item['learnerId'] else 'pending'},
        )
        created += int(added)
        if added:
            queue_attendee_recipient(recipient)
        if not added:
            recipient.attendee_name = item['name']
            fields = ['attendee_name', 'updated_at']
            if preview['organizationSupplied']:
                recipient.organization = item['organization']
                fields.append('organization')
            recipient.save(update_fields=fields)
    return created


def send_pending(form_id, *, retry_failed=True):
    """Bound each batch and lock/recheck each recipient to avoid concurrent resends."""
    copy = clean_copy(saved_copy(FeedbackForm.objects.get(pk=form_id, form_type=FORM_TYPE)))
    mail_config = response_emails.quality_mail_config()
    ids = list(FeedbackEventRecipient.objects.filter(
        form_id=form_id, enrolment_id='', revoked_at__isnull=True,
        invite_status__in=['pending', 'failed'] if retry_failed else ['pending'],
    ).order_by(Case(When(invite_status='pending', then=Value(0)), default=Value(1), output_field=IntegerField()),
               'id').values_list('id', flat=True)[:100])
    sent = failed = 0
    for identifier in ids:
        with transaction.atomic():
            # Keep the lock query join-free: form is nullable for event rosters,
            # and PostgreSQL cannot lock the nullable side of that outer join.
            recipient = FeedbackEventRecipient.objects.select_for_update().get(pk=identifier)
            if recipient.invite_status == 'sent' or recipient.revoked_at or recipient.learner_id:
                continue
            form = recipient.form
            if form.status != 'published' or form.form_type != FORM_TYPE:
                continue
            token = generate_token()
            recipient.token_hash = hash_token(token)
            recipient.token_expires_at = timezone.now() + TOKEN_TTL
            link = event_feedback_link(token)
            subject, text, html = render_invitation(form, recipient.attendee_name, link, copy)
            try:
                delivered, _ = email_azure.send_mail(to=recipient.attendee_email, subject=subject,
                                                    text_body=text, html_body=html, save_to_sent=True,
                                                    attachments=[event_logo_attachment()],
                                                    sender_name='KBC Quality Support',
                                                    sender_mailbox=response_emails.QUALITY_MAILBOX,
                                                    reply_to=response_emails.QUALITY_MAILBOX, redact_logs=True,
                                                    **({'configuration': mail_config} if mail_config is not None else {}))
            except Exception:
                logger.warning('Attendee invitation transport failed for recipient %s', recipient.pk)
                delivered = False
            recipient.invite_status = 'sent' if delivered else 'failed'
            recipient.invitation_sent_at = timezone.now() if delivered else None
            recipient.invitation_error = '' if delivered else 'Email delivery failed. Retry this invitation.'
            recipient.save(update_fields=['token_hash', 'token_expires_at', 'invite_status',
                                         'invitation_sent_at', 'invitation_error', 'updated_at'])
            sent += int(delivered)
            failed += int(not delivered)
    remaining = FeedbackEventRecipient.objects.filter(
        form_id=form_id, enrolment_id='', revoked_at__isnull=True, invite_status__in=['pending', 'failed'],
    ).count()
    pending = FeedbackEventRecipient.objects.filter(
        form_id=form_id, enrolment_id='', revoked_at__isnull=True, invite_status='pending',
    ).count()
    return {'sent': sent, 'failed': failed, 'remaining': remaining, 'pending': pending}


@require_staff
def roster(request, pk):
    form = FeedbackForm.objects.filter(pk=pk, form_type=FORM_TYPE).first()
    if form is None:
        return json_error('Online Event Feedback form not found.', status=404)
    if request.method == 'GET':
        return JsonResponse({'recipients': [{
            'id': row.id, 'name': row.attendee_name, 'email': row.attendee_email,
            'organization': row.organization, 'learnerId': row.learner_id or None,
            'inviteStatus': row.invite_status, 'error': row.invitation_error,
        } for row in form.attendee_recipients.filter(revoked_at__isnull=True).order_by('id')]})
    if request.method != 'POST':
        return json_error('Method not allowed.', status=405)
    if form.status != 'published' or not form.is_current:
        return json_error('Publish the current form before importing or sending invitations.', status=409)
    if request.FILES:
        try:
            preview = parse_attendees(request.FILES.get('file'), form_id=form.id)
            result = {'preview': {**preview, 'attendees': preview['attendees'][:100],
                                  'attendeePreviewTruncated': len(preview['attendees']) > 100}}
            if request.POST.get('preview', 'true') == 'false':
                result['added'] = import_attendees(form.id, preview)
                result.update(send_pending(form.id))
            return JsonResponse(result)
        except (ValueError, FeedbackForm.DoesNotExist) as exc:
            return json_error(str(exc) or 'Published form not found.')
    payload = json_body(request)
    if not isinstance(payload, dict) or payload.get('action') not in {'retry', 'continue'}:
        return json_error('Choose a spreadsheet or retry pending invitations.')
    try:
        return JsonResponse(send_pending(form.id, retry_failed=payload['action'] == 'retry'))
    except ValueError as exc:
        return json_error(str(exc))
