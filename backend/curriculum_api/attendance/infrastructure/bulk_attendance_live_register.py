"""Read, and correct, the LMS live-session register for the bulk attendance page.

Reads use Learner.learners.aptem_id for the historical KBC key. Learner
identity never depends on an enrolment row or a name/email match.

A saved correction also uses the existing staff correction ledger, so completion
can distinguish manual attendance from provider evidence after a Teams sync.
"""
import logging
from datetime import datetime, time, timedelta

from django.db import DatabaseError, connections, router, transaction
from django.utils import timezone

from curriculum_api.attendance.infrastructure.profile_identity import aptem_ids_by_profile, profiles_by_aptem_ids
from curriculum_api.attendance.domain.live_history import build_live_records
from ...models import LiveSession, LiveSessionLearnerAttendance, LiveSessionOccurrence, ModuleAuthoringModule
from ...session_results_policy import instant

logger = logging.getLogger(__name__)

LIVE_REGISTER_WARNING = 'The live session register could not be read; showing KBC attendance only.'


def _local_date(value):
    moment = instant(value)
    return timezone.localtime(moment).date() if moment else None


def _lecture_titles(rows, occurrences, local_date):
    """{register row id: curriculum lecture title}, matched the way the learner workspace does."""
    from learner_api.attendance_lectures import _component_for
    from learner_api.dashboard_metrics import as_json

    module_ids = sorted({row['module_catalogue_id'] for row in rows if row.get('module_catalogue_id')})
    if not module_ids:
        return {}
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(
            '''SELECT c.module_catalogue_id, c.type, c.title, c.settings_json
               FROM curriculum.components c
               WHERE c.module_catalogue_id = ANY(%s) AND c.type = 'live_session'
                 AND c.status NOT IN ('inactive','archived')''',
            [module_ids],
        )
        components = [
            {'module_catalogue_id': module_id, 'type': kind, 'title': title,
             'settings': as_json(settings, {}) or {}}
            for module_id, kind, title, settings in cursor.fetchall()
        ]
    by_module = {}
    for component in components:
        by_module.setdefault(component['module_catalogue_id'], []).append(component)
    titles = {}
    for row in rows:
        occurrence = occurrences.get(row['occurrence_id'])
        session_date = local_date(occurrence['scheduled_start']) if occurrence else None
        if session_date is None:
            continue
        component = _component_for({
            'session_id': row['occurrence_id'], 'module_catalogue_id': row['module_catalogue_id'],
            'live_session_id': row['live_session_id'], 'session_date': session_date,
        }, by_module.get(row['module_catalogue_id'], []))
        title = str((component or {}).get('title') or '').strip()
        if title:
            titles[row['id']] = title
    return titles


def _candidate_profile_ids(kbc_ids):
    """Only profiles with one unambiguous learner-owned register key."""
    return {profile.id for profile in profiles_by_aptem_ids(kbc_ids).values()}


def read_live_register_records(kbc_id=None, kbc_ids=None):
    """Live register rows as KBC-shaped records keyed by KBC id.

    ``kbc_ids`` scopes the read to those learners (the register's visible
    page); None reads every learner, as before.
    """
    requested = {str(value) for value in kbc_ids} if kbc_ids is not None else None
    register = LiveSessionLearnerAttendance.objects.all()
    if requested is not None:
        if not requested:
            return {}
        register = register.filter(learner_profile_id__in=_candidate_profile_ids(requested))
    rows = list(register.values(
        'id', 'occurrence_id', 'live_session_id', 'module_catalogue_id',
        'learner_profile_id', 'attendance_status', 'attendance_basis',
    ))
    if not rows:
        return {}
    occurrences = {
        item['id']: item
        for item in LiveSessionOccurrence.objects
        .filter(id__in={row['occurrence_id'] for row in rows})
        .values('id', 'scheduled_start', 'session_number')
    }
    titles = dict(
        LiveSession.objects
        .filter(id__in={row['live_session_id'] for row in rows})
        .values_list('id', 'module_title')
    )
    module_titles = dict(ModuleAuthoringModule.objects.filter(
        module_catalogue_id__in={row['module_catalogue_id'] for row in rows}
    ).values_list('module_catalogue_id', 'title'))
    for row in rows:
        row['module_title'] = module_titles.get(row['module_catalogue_id'])
    kbc_id_by_profile = aptem_ids_by_profile({row['learner_profile_id'] for row in rows})
    if requested is not None:
        # Keep the requested page scope even if a profile changed during the read.
        kbc_id_by_profile = {
            profile_id: value for profile_id, value in kbc_id_by_profile.items() if value in requested
        }

    from ...attendance.application.parallel_attendance_register import saved_parallel_links
    scoped_rows = [row for row in rows if row['learner_profile_id'] in kbc_id_by_profile
                   and (kbc_id is None or kbc_id_by_profile[row['learner_profile_id']] == kbc_id)]
    covered, guests = saved_parallel_links(scoped_rows)

    lecture_titles = {}
    if kbc_id is not None:
        # One learner's details: worth matching each lecture to its curriculum title.
        own = [row for row in rows if kbc_id_by_profile.get(row['learner_profile_id']) == kbc_id]
        try:
            lecture_titles = _lecture_titles(own, occurrences, _local_date)
        except DatabaseError as exc:
            logger.warning('Could not read live lecture titles for bulk attendance: %s', exc)

    records = build_live_records(
        rows, occurrences, titles, kbc_id_by_profile,
        _local_date, timezone.localdate(), kbc_id, lecture_titles,
    )
    by_key = {f"live:{row['id']}": row for row in rows}
    for learner_records in records.values():
        for record in learner_records:
            row = by_key[record['recordKey']]
            key = (row['learner_profile_id'], str(row['occurrence_id']), str(row['module_catalogue_id']))
            record.update(covered.get(key, {}))
            record.update(guests.get(key, {}))
    return records


def read_live_register_or_warning(kbc_id=None, kbc_ids=None):
    try:
        return read_live_register_records(kbc_id, kbc_ids=kbc_ids), None
    except DatabaseError:
        return {}, LIVE_REGISTER_WARNING


def read_live_day_learner_ids(session_date):
    """Read only saved register membership within the business calendar day."""
    zone = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(session_date, time.min), zone)
    end = timezone.make_aware(datetime.combine(session_date + timedelta(days=1), time.min), zone)
    occurrence_ids = LiveSessionOccurrence.objects.filter(
        scheduled_start__gte=start, scheduled_start__lt=end,
    ).values_list('id', flat=True)
    profile_ids = list(LiveSessionLearnerAttendance.objects.filter(
        occurrence_id__in=occurrence_ids,
    ).values_list('learner_profile_id', flat=True).distinct())
    return set(aptem_ids_by_profile(profile_ids).values())


def save_live_attendance(changes, *, actor=''):
    """Apply {register row id: status}; returns the ids that were updated.

    Every id must exist, otherwise nothing is written.
    """
    from coach_api.models import CoachAttendanceSourceAdjustment

    ids = list(changes)
    database = router.db_for_write(LiveSessionLearnerAttendance)
    with transaction.atomic(using=database):
        rows = list(
            LiveSessionLearnerAttendance.objects.select_for_update()
                .filter(id__in=ids).values('id', 'learner_profile_id', 'occurrence_id', 'live_session_id', 'module_catalogue_id')
        )
        missing = sorted(set(ids) - {row['id'] for row in rows})
        if missing:
            raise LookupError(missing)
        now = timezone.now()
        for row_id, status in changes.items():
            LiveSessionLearnerAttendance.objects.filter(id=row_id).update(
                attendance_status=status, attendance_basis='staff', updated_at=now,
            )
        owners = dict(LiveSession.objects.using(database).filter(
            id__in={row['live_session_id'] for row in rows}).values_list('id', 'module_catalogue_id'))
        for row in rows:
            source_id = row['occurrence_id'] if owners.get(row['live_session_id']) == row['module_catalogue_id'] else f"{row['occurrence_id']}:{row['module_catalogue_id']}"
            CoachAttendanceSourceAdjustment.objects.using(database).update_or_create(
                learner_profile_id=row['learner_profile_id'], source='microsoft-teams', source_id=source_id,
                defaults={'status': changes[row['id']], 'is_deleted': False,
                          'owner_email': actor, 'updated_by': actor},
            )
        from ...attendance.application.parallel_attendance_register import reconcile_parallel_attendance
        reconcile_parallel_attendance({row['occurrence_id'] for row in rows}, database=database)
    return sorted(ids)
