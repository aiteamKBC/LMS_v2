"""Per-form invitation copy and the same branded renderer for preview and send."""
from base64 import b64encode
import re

from django.db import DatabaseError
from django.http import JsonResponse
from django.template.loader import render_to_string

from login import email_azure
from .event_emails import EVENT_LOGO_CID, event_logo_attachment
from .event_feedback import TOKEN_TTL
from .helpers import json_body, json_error
from .models import FeedbackAttendeeEmailSetting, FeedbackForm
from .permissions import actor_name, require_staff

DEFAULT_SUBJECT = 'Feedback: {{form_title}}'
TEMPLATES = [
    {'key': 'default', 'name': 'Default invitation', 'subject': DEFAULT_SUBJECT,
     'body': 'Hello {{recipient_name}},\n\nWe would love to hear about your experience. Your feedback helps us improve future events.'},
    {'key': 'thanks', 'name': 'Thank you for attending', 'subject': 'Thank you for joining {{form_title}}',
     'body': 'Hello {{recipient_name}},\n\nThank you for attending {{form_title}}. We appreciate your time and would love to hear what worked well and what we could improve.\n\nKind regards,\nKent Business College'},
    {'key': 'brief', 'name': 'Short invitation', 'subject': DEFAULT_SUBJECT,
     'body': 'Hello {{recipient_name}},\n\nPlease share your feedback on {{form_title}} using the button below. Thank you for helping us improve.'},
]
VARIABLES = re.compile(r'\{\{\s*([a-zA-Z_]+)\s*\}\}')


def saved_copy(form):
    setting = FeedbackAttendeeEmailSetting.objects.filter(form=form).first()
    return {'subject': setting.subject, 'body': setting.body} if setting else {
        'subject': TEMPLATES[0]['subject'], 'body': TEMPLATES[0]['body'],
    }


def clean_copy(payload):
    if not isinstance(payload, dict) or set(payload) - {'subject', 'body', 'action'}:
        raise ValueError('Only the email subject and message can be changed.')
    subject, body = payload.get('subject'), payload.get('body')
    if not isinstance(subject, str) or not subject.strip() or len(subject.strip()) > 255 or '\r' in subject or '\n' in subject:
        raise ValueError('Enter a subject of at most 255 characters on one line.')
    if not isinstance(body, str) or not body.strip() or len(body.strip()) > 10000:
        raise ValueError('Enter a message of at most 10,000 characters.')
    for value in (subject, body):
        unknown = set(VARIABLES.findall(value)) - {'recipient_name', 'form_title'}
        if unknown:
            raise ValueError('Use Recipient name or Form title from the insert buttons.')
        remaining = VARIABLES.sub('', value)
        if (re.search(r'\{\{|\}\}|\b(?:recipient_name|form_title)\b', remaining)
                or re.search(r'\{\{\{|\}\}\}', value)):
            raise ValueError('A personalised field is incomplete. Remove it and use the insert buttons to add it again.')
    return {'subject': subject.strip(), 'body': body.strip()}


def render_invitation(form, recipient_name, link, copy):
    values = {'recipient_name': str(recipient_name), 'form_title': str(form.title)}
    def personalize(value):
        return VARIABLES.sub(lambda match: values[match.group(1)], value)
    subject = personalize(copy['subject']).replace('\r', ' ').replace('\n', ' ')[:255]
    message = personalize(copy['body'])
    html = render_to_string('engagement_api/attendee_invitation_email.html', {
        'recipient_name': recipient_name, 'form_title': form.title, 'form_link': link,
        'expiry_days': TOKEN_TTL.days, 'logo_cid': EVENT_LOGO_CID, 'message': message,
    })
    text = (f'{message}\n\nOpen feedback form:\n{link}\n\n'
            f'This personal link expires in {TOKEN_TTL.days} days. Please do not share it.')
    return subject, text, html


@require_staff
def email_setting(request, pk):
    form = FeedbackForm.objects.filter(pk=pk, form_type='attendee_feedback').first()
    if form is None:
        return json_error('Online Event Feedback form not found.', status=404)
    if request.method not in {'GET', 'PATCH', 'POST'}:
        return json_error('Method not allowed.', status=405)
    try:
        if request.method == 'GET':
            sender = email_azure.mail_config()['sender']
            return JsonResponse({'setting': saved_copy(form), 'templates': TEMPLATES,
                                 'sender': sender, 'replyTo': sender})
        payload = json_body(request)
        copy = clean_copy(payload)
        if request.method == 'PATCH':
            FeedbackAttendeeEmailSetting.objects.update_or_create(
                form=form, defaults={**copy, 'updated_by': actor_name(request) or 'Staff'},
            )
            return JsonResponse({'setting': copy})
        if payload.get('action') != 'preview':
            return json_error('Choose preview to review this email.')
        preview_link = f'/engagement/reports/feedback/forms/{form.pk}/preview'
        subject, _, html = render_invitation(form, 'Example attendee', preview_link, copy)
        # Preview links open the existing staff-only, read-only form page. Real
        # invitations retain their recipient token and normal email link.
        html = html.replace(f'href="{preview_link}"', f'href="{preview_link}" target="_blank" rel="noopener noreferrer"')
        logo = event_logo_attachment()
        html = html.replace(f'cid:{EVENT_LOGO_CID}', 'data:image/png;base64,' + b64encode(logo['content']).decode('ascii'))
        response = JsonResponse({'subject': subject, 'html': html})
        response['Cache-Control'] = 'no-store'
        return response
    except ValueError as exc:
        return json_error(str(exc))
    except DatabaseError:
        return json_error('Email settings are temporarily unavailable. Your changes have not been saved.', status=503)
