"""Idempotent attendance-to-feedback delivery and reconciliation."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone as datetime_timezone
import logging
from secrets import SystemRandom

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from .assignment_notices import activation_time, queue_delivery_recipient
from learner_api.models import EnrolmentUser, LearnerProfile

from .models import FeedbackDelivery, FeedbackDeliveryQuestion, FeedbackDeliveryRecipient, FeedbackForm, FeedbackResponse
from .feedback_delivery_guard import audit, is_creation_guard_rejection, rejected_form_id, tag_transaction


_random = SystemRandom()
logger = logging.getLogger(__name__)
QR_SCHEDULE_SOURCE = 'qr_schedule'


@dataclass(frozen=True)
class LectureOccurrence:
    key: str
    module_catalogue_id: str
    programme_id: str = ''
    programme_name: str = ''
    cohort_id: str = ''
    cohort_name: str = ''
    group_id: str = ''
    group_name: str = ''
    module_name: str = ''
    title: str = ''
    tutor_name: str = ''
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    attendance_source: str = 'attendance'
    attendance_reference: str = ''


@dataclass(frozen=True)
class Attendee:
    learner_id: str
    attendance_reference: str = ''
    learner_name: str = ''
    programme: str = ''


def _required(value, label):
    cleaned = str(value or '').strip()
    if not cleaned:
        raise ValueError(f'{label} is required.')
    return cleaned


def lecture_after_form_creation(form, starts_at):
    """A form cannot be assigned to a lecture that started before it existed."""
    return starts_at is not None and form.created_at is not None and starts_at >= form.created_at


def _form_for_occurrence(occurrence_key, module_id, starts_at):
    """Pin an existing lecture to its original version, otherwise choose one current template."""
    existing = FeedbackDelivery.objects.select_related('form').filter(
        occurrence_key=occurrence_key,
    ).first()
    if existing:
        form = existing.form
    else:
        available = FeedbackForm.objects.filter(
            form_type='post_lecture', status='published', is_current=True,
        )
        form = (
            available.filter(delivery_scope='module', module_catalogue_id=module_id).order_by('-version', '-id').first()
            or available.filter(delivery_scope='all_modules').order_by('-version', '-id').first()
        )
    if form and not lecture_after_form_creation(form, starts_at):
        audit('skipped', occurrence_key=occurrence_key, form=form, starts_at=starts_at,
              reason='before_form_creation' if starts_at is not None else 'missing_lecture_start')
        return None
    return form


def _pin_delivery_questions(delivery, form):
    """Draw each section quota once; null quotas retain every bank question."""
    selected = []
    sections = list(form.sections.prefetch_related('questions').all())
    previous_texts = set()
    if any(section.questions_per_delivery is not None for section in sections):
        previous = FeedbackDelivery.objects.filter(
            module_catalogue_id=delivery.module_catalogue_id,
            form__template_key=form.template_key,
            question_set_pinned=True,
            available_at__lte=delivery.available_at,
        ).exclude(pk=delivery.pk).order_by('-available_at', '-id').first()
        if previous:
            previous_texts = {
                item.question.question_text.strip().casefold()
                for item in previous.selected_questions.select_related('question').all()
            }
    for section in sections:
        questions = list(section.questions.all())
        count = section.questions_per_delivery
        if count is not None:
            if count < 1 or count > len(questions):
                raise ValueError(f'Question bank for "{section.title}" has fewer questions than its delivery count.')
            fresh = [question for question in questions
                     if question.question_text.strip().casefold() not in previous_texts]
            chosen = _random.sample(fresh, min(count, len(fresh)))
            if len(chosen) < count:
                remaining = [question for question in questions if question not in chosen]
                chosen += _random.sample(remaining, count - len(chosen))
            questions = chosen
        selected.extend(sorted(questions, key=lambda question: (question.sort_order, question.id)))
    if not selected:
        raise ValueError('Live Sessions Feedback needs at least one question.')
    FeedbackDeliveryQuestion.objects.bulk_create([
        FeedbackDeliveryQuestion(delivery=delivery, question=question, sort_order=index)
        for index, question in enumerate(selected)
    ])
    delivery.question_set_pinned = True
    delivery.save(update_fields=['question_set_pinned', 'updated_at'])


def ensure_delivery_questions(delivery):
    """Complete an unstarted bank delivery left by a pre-bank worker.

    Lock the occurrence so simultaneous opens cannot draw different sets.
    A response, including an autosaved draft, freezes the historical full
    question set. Legacy forms without section quotas remain unchanged.
    """
    if delivery.question_set_pinned:
        return False
    with transaction.atomic():
        stored = FeedbackDelivery.objects.select_for_update().select_related('form').get(pk=delivery.pk)
        if stored.question_set_pinned:
            delivery.question_set_pinned = True
            return False
        if not stored.form.sections.filter(questions_per_delivery__isnull=False).exists():
            return False
        if FeedbackResponse.objects.filter(delivery_id=stored.id).exists():
            return False
        _pin_delivery_questions(stored, stored.form)
        delivery.question_set_pinned = True
        return True


def sync_post_lecture_feedback(occurrence, attendees, *, attendance_finalized=False, use_learner_profiles=False):
    """Create delivery recipients for published templates matching a lecture.

    ``attendance_finalized`` must be explicit so a partial/importing register
    cannot expose feedback early. Missing learner IDs are reported to the
    caller and never create orphan recipients. A corrected finalized register
    revokes removed recipients but keeps their historical responses intact.
    Only lectures starting at or after the matched form version was created
    qualify; a missing lecture start cannot establish eligibility.
    """
    if not attendance_finalized:
        raise ValueError('Attendance must be finalized before feedback is delivered.')
    occurrence_key = _required(occurrence.key, 'Occurrence key')
    module_id = _required(occurrence.module_catalogue_id, 'Module catalogue ID')
    for moment in (occurrence.starts_at, occurrence.ends_at):
        if moment is not None and timezone.is_naive(moment):
            raise ValueError('Lecture dates must include a timezone.')
    attendees = list(attendees)
    attendee_ids = list(dict.fromkeys(_required(item.learner_id, 'Learner ID') for item in attendees))
    attendees_by_id = {str(item.learner_id).strip(): item for item in attendees}
    if use_learner_profiles:
        # Keep recipient/history keys while reading identity only from learners.
        profiles = list(LearnerProfile.objects.filter(enrolment_id__in=attendee_ids)
                        .select_related('programme_record')
                        .only('id', 'enrolment_id', 'full_name', 'email', 'programme_record__name'))
        counts = Counter(profile.enrolment_id for profile in profiles)
        learners = {str(profile.enrolment_id): profile for profile in profiles
                    if profile.enrolment_id is not None and counts[profile.enrolment_id] == 1}
    else:
        learners = {
            str(item.id): item
            for item in EnrolmentUser.all_learners.filter(id__in=attendee_ids)
        }
    missing = [learner_id for learner_id in attendee_ids if learner_id not in learners]
    form = _form_for_occurrence(occurrence_key, module_id, occurrence.starts_at)
    forms = [form] if form else []
    available_at = occurrence.ends_at or occurrence.starts_at or timezone.now()
    deliveries = []
    recipient_count = 0
    wake_mail = False
    revoked_count = 0
    with transaction.atomic():
        for form in forms:
            tag_transaction(connection)
            audit('write_attempt', occurrence_key=occurrence_key, form=form, starts_at=occurrence.starts_at)
            delivery_defaults = {
                'form': form,
                'attendance_source': _required(occurrence.attendance_source, 'Attendance source'),
                'attendance_reference': str(occurrence.attendance_reference or '').strip(),
                'programme_id': str(occurrence.programme_id or '').strip(),
                'programme_name': str(occurrence.programme_name or '').strip(),
                'cohort_id': str(occurrence.cohort_id or '').strip(),
                'cohort_name': str(occurrence.cohort_name or '').strip(),
                'group_id': str(occurrence.group_id or '').strip(),
                'group_name': str(occurrence.group_name or '').strip(),
                'module_catalogue_id': module_id,
                'module_name': str(occurrence.module_name or '').strip(),
                'session_title': str(occurrence.title or '').strip(),
                'starts_at': occurrence.starts_at,
                'ends_at': occurrence.ends_at,
                'available_at': available_at,
                'status': 'open',
            }
            from .lecture_attribution import ATTENDANCE, attribution_ready, enqueue
            scheduled_name = str(occurrence.tutor_name or '').strip()
            use_evidence = occurrence.attendance_source == ATTENDANCE and attribution_ready()
            existing = FeedbackDelivery.objects.select_for_update().filter(occurrence_key=occurrence_key).first()
            if existing and existing.status == 'cancelled':
                # A later attendance import must not restore withdrawn assignments.
                audit('skipped', occurrence_key=occurrence_key, form=form, starts_at=occurrence.starts_at,
                      delivery_id=existing.pk, reason='lecture_cancelled')
                return {'deliveryIds': [], 'formsMatched': 0, 'recipientsMatched': 0,
                        'recipientsRevoked': 0, 'missingLearnerIds': missing}
            provisional = existing and existing.attendance_source == QR_SCHEDULE_SOURCE
            delivery, created = FeedbackDelivery.objects.update_or_create(
                occurrence_key=occurrence_key,
                defaults=delivery_defaults,
                create_defaults={**delivery_defaults, 'tutor_name': '' if use_evidence else scheduled_name},
            )
            # Reconciliation of an existing final register must never overwrite a
            # verified teacher or a Quality decision, or reopen historical work.
            if use_evidence and (created or provisional):
                if provisional:
                    scheduled_name = existing.tutor_name or scheduled_name
                    delivery.tutor_name = ''
                    delivery.save(update_fields=['tutor_name'])
                enqueue(delivery, scheduled_name)
                wake_mail = True
            if created:
                _pin_delivery_questions(delivery, form)
            else:
                ensure_delivery_questions(delivery)
            deliveries.append(delivery.id)
            dedicated_mail = False
            if use_evidence and activation_time() is not None:
                # Once a rollout owns this lecture, even a temporary pause must
                # not route its recipients through the general assignment worker.
                with connection.cursor() as cursor:
                    cursor.execute('''SELECT 1 FROM "Feedback".lecture_mail_activation
                                      WHERE starts_at <= %s''', [delivery.starts_at])
                    dedicated_mail = cursor.fetchone() is not None
            recipients = FeedbackDeliveryRecipient.objects.filter(delivery=delivery, public_claimed_at__isnull=True)
            if use_evidence and not wake_mail and learners:
                wake_mail = recipients.filter(enrolment_id__in=learners, revoked_at__isnull=False).exists()
            revoked_count += recipients.filter(revoked_at__isnull=True).exclude(
                enrolment_id__in=learners,
            ).update(revoked_at=timezone.now())
            for learner_id, learner in learners.items():
                attendee = attendees_by_id[learner_id]
                recipient, added = FeedbackDeliveryRecipient.objects.update_or_create(
                    delivery=delivery, enrolment_id=learner_id,
                    defaults={
                        'learner_name': attendee.learner_name or (
                            learner.full_name if use_learner_profiles else learner.username
                        ) or learner.email or f'Learner {learner_id}',
                        'programme': attendee.programme or (
                            getattr(learner.programme_record, 'name', '') if use_learner_profiles else learner.programme
                        ) or '',
                        'attendance_reference': str(attendee.attendance_reference or '').strip(),
                        'due_date': form.due_date,
                        'revoked_at': None,
                    },
                )
                if added and delivery.attendance_source != QR_SCHEDULE_SOURCE and not dedicated_mail:
                    queue_delivery_recipient(recipient, delivery, occurrence.ends_at or occurrence.starts_at)
                if use_evidence and added:
                    wake_mail = True
                recipient_count += 1
    if wake_mail:
        from coach_api.graph_wakeup import notify
        notify('mail')
    if forms:
        audit('created' if created else 'reconciled', occurrence_key=occurrence_key, form=form,
              starts_at=occurrence.starts_at, delivery_id=delivery.id)
    return {
        'deliveryIds': deliveries,
        'formsMatched': len(forms),
        'recipientsMatched': recipient_count,
        'recipientsRevoked': revoked_count,
        'missingLearnerIds': missing,
    }


def _aware_utc(value):
    """Curriculum stores Teams instants as naive UTC timestamps."""
    if value is None or timezone.is_aware(value):
        return value
    return timezone.make_aware(value, datetime_timezone.utc)


def reconcile_feedback_after_attendance_commit(occurrence_ids, *, using, use_learner_profiles=False):
    """Refresh only the saved lectures once their attendance transaction commits.

    The existing reconciliation still checks finalization, form creation time
    and learner identity, and retains the pinned form/question set. This hook
    must not wait for unrelated recording/archive work or undo saved attendance
    if feedback fails; the existing session worker remains the retry fallback.
    """
    ids = list(dict.fromkeys(str(value or '').strip() for value in occurrence_ids
                            if str(value or '').strip()))
    if not ids:
        return
    # Bulk Attendance opts in; Teams sync and workers retain their own identity path.
    identity_options = {'use_learner_profiles': True} if use_learner_profiles else {}

    def reconcile():
        try:
            sync_post_lecture_feedback_from_attendance(occurrence_ids=ids, **identity_options)
        except Exception as error:
            # Driver messages may contain names, answers or connection details.
            logger.warning('Live Sessions Feedback pending after attendance commit: %s occurrence(s), %s',
                           len(ids), type(error).__name__)

    transaction.on_commit(reconcile, using=using)


def sync_post_lecture_feedback_from_attendance(*, live_session_ids=None, occurrence_ids=None,
                                             use_learner_profiles=False):
    """Reconcile finalized curriculum attendance into feedback deliveries.

    Only ``present`` rows qualify. An occurrence is final when the same
    conditions used by Curriculum's saved-results UI are true: the meeting has
    an actual end and a non-empty attendance report. Re-running this function
    is safe and also revokes recipients whose finalized status changed.
    """
    live_session_ids = list(dict.fromkeys(str(value).strip() for value in (live_session_ids or []) if str(value).strip()))
    occurrence_ids = list(dict.fromkeys(str(value).strip() for value in (occurrence_ids or []) if str(value).strip()))
    filters = []
    params = []
    if live_session_ids:
        filters.append('o.live_session_id = ANY(%s)')
        params.append(live_session_ids)
    if occurrence_ids:
        filters.append('o.id = ANY(%s)')
        params.append(occurrence_ids)
    scope = ''.join(f' AND {item}' for item in filters)
    if use_learner_profiles:
        identity_cte = '''
            SELECT l.id AS profile_id, l.enrolment_id AS learner_id
              FROM "Learner".learners l
             WHERE l.enrolment_id IS NOT NULL
               AND NOT EXISTS (
                   SELECT 1 FROM "Learner".learners duplicate
                    WHERE duplicate.enrolment_id=l.enrolment_id AND duplicate.id<>l.id
               )'''
        identity_join = 'u.profile_id = a.learner_profile_id'
    else:
        identity_cte = '''
            SELECT lower(btrim("Email")) AS email_key, min(id) AS learner_id
              FROM enrolment."Created_users"
             WHERE coalesce(btrim("Email"), '') <> ''
             GROUP BY lower(btrim("Email"))
            HAVING count(*) = 1'''
        identity_join = 'u.email_key = lower(btrim(a.learner_email))'
    with connection.cursor() as cursor:
        cursor.execute(f'''
            WITH unique_learners AS ({identity_cte})
            SELECT a.occurrence_id,
                   a.module_catalogue_id,
                   coalesce(nullif(m.title, ''), nullif(s.module_title, ''), a.module_catalogue_id) AS module_title,
                   coalesce(nullif(btrim(lecture_tutor.name), ''), '') AS lecture_tutor_name,
                   coalesce(p.programme_id::text, '') AS programme_id,
                   coalesce(nullif(p.name, ''), '') AS programme_name,
                   coalesce(c.cohort_id::text, '') AS cohort_id,
                   coalesce(c.cohort_name, '') AS cohort_name,
                   coalesce(g.group_id::text, '') AS group_id,
                   coalesce(g.group_name, '') AS group_name,
                   o.session_number,
                   o.scheduled_start,
                   coalesce(o.actual_end, o.scheduled_end) AS session_end,
                   o.attendance_report_id,
                   a.id AS attendance_id,
                   a.learner_name,
                   lower(btrim(a.attendance_status)) AS attendance_status,
                   u.learner_id
              FROM curriculum.live_session_learner_attendance a
              JOIN curriculum.live_session_occurrences o ON o.id = a.occurrence_id
              JOIN curriculum.live_sessions s ON s.id = o.live_session_id
         LEFT JOIN curriculum.modules m ON m.module_catalogue_id = a.module_catalogue_id
         LEFT JOIN curriculum.modules lecture_module ON lecture_module.module_catalogue_id = s.module_catalogue_id
         LEFT JOIN curriculum.tutors lecture_tutor ON lecture_tutor.id = lecture_module.tutor_id
         LEFT JOIN curriculum.groups g ON g.group_id = m.group_id
         LEFT JOIN curriculum.cohorts c ON c.cohort_id = g.cohort_id
         LEFT JOIN curriculum.programmes p ON p.programme_id = c.programme_id
         LEFT JOIN unique_learners u ON {identity_join}
             WHERE lower(btrim(o.status)) = 'completed'
               AND o.actual_end IS NOT NULL
               AND coalesce(btrim(o.attendance_report_id), '') <> ''
        ''' + scope + '''
          ORDER BY a.occurrence_id, a.id
        ''', params)
        columns = [item[0] for item in cursor.description]
        rows = [dict(zip(columns, values)) for values in cursor.fetchall()]

    grouped = {}
    unmatched = 0
    for row in rows:
        bucket = grouped.setdefault(row['occurrence_id'], {'row': row, 'attendees': []})
        if row['attendance_status'] != 'present':
            continue
        if row['learner_id'] is None:
            unmatched += 1
            continue
        bucket['attendees'].append(Attendee(
            learner_id=str(row['learner_id']),
            attendance_reference=str(row['attendance_id']),
            learner_name=str(row['learner_name'] or '').strip(),
            programme=str(row['programme_name'] or '').strip(),
        ))

    results = []
    rejected = 0
    identity_options = {'use_learner_profiles': True} if use_learner_profiles else {}
    for occurrence_id, bucket in grouped.items():
        row = bucket['row']
        title = str(row['module_title'] or '').strip()
        if row['session_number']:
            title = f'{title} - Session {row["session_number"]}'
        try:
            result = sync_post_lecture_feedback(
                LectureOccurrence(
                    key=occurrence_id,
                    module_catalogue_id=row['module_catalogue_id'],
                    programme_id=row['programme_id'],
                    programme_name=row['programme_name'],
                    cohort_id=row['cohort_id'],
                    cohort_name=row['cohort_name'],
                    group_id=row['group_id'],
                    group_name=row['group_name'],
                    module_name=row['module_title'],
                    title=title,
                    tutor_name=row.get('lecture_tutor_name') or '',
                    starts_at=_aware_utc(row['scheduled_start']),
                    ends_at=_aware_utc(row['session_end']),
                    attendance_source='curriculum.live_session_learner_attendance',
                    attendance_reference=str(row['attendance_report_id'] or '').strip(),
                ),
                bucket['attendees'],
                attendance_finalized=True,
                **identity_options,
            )
        except IntegrityError as error:
            # sync_post_lecture_feedback's atomic block has already rolled back.
            # Catch only our named check; unrelated integrity failures stay errors.
            if not is_creation_guard_rejection(error):
                raise
            rejected += 1
            audit('database_rejected', occurrence_key=occurrence_id,
                  form_id=rejected_form_id(error), starts_at=_aware_utc(row['scheduled_start']),
                  reason='lecture_creation_guard')
            continue
        results.append(result)

    delivery_ids = [delivery_id for item in results for delivery_id in item['deliveryIds']]
    if live_session_ids or occurrence_ids:
        from .lecture_attribution import evidence_refreshed
        evidence_refreshed(delivery_ids)

    return {
        'rowsScanned': len(rows),
        'occurrencesProcessed': len(results) + rejected,
        'formsMatched': sum(item['formsMatched'] for item in results),
        'recipientsMatched': sum(item['recipientsMatched'] for item in results),
        'recipientsRevoked': sum(item['recipientsRevoked'] for item in results),
        'unmatchedPresentAttendees': unmatched,
        'deliveryIds': delivery_ids,
        'creationGuardRejected': rejected,
    }
