"""Public feedback collection with no lookup of accounts or assigned responses."""

import json
import logging
import uuid
from collections import defaultdict
from datetime import timedelta
from functools import wraps
from types import SimpleNamespace

from django.core import signing
from django.core.exceptions import RequestDataTooBig, ValidationError
from django.core.validators import validate_email
from django.db import DatabaseError, ProgrammingError, transaction
from django.db.models import Q
from django.db.models.functions import Lower, Trim
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from learner_api.models import Employer, EnrolmentUser, LearnerProfile
from login.models import LoginAccount
from .feedback import _answer_empty, _section_dict, _valid_answer
from .helpers import json_body, json_error
from .models import FeedbackForm, FeedbackQrPublication, FeedbackQrResponse
from .permissions import require_staff
from .review_feedback import EMPLOYER_REVIEW_FORM_TYPE


PUBLIC_TYPES = set(dict(FeedbackForm.TYPE_CHOICES)) - {'post_lecture'}
TOKEN_SALT = 'engagement.qr_feedback.v1'
TOKEN_AGE = timedelta(hours=2)
LAYOUT_CONFIG = ('options', 'min', 'max', 'minLabel', 'maxLabel', 'display', 'labels', 'linkLabel', 'linkUrl')
UNAVAILABLE = 'No feedback form is available for this type right now.'
TEMPORARILY_UNAVAILABLE = 'Feedback is temporarily unavailable. Please try again later.'
logger = logging.getLogger(__name__)


def is_missing_qr_storage(error):
    cause = error.__cause__
    if getattr(cause, 'sqlstate', None) != '42P01':
        return False
    if not any(table in str(cause) for table in ('feedback_qr_publications', 'feedback_qr_responses')):
        return False
    logger.error('Feedback QR database tables are missing. Check engagement_api migration 0021_feedback_qr.')
    return True


def _require_qr_storage(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except ProgrammingError as error:
            if not is_missing_qr_storage(error):
                raise
            return json_error(TEMPORARILY_UNAVAILABLE, status=503)
    return wrapped


def _layout(form):
    sections = [_section_dict(section) for section in form.sections.all()]
    questions = [question for section in sections for question in section['questions']]
    if not questions or any(question['type'] == 'photo_upload' for question in questions):
        raise ValueError('Use a form with at least one question and no photo uploads for the QR link.')
    for question in questions:
        question['config'] = {key: question['config'][key] for key in LAYOUT_CONFIG if key in question['config']}
    return {'title': form.title, 'description': form.description, 'instructions': form.instructions, 'sections': sections}


def _is_open(form):
    now = timezone.now()
    return (form.status == 'published' and form.is_current
            and (form.start_date is None or form.start_date <= now)
            and (form.due_date is None or now <= form.due_date))


@never_cache
@require_staff
@require_http_methods(['GET', 'PATCH'])
@csrf_protect
@_require_qr_storage
def publication(request, form_id):
    if request.method == 'GET':
        form = FeedbackForm.objects.filter(pk=form_id, form_type__in=PUBLIC_TYPES).first()
        if form is None:
            return json_error('Feedback form not found.', status=404)
        current = FeedbackQrPublication.objects.filter(form_type=form.form_type).select_related('form').first()
        return JsonResponse({'publication': _publication_summary(current)})

    payload = json_body(request)
    if not isinstance(payload, dict) or type(payload.get('enabled')) is not bool:
        return json_error('Choose whether to publish or remove the form from the QR link.')

    with transaction.atomic():
        form = FeedbackForm.objects.select_for_update().prefetch_related('sections__questions').filter(
            pk=form_id, form_type__in=PUBLIC_TYPES,
        ).first()
        if form is None:
            return json_error('Feedback form not found.', status=404)
        if not payload['enabled']:
            FeedbackQrPublication.objects.filter(form_type=form.form_type, form_id=form.pk).delete()
            current = FeedbackQrPublication.objects.filter(form_type=form.form_type).select_related('form').first()
            return JsonResponse({'publication': _publication_summary(current)})
        if form.status != 'published' or not form.is_current:
            return json_error('Publish the current version before making it available by QR.', status=409)
        try:
            layout = _layout(form)
        except ValueError as error:
            return json_error(str(error))
        current, _ = FeedbackQrPublication.objects.update_or_create(form_type=form.form_type, defaults={
            'form': form, 'revision': uuid.uuid4(), 'layout': layout,
        })
        return JsonResponse({'publication': _publication_summary(current)})


def _publication_summary(publication):
    if publication is None:
        return None
    return {'formId': publication.form_id, 'title': publication.layout['title'], 'available': _is_open(publication.form)}


def _email(value):
    if not isinstance(value, str) or len(value.strip()) > 320:
        return None
    address = value.strip()
    try:
        validate_email(address)
    except ValidationError:
        return None
    return address


def _email_digest(email):
    return salted_hmac(TOKEN_SALT, email, algorithm='sha256').hexdigest()


@never_cache
@require_GET
def csrf(request):
    return JsonResponse({'csrfToken': get_token(request)})


@never_cache
@require_POST
@csrf_protect
@_require_qr_storage
def access(request):
    try:
        if len(request.body) > 128 * 1024:
            return json_error('Your feedback is too long.', status=413)
        payload = json_body(request)
    except RequestDataTooBig:
        return json_error('Your feedback is too long.', status=413)
    if not isinstance(payload, dict):
        return json_error('Invalid feedback request.')
    form_type = payload.get('formType')
    if not isinstance(form_type, str) or form_type not in PUBLIC_TYPES:
        return json_error(UNAVAILABLE, status=404)
    email = _email(payload.get('email'))
    if not email:
        return json_error('Enter a valid email address.')
    if payload.get('action') == 'submit':
        return _submit(form_type, email, payload.get('token'), payload.get('answers'))
    if payload.get('action') != 'open':
        return json_error('Invalid feedback action.')

    current = FeedbackQrPublication.objects.select_related('form').filter(pk=form_type).first()
    if current is None or not _is_open(current.form):
        return json_error(UNAVAILABLE, status=404)
    token = signing.dumps({'response': str(uuid.uuid4()), 'revision': str(current.revision),
                           'type': form_type, 'email': _email_digest(email)}, salt=TOKEN_SALT)
    return JsonResponse({'form': current.layout, 'token': token})


def _validated_answers(layout, answers):
    if not isinstance(answers, dict):
        raise ValueError('Provide answers for this feedback form.')
    questions = {str(q['id']): q for section in layout['sections'] for q in section['questions']}
    if answers.keys() - questions.keys():
        raise ValueError('One or more questions do not belong to this feedback form.')
    for identifier, question in questions.items():
        item = SimpleNamespace(question_type=question['type'], config=question['config'])
        value = answers.get(identifier)
        if not _valid_answer(item, value) or (isinstance(value, dict) and set(value) - {'firstName', 'lastName'}):
            raise ValueError('Check the format of your answers.')
        if question['required'] and (_answer_empty(item, value) or isinstance(value, str) and not value.strip()):
            raise ValueError('Complete all required questions.')
    encoded = json.dumps(answers, allow_nan=False, ensure_ascii=False)
    if '\\u0000' in encoded:
        raise ValueError('Check the format of your answers.')
    encoded.encode('utf-8')


def _submit(form_type, email, token, answers):
    if not isinstance(token, str) or len(token) > 1024:
        return json_error('Reopen the feedback form to submit your response.', status=400)
    try:
        claim = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_AGE)
        response_id = uuid.UUID(claim['response'])
        revision = uuid.UUID(claim['revision'])
        if claim['type'] != form_type or not constant_time_compare(claim['email'], _email_digest(email)):
            raise ValueError('Unmatched feedback request.')
    except (signing.BadSignature, KeyError, TypeError, ValueError, AttributeError):
        return json_error('Reopen the feedback form to submit your response.', status=400)

    with transaction.atomic():
        current = FeedbackQrPublication.objects.select_for_update().filter(pk=form_type).first()
        if FeedbackQrResponse.objects.filter(pk=response_id).exists():
            return JsonResponse({'submitted': True})
        if current is None or current.revision != revision or not _is_open(current.form):
            return json_error('The form has changed or closed. Open it again to continue.', status=409)
        try:
            _validated_answers(current.layout, answers)
        except (TypeError, OverflowError, UnicodeError):
            return json_error('Check the format of your answers.')
        except ValueError as error:
            return json_error(str(error))
        layout = {**current.layout, 'sourceFormId': current.form_id, 'sourceTemplateKey': str(current.form.template_key)}
        FeedbackQrResponse.objects.create(pk=response_id, form_type=form_type, email=email, layout=layout, answers=answers)
    return JsonResponse({'submitted': True}, status=201)


def response_summaries(*, form_id=None, template_key=None, status=None, respondent=None, submitted_from=None, submitted_until=None):
    """Staff response listing, separate from assignment analytics."""
    if status and status != 'completed':
        return []
    rows = FeedbackQrResponse.objects.order_by('-submitted_at', '-id')
    if form_id:
        match = Q(layout__sourceFormId=int(form_id))
        if template_key:
            match |= Q(layout__sourceTemplateKey=str(template_key))
        rows = rows.filter(match)
    if respondent:
        rows = rows.filter(email__icontains=respondent)
    if submitted_from:
        rows = rows.filter(submitted_at__gte=submitted_from)
    if submitted_until:
        rows = rows.filter(submitted_at__lt=submitted_until)
    summaries = [
        {'id': str(row_id), 'formType': form_type, 'title': title, 'email': email,
         'submittedAt': submitted_at.isoformat(), 'formId': source_id, 'templateKey': template_key}
        for row_id, form_type, title, email, submitted_at, source_id, template_key in rows.values_list(
            'id', 'form_type', 'layout__title', 'email', 'submitted_at', 'layout__sourceFormId', 'layout__sourceTemplateKey',
        )
    ]
    _add_respondent_names(summaries)
    return summaries


def _respondent_kind(form_type):
    return 'employer' if form_type == EMPLOYER_REVIEW_FORM_TYPE else 'learner'


def _names_by_email(emails_by_kind):
    matches = defaultdict(set)
    names = {}

    def record(kind, email, identifier, name):
        matches[kind, email].add(identifier)
        name = (name or '').strip()
        if name:
            names[kind, identifier] = name

    emails = set().union(*emails_by_kind.values())
    accounts = LoginAccount.objects.filter(is_active=True, subject_type__in=emails_by_kind).annotate(
        matched_email=Lower(Trim('email')),
    ).filter(matched_email__in=emails).order_by('pk')
    for kind, email, identifier, name in accounts.values_list('subject_type', 'matched_email', 'subject_id', 'display_name'):
        if email in emails_by_kind[kind]:
            record(kind, email, identifier, name)

    if learner_emails := emails_by_kind.get('learner'):
        profiles = LearnerProfile.objects.filter(email_normalized__in=learner_emails, enrolment_id__isnull=False)
        for email, identifier, name in profiles.values_list('email_normalized', 'enrolment_id', 'full_name'):
            record('learner', email, identifier, name)
        learners = EnrolmentUser.all_learners.annotate(matched_email=Lower(Trim('email'))).filter(matched_email__in=learner_emails)
        for email, identifier, name in learners.values_list('matched_email', 'id', 'username'):
            record('learner', email, identifier, name)

    if employer_emails := emails_by_kind.get('employer'):
        employers = Employer.objects.annotate(matched_email=Lower(Trim('email'))).filter(matched_email__in=employer_emails)
        for email, identifier, first, surname in employers.values_list('matched_email', 'id', 'first_name', 'surname'):
            record('employer', email, identifier, ' '.join(value for value in (first, surname) if value))

    return {key: names.get((key[0], next(iter(ids)))) for key, ids in matches.items() if len(ids) == 1}


def _add_respondent_names(summaries):
    if not summaries:
        return
    emails_by_kind = defaultdict(set)
    for row in summaries:
        emails_by_kind[_respondent_kind(row['formType'])].add(row['email'].strip().lower())
    try:
        names = _names_by_email(emails_by_kind)
    except DatabaseError:
        logger.warning('Unable to match QR respondent names. The submitted emails remain available.')
        return
    for row in summaries:
        row['respondentName'] = names.get((_respondent_kind(row['formType']), row['email'].strip().lower()))


def _response_summary(response):
    return {'id': str(response.pk), 'formType': response.form_type, 'title': response.layout['title'],
            'email': response.email, 'submittedAt': response.submitted_at.isoformat()}


@never_cache
@require_staff
@require_GET
@_require_qr_storage
def response_detail(request, response_id):
    response = FeedbackQrResponse.objects.filter(pk=response_id).first()
    if response is None:
        return json_error('Feedback response not found.', status=404)
    layout = {key: response.layout[key] for key in ('title', 'description', 'instructions', 'sections')}
    summary = _response_summary(response)
    _add_respondent_names([summary])
    return JsonResponse({'response': {**summary, 'layout': layout, 'answers': response.answers}})
