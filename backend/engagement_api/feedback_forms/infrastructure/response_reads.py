"""Read response reviewers, selected delivery questions and response scores, and shape a response.

Moved from engagement_api/feedback.py unchanged.
"""
from django.db import connection
from django.utils import timezone
from engagement_api.feedback_forms.domain.record_payloads import (
    _question_dict,
    _response_activity,
    _response_assigned_at,
)
from engagement_api.feedback_forms.domain.value_parsing import _iso
from engagement_api.feedback_question_overrides import effective_question_ids
from engagement_api.feedback_scoring import IMPORTANCE_WEIGHTS, analytics_settings, answer_score
from engagement_api.models import (
    FeedbackAnswer,
    FeedbackDeliveryQuestionOverride,
    FeedbackDeliveryRecipient,
)
from engagement_api.review_feedback import ALL_REVIEW_FORM_TYPES, EMPLOYER_REVIEW_FORM_TYPE


def _response_review_coaches(responses):
    """Read source reviewer names once for the list's pinned review deliveries."""
    source_ids = set()
    for response in responses:
        if response.form.form_type not in ALL_REVIEW_FORM_TYPES:
            continue
        field = 'employer_review_delivery' if response.form.form_type == EMPLOYER_REVIEW_FORM_TYPE else 'review_delivery'
        delivery = getattr(response, field, None) if getattr(response, f'{field}_id', None) else None
        if delivery is not None:
            source_ids.add(delivery.source_review_id)
    if not source_ids:
        return {}
    with connection.cursor() as cursor:
        cursor.execute('SELECT id, reviewer_name FROM "Learner".reviews WHERE id = ANY(%s)', [sorted(source_ids)])
        return {source_id: str(name or '').strip() for source_id, name in cursor.fetchall()}


def _response_dict(response, *, include_answers=False, include_activity=False, review_coaches=None):
    anonymous = response.form.anonymous_responses
    anonymous_name = 'Anonymous employer' if response.form.form_type == EMPLOYER_REVIEW_FORM_TYPE else 'Anonymous learner'
    data = {
        'id': response.id, 'formId': response.form_id, 'formTitle': response.form.title,
        'templateKey': str(response.form.template_key),
        'formType': response.form.form_type,
        'learnerId': None if anonymous else response.enrolment_id,
        'learnerName': anonymous_name if anonymous else response.learner_name,
        'programme': '' if anonymous else response.programme,
        'deliveryId': response.delivery_id,
        'sessionTitle': response.delivery.session_title if response.delivery_id else '',
        'sessionStartsAt': _iso(response.delivery.starts_at) if response.delivery_id else None,
        'tutorName': (response.delivery.tutor_name if response.delivery_id and response.form.form_type == 'post_lecture' else ''),
        'status': response.status, 'startedAt': _iso(response.started_at),
        'updatedAt': _iso(response.updated_at), 'submittedAt': _iso(response.submitted_at),
    }
    if include_activity:
        data['activity'] = _response_activity(response, review_coaches)
        data['assignedAt'] = _iso(_response_assigned_at(response))
    if include_answers:
        by_question = {a.question_id: a.answer for a in response.answers.all()}
        recipient = (FeedbackDeliveryRecipient.objects.filter(
            delivery_id=response.delivery_id, enrolment_id=response.enrolment_id,
        ).first() if response.delivery_id else None)
        selected_ids = _selected_delivery_question_ids(response.delivery, recipient, response)
        data['sections'] = [{
            'id': s.id, 'title': s.title,
            'questions': [{**_question_dict(q), 'answer': by_question.get(q.id)} for q in s.questions.all()
                          if selected_ids is None or q.id in selected_ids],
        } for s in response.form.sections.all()]
    return data


def _feedback_response_score(response):
    selected_ids = None
    delivery_id = getattr(response, 'delivery_id', None)
    delivery = getattr(response, 'delivery', None) if delivery_id is not None else None
    if delivery is not None:
        recipient = FeedbackDeliveryRecipient.objects.filter(
            delivery_id=delivery_id, enrolment_id=response.learner_id,
        ).first()
        selected_ids = _selected_delivery_question_ids(delivery, recipient, response)
    weighted = []
    for answer in FeedbackAnswer.objects.filter(response=response).select_related('question'):
        question = answer.question
        if selected_ids is not None and question.id not in selected_ids:
            continue
        settings = analytics_settings(question.question_type, question.config or {})
        if not settings['includeInOverall']:
            continue
        score = answer_score(question.question_type, question.config or {}, answer.answer)
        if score is not None:
            weighted.append((score, IMPORTANCE_WEIGHTS.get(settings['importance'], 2)))
    weight = sum(item[1] for item in weighted)
    return sum(score * importance for score, importance in weighted) / weight if weight else None


def _selected_delivery_question_ids(delivery, recipient=None, response=None):
    if delivery is None or not getattr(delivery, 'question_set_pinned', False):
        return None  # Existing deliveries predate the bank and retain every question.
    selected = set(delivery.selected_questions.values_list('question_id', flat=True))
    if recipient is None:
        return selected
    replacements = FeedbackDeliveryQuestionOverride.objects.filter(
        recipient_id=recipient.id,
    ).values_list('original_question_id', 'replacement_question_id', 'effective_at')
    return effective_question_ids(selected, replacements, response.started_at if response else None,
                                  as_of=timezone.now())
