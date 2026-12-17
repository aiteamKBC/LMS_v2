"""Discover recent source changes without a global Review scan or HTTP worker."""
from collections import Counter

from django.db import DatabaseError, connection, transaction

from coach_api.review_sources import enrolment_for_review_profile
from learner_api.models import EnrolmentUser, LearnerProfile

from .employer_feedback import resolve_pending_delivery
from .models import FeedbackEmployerReviewDelivery
from .review_feedback import sync_review_feedback


def _reconcile_imported_review(source_id, version, source_exists, profile_id):
    with transaction.atomic():
        with connection.cursor() as cursor:
            # Match the existing sandbox consumer's lock without locking the
            # trigger's outbox row while the application reconciles a review.
            cursor.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('feedback-review:' || %s::text, 0))",
                           [source_id])
            if not cursor.fetchone()[0]:
                return 'busy'
            cursor.execute('''SELECT requested_version, processed_version
                  FROM "Feedback".review_feedback_outbox WHERE source_review_id = %s''', [source_id])
            current = cursor.fetchone()
            if current is None or current[0] != version or current[1] >= version:
                return 'changed'
        if source_exists:
            if profile_id is None:
                return 'awaiting_identity'
            profile = LearnerProfile.objects.filter(pk=profile_id).first()
            learner = enrolment_for_review_profile(profile)
            if learner is None:
                return 'awaiting_identity'
            result = sync_review_feedback(learner.pk, source_review_id=source_id, require_aptem_completed=True)
            unresolved = ('unlinked', 'identityConflicts', 'undated', 'future',
                          'employerUnlinked', 'employerIdentityConflicts', 'employerUndated', 'employerFuture')
            if any(result.get(key) for key in unresolved):
                return 'awaiting_eligibility'
        with connection.cursor() as cursor:
            cursor.execute('''UPDATE "Feedback".review_feedback_outbox
                SET processed_version = GREATEST(processed_version, %s), processed_at = clock_timestamp()
                WHERE source_review_id = %s''', [version, source_id])
        return 'processed'


def discover_imported_reviews(*, start, after_id, limit):
    with connection.cursor() as cursor:
        cursor.execute('''SELECT q.source_review_id, q.requested_version, r.id IS NOT NULL, r.learner_id
              FROM "Feedback".review_feedback_outbox q
              LEFT JOIN "Learner".reviews r ON r.id = q.source_review_id
             WHERE q.processed_version < q.requested_version AND q.requested_at >= %s
               AND q.source_review_id > %s
             ORDER BY q.source_review_id LIMIT %s''', [start, after_id, limit])
        rows = cursor.fetchall()
    counts = Counter()
    for source_id, version, source_exists, profile_id in rows:
        try:
            counts[_reconcile_imported_review(source_id, version, source_exists, profile_id)] += 1
        except DatabaseError:
            counts['failed'] += 1
    return (rows[-1][0] if len(rows) == limit else 0), dict(counts)


def discover_linked_employers(*, start, after_id, limit):
    deliveries = list(FeedbackEmployerReviewDelivery.objects.filter(
        pk__gt=after_id, employer_id__isnull=True, completed_at__gte=start, assigned_at__gte=start,
        form__status='published',
    ).order_by('pk')[:limit])
    learner_ids = {int(delivery.learner_id) for delivery in deliveries if delivery.learner_id.isdecimal()}
    learners = EnrolmentUser.all_learners.in_bulk(learner_ids)
    counts = Counter()
    for delivery in deliveries:
        learner = learners.get(int(delivery.learner_id)) if delivery.learner_id.isdecimal() else None
        if learner:
            try:
                resolve_pending_delivery(delivery, learner)
            except DatabaseError:
                counts['failed'] += 1
            else:
                counts['linked' if delivery.employer_id else 'pending'] += 1
    return (deliveries[-1].pk if len(deliveries) == limit else 0), dict(counts)
