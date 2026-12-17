"""Batch the existing form summary rules without changing their scope."""
from collections import defaultdict

from django.db.models import Count, Exists, OuterRef, Subquery
from django.db.models.functions import Coalesce

from learner_api.models import EnrolmentUser
from .models import (
    EventRsvpRecipient, FeedbackAssignment, FeedbackDelivery, FeedbackDeliveryRecipient,
    FeedbackEmployerReviewDelivery, FeedbackEventRecipient, FeedbackForm,
    FeedbackResponse, FeedbackReviewDelivery,
)


def form_report_counts(forms, *, versioned_types, employer_type):
    if not forms:
        return {}
    identifiers = {form.id for form in forms}
    templates = {form.template_key for form in forms if form.form_type in versioned_types}
    families = defaultdict(set)
    if templates:
        for identifier, template in FeedbackForm.objects.filter(template_key__in=templates).values_list('id', 'template_key'):
            families[template].add(identifier)
    scope = identifiers | {identifier for members in families.values() for identifier in members}
    assignments = defaultdict(list)
    for form_id, kind, target in FeedbackAssignment.objects.filter(form_id__in=scope).values_list('form_id', 'target_type', 'target_id'):
        assignments[form_id].append((kind, target))
    all_learners = (EnrolmentUser.all_learners.count()
                    if any(kind == 'all_learners' for rows in assignments.values() for kind, _ in rows) else 0)

    def count(model, field='form_id', *, distinct=False, **filters):
        rows = (model.objects.filter(**{field: OuterRef('pk')}, **filters).order_by().values(field)
                .annotate(total=Count('id', distinct=distinct)).values('total'))
        return Coalesce(Subquery(rows), 0)

    # Keep independent child counts in correlated subqueries. Joining all the
    # child tables would multiply recipients/responses and inflate the totals.
    # One SELECT also avoids a separate network round trip per counter.
    statistics = {row['id']: row for row in FeedbackForm.objects.filter(id__in=scope).order_by().values('id').annotate(
        recipients=count(FeedbackDeliveryRecipient, 'delivery__form_id', revoked_at__isnull=True),
        reviews=count(FeedbackReviewDelivery),
        employer_reviews=count(FeedbackEmployerReviewDelivery),
        deliveries=Exists(FeedbackDelivery.objects.filter(form_id=OuterRef('pk'))),
        started=count(FeedbackResponse),
        completed=count(FeedbackResponse, status='completed'),
        events=count(FeedbackEventRecipient, 'event__feedback_campaigns__form_id', distinct=True,
                     event__feedback_campaigns__status='open', revoked_at__isnull=True),
        attendees=count(FeedbackEventRecipient, revoked_at__isnull=True),
        rsvp=count(EventRsvpRecipient, 'campaign__form_id', campaign__status='open', revoked_at__isnull=True),
    )}
    result = {}
    for form in forms:
        members = families[form.template_key] if form.form_type in versioned_types else {form.id}
        manual = [item for identifier in members for item in assignments[identifier]]
        manual_count = all_learners if any(kind == 'all_learners' for kind, _ in manual) else len({target for kind, target in manual if kind == 'learner'})
        review_field = 'employer_reviews' if form.form_type == employer_type else 'reviews'
        current = statistics.get(form.id, {})
        event_counter = {'attendee_feedback': 'attendees', 'post_event': 'events', 'event_rsvp': 'rsvp'}.get(form.form_type)
        assigned = (current.get(event_counter, 0) if event_counter else
                    manual_count + sum(statistics.get(identifier, {}).get('recipients', 0)
                                       + statistics.get(identifier, {}).get(review_field, 0)
                                       for identifier in members))
        result[form.id] = {
            'assigned': assigned,
            'started': sum(statistics.get(identifier, {}).get('started', 0) for identifier in members),
            'completed': sum(statistics.get(identifier, {}).get('completed', 0) for identifier in members),
            # History is version-owned even when displayed counts cover a family.
            'history': bool(current.get('started') or current.get('deliveries') or current.get('reviews')
                            or (form.form_type == employer_type and current.get('employer_reviews'))),
        }
    return result
