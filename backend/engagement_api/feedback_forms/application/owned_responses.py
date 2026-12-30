"""Save an owned response and upload an owned photo answer; shared by the learner, employer and public feedback flows.

Moved from engagement_api/feedback.py unchanged.
"""
import logging
import uuid
from azure.core.exceptions import AzureError, ResourceExistsError
from azure.storage.blob import ContentSettings
from io import BytesIO
from pathlib import PurePath

from django.conf import settings
from django.db import DatabaseError, transaction
from django.http import JsonResponse
from django.utils import timezone
from engagement_api.feedback_forms.domain.structure_rules import _answer_empty, _valid_answer
from engagement_api.feedback_forms.domain.value_parsing import _iso
from engagement_api.feedback_forms.infrastructure.learner_context import (
    _module_recipient_open_for_write,
)
from engagement_api.feedback_forms.infrastructure.response_reads import (
    _selected_delivery_question_ids,
)
from engagement_api.helpers import json_body, json_error
from engagement_api.models import FeedbackAnswer, FeedbackQuestion, FeedbackResponse, FeedbackUpload
from learner_api import evidence_storage
from learner_api.models import EnrolmentUser
from learner_api.profile_photo import normalize_photo

logger = logging.getLogger('engagement_api.feedback')


def save_owned_response(request, *, learner_id, learner_name, form, delivery, recipient,
                        event_recipient_id=None, review_delivery_id=None, employer_review_delivery_id=None):
    """Shared validation/persistence after a role-specific endpoint verifies ownership."""
    payload = json_body(request) or {}
    answers = payload.get('answers')
    submit = bool(payload.get('submit'))
    if not submit and not form.allow_save_continue:
        return json_error('This form does not allow saving before submission.', status=409)
    if not isinstance(answers, dict):
        return json_error('Answers must be an object keyed by question ID.')
    response_filter = {'form': form, 'enrolment_id': learner_id}
    if employer_review_delivery_id is not None:
        response_filter['employer_review_delivery'] = recipient
    elif event_recipient_id is not None:
        response_filter['event_recipient'] = recipient
    elif review_delivery_id is not None:
        response_filter['review_delivery'] = recipient
    else:
        response_filter.update({
            'delivery': delivery, 'event_recipient__isnull': True,
            'rsvp_recipient__isnull': True, 'review_delivery__isnull': True,
        })
    existing_response = FeedbackResponse.objects.filter(**response_filter).prefetch_related('answers').first()
    selected_ids = _selected_delivery_question_ids(delivery, recipient, existing_response)
    questions = {str(q.id): q for q in FeedbackQuestion.objects.filter(section__form=form)
                 if selected_ids is None or q.id in selected_ids}
    if any(str(question_id) not in questions for question_id in answers):
        return json_error('One or more question IDs do not belong to this form.')
    for question_id, value in answers.items():
        if not _valid_answer(questions[str(question_id)], value):
            return json_error(f'Invalid answer for question {question_id}.')
    if existing_response and existing_response.status == 'completed' and not form.allow_edit_after_submission:
        return json_error('This response has already been submitted.', status=409)
    effective_answers = {str(a.question_id): a.answer for a in existing_response.answers.all()} if existing_response else {}
    effective_answers.update(answers)
    for question_id, value in answers.items():
        question = questions[str(question_id)]
        if question.question_type == 'photo_upload' and not FeedbackUpload.objects.filter(
            id=value['uploadId'], response=existing_response, question=question,
        ).exists():
            return json_error(f'Invalid photo upload for question {question_id}.')
    if submit:
        missing = [q.id for q in questions.values() if q.required and _answer_empty(q, effective_answers.get(str(q.id)))]
        if missing:
            return json_error('Complete all required questions before submitting.', fields=missing)
    try:
        learner = EnrolmentUser.all_learners.get(pk=learner_id)
    except EnrolmentUser.DoesNotExist:
        return json_error('Learner account not found.', status=404)
    with transaction.atomic():
        if not _module_recipient_open_for_write(form, recipient):
            return json_error('Feedback form not found.', status=404)
        create_identity = {'form': form, 'enrolment_id': learner_id}
        if employer_review_delivery_id is not None:
            create_identity['employer_review_delivery'] = recipient
        elif event_recipient_id is not None:
            create_identity['event_recipient'] = recipient
        elif review_delivery_id is not None:
            create_identity['review_delivery'] = recipient
        else:
            create_identity['delivery'] = delivery
        response, _ = FeedbackResponse.objects.select_for_update().get_or_create(
            **create_identity,
            defaults={'learner_name': learner_name or learner.username or '', 'programme': learner.programme or ''},
        )
        if response.status == 'completed' and not form.allow_edit_after_submission:
            return json_error('This response has already been submitted.', status=409)
        for question_id, value in answers.items():
            FeedbackAnswer.objects.update_or_create(
                response=response, question_id=int(question_id), defaults={'answer': value},
            )
        if submit:
            response.status = 'completed'
            response.submitted_at = timezone.now()
            response.save(update_fields=['status', 'submitted_at', 'updated_at'])
        else:
            response.save(update_fields=['updated_at'])
    # The completion signal captures a durable job in this transaction and runs
    # it after commit for every submission entry point, including guests/RSVP.
    return JsonResponse({'response': {
        'id': response.id, 'status': response.status,
        'submittedAt': _iso(response.submitted_at), 'updatedAt': _iso(response.updated_at),
    }})


def upload_owned_photo(request, *, learner_id, learner_name, form, delivery, recipient, question_id,
                       review_delivery_id=None, employer_review_delivery_id=None):
    """Store a photo after the learner/employer endpoint checks its assigned owner."""
    try:
        question = FeedbackQuestion.objects.get(pk=question_id, section__form=form, question_type='photo_upload')
    except FeedbackQuestion.DoesNotExist:
        return json_error('Feedback form or photo question not found.', status=404)
    existing_response = (FeedbackResponse.objects.filter(
        form=form, delivery=delivery, enrolment_id=learner_id,
    ).first() if delivery is not None else None)
    selected_ids = _selected_delivery_question_ids(delivery, recipient, existing_response)
    if selected_ids is not None and question.id not in selected_ids:
        return json_error('Feedback form or photo question not found.', status=404)
    if not evidence_storage.azure_configured():
        return json_error('Photo storage is not configured.', status=503)
    upload = request.FILES.get('photo')
    if upload is None:
        return json_error('Choose a photo to upload.')
    try:
        content = normalize_photo(upload)
        learner = EnrolmentUser.all_learners.get(pk=learner_id)
    except ValueError as exc:
        return json_error(str(exc))
    except EnrolmentUser.DoesNotExist:
        return json_error('Learner account not found.', status=404)
    response_identity = {'form': form, 'delivery': delivery, 'enrolment_id': learner_id}
    if review_delivery_id is not None:
        response_identity['review_delivery'] = recipient
    if employer_review_delivery_id is not None:
        response_identity['employer_review_delivery'] = recipient
    with transaction.atomic():
        if not _module_recipient_open_for_write(form, recipient):
            return json_error('Feedback form not found.', status=404)
        response, _ = FeedbackResponse.objects.get_or_create(
            **response_identity,
            defaults={'learner_name': learner_name or learner.username or '', 'programme': learner.programme or ''},
        )
    if response.status == 'completed' and not form.allow_edit_after_submission:
        return json_error('This response has already been submitted.', status=409)
    container = getattr(settings, 'AZURE_FEEDBACK_UPLOADS_CONTAINER', 'feedback-uploads')
    blob_name = f'responses/{response.id}/questions/{question.id}/{uuid.uuid4()}.jpg'
    old_upload = FeedbackUpload.objects.filter(response=response, question=question).first()
    try:
        with evidence_storage._service_client(retry_total=0) as service:
            try:
                service.get_container_client(container).create_container()
            except ResourceExistsError:
                pass
            service.get_blob_client(container=container, blob=blob_name).upload_blob(
                BytesIO(content), overwrite=False, max_concurrency=1,
                content_settings=ContentSettings(content_type='image/jpeg', cache_control='private, no-store'),
                connection_timeout=10, read_timeout=30,
            )
        with transaction.atomic():
            if old_upload:
                old_blob_name = old_upload.blob_name
                old_upload.blob_name = blob_name
                old_upload.original_name = PurePath(upload.name or 'photo').name[:255]
                old_upload.content_type = 'image/jpeg'
                old_upload.size = len(content)
                old_upload.save(update_fields=['blob_name', 'original_name', 'content_type', 'size'])
                saved_upload = old_upload
            else:
                old_blob_name = None
                saved_upload = FeedbackUpload.objects.create(
                    response=response, question=question, blob_name=blob_name,
                    original_name=PurePath(upload.name or 'photo').name[:255],
                    content_type='image/jpeg', size=len(content),
                )
            answer_value = {'uploadId': str(saved_upload.id), 'filename': saved_upload.original_name}
            FeedbackAnswer.objects.update_or_create(
                response=response, question=question, defaults={'answer': answer_value},
            )
        if old_blob_name:
            try:
                evidence_storage.delete_blob(container, old_blob_name)
            except AzureError:
                logger.warning('Could not remove replaced feedback upload %s', old_blob_name)
    except (AzureError, RuntimeError, DatabaseError):
        try:
            evidence_storage.delete_blob(container, blob_name)
        except Exception:  # noqa: BLE001 - cleanup must not hide the safe API response
            pass
        logger.warning('Feedback photo storage unavailable for response %s', response.id)
        return json_error('Your photo could not be saved. Please try again.', status=503)
    return JsonResponse({'answer': answer_value}, status=201)
