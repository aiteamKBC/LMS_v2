"""Classify a response's score and open its quality ticket.

Moved from engagement_api/feedback.py unchanged.
"""
from django.db import connections
from engagement_api.feedback_forms.infrastructure.response_reads import _feedback_response_score
from engagement_api.feedback_scoring import score_classification
from engagement_api.models import FeedbackResponse
from engagement_api.quality_tickets import is_test_form as _quality_is_test_form
from engagement_api.quality_tickets import quality_ticket_id as _quality_ticket_id
from engagement_api.quality_tickets import respondent_is_learner as _quality_respondent_is_learner
from learner_api import support_tickets
from login.identity import account_for_subject


def quality_ticket_classification(response):
    """Score band of a completed response, or None for drafts."""
    if not isinstance(response, FeedbackResponse) or response.status != 'completed':
        return None
    return score_classification(_feedback_response_score(response))


def ensure_quality_ticket_for_response(response, *, actor='Feedback automation'):
    """Open one idempotent Quality Team ticket for submitted Neutral/Negative feedback."""
    if not isinstance(response, FeedbackResponse) or _quality_is_test_form(response.form):
        return None
    classification = quality_ticket_classification(response)
    if classification not in {'negative', 'neutral'}:
        return None
    if 'assistant_conversations' not in connections.databases:
        raise support_tickets.TicketError('The technicalsupport database connection is not configured.', 503)
    anonymous = bool(response.form.anonymous_responses)
    # Employer reviews are linked to the apprentice's learner_id; they must never
    # become a ticket the apprentice owns and can read.
    general = (anonymous or not str(response.enrolment_id or '').isdecimal()
               or not _quality_respondent_is_learner(response))
    learner_account = None if general else account_for_subject('learner', int(str(response.enrolment_id)))
    general = general or learner_account is None
    context = (response.form.title if anonymous else
               getattr(response.delivery, 'session_title', '') or getattr(response.delivery, 'module_name', '') or response.form.title)
    ticket_id = _quality_ticket_id(response.id)
    ticket = {
        'title': f'Quality review: {context}'[:200],
        'description': (
            f'{classification.title()} feedback response #{response.id} requires Quality Team review.\n\n'
            f'Feedback form: {response.form.title}\n'
            f'Respondent: {"Anonymous respondent" if anonymous else response.learner_name or "Respondent"}\n'
            f'Context: {context}\n'
            f'Response submitted: {response.submitted_at.isoformat() if response.submitted_at else "Unknown"}'
        ),
        'category': 'Learning Support',
        'priority': 'high',
    }
    if general:
        from engagement_api.quality_ticket_automation import create_general_ticket
        return create_general_ticket(response, ticket={'id': str(ticket_id), **ticket}, actor=actor)
    return support_tickets.create_staff_ticket(
        learner_account=learner_account,
        ticket={'id': str(ticket_id), **ticket},
        actor_name=actor,
    )
