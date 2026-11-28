"""Existing KBC/live attendance correction endpoints; read ownership is in attendance."""
import json
import re

import psycopg
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from curriculum_api.attendance.infrastructure.kbc_source import LINKED_TABLE, NEW_DATABASE, new_database_cursor, kbc_dsn
from curriculum_api.attendance.domain.live_history import parse_attendance_changes


def _save_live_attendance(changes, *, actor=''):
    from .bulk_attendance_live_register import save_live_attendance
    return save_live_attendance(changes, actor=actor)


def save_kbc_attendance(dsn, changes):
    """Set "Attendance" (1 present, 0 absent) on the given KBC keys, all or nothing.

    A 'makeup' flag is kept; an 'absent' flag is cleared when marking present,
    since it would otherwise still read as absent. kbc_attendance's own trigger
    records each change in lms_attendance_changes.
    """
    keys = list(changes)
    if dsn == NEW_DATABASE:
        return _save_linked_kbc_attendance(changes)
    with psycopg.connect(dsn, connect_timeout=10) as connection:
        connection.execute("SET LOCAL statement_timeout = '10s'")
        found = {
            row[0] for row in connection.execute(
                'SELECT "key" FROM public.kbc_attendance WHERE "key" = ANY(%s) FOR UPDATE',
                [keys],
            ).fetchall()
        }
        missing = sorted(set(keys) - found)
        if missing:
            raise LookupError(missing)
        with connection.cursor() as cursor:
            cursor.executemany(
                '''UPDATE public.kbc_attendance
                   SET "Attendance" = %s,
                       attendance_status = CASE
                           WHEN %s = 1 AND attendance_status = 'absent' THEN NULL
                           ELSE attendance_status END
                   WHERE "key" = %s''',
                [(1 if status == 'present' else 0, 1 if status == 'present' else 0, key)
                 for key, status in changes.items()],
            )
    return sorted(keys)


KBC_ATTENDANCE_UPDATE = '''UPDATE {table}
   SET "Attendance" = %s,
       attendance_status = CASE
           WHEN %s = 1 AND attendance_status = 'absent' THEN NULL
           ELSE attendance_status END
   WHERE "key" = %s'''


def _save_linked_kbc_attendance(changes):
    """save_kbc_attendance through the new database's link, in one transaction."""
    keys = list(changes)
    with new_database_cursor(read_only=False) as cursor:
        cursor.execute(f'SELECT "key" FROM {LINKED_TABLE} WHERE "key" = ANY(%s) FOR UPDATE', [keys])
        found = {row[0] for row in cursor.fetchall()}
        missing = sorted(set(keys) - found)
        if missing:
            raise LookupError(missing)
        cursor.executemany(
            KBC_ATTENDANCE_UPDATE.format(table=LINKED_TABLE),
            [(1 if status == 'present' else 0, 1 if status == 'present' else 0, key)
             for key, status in changes.items()],
        )
    return sorted(keys)


def _change_keys(live_ids, kbc_keys):
    return [f'live:{row_id}' for row_id in live_ids] + list(kbc_keys)


@require_POST
def bulk_attendance_save_attendance(request):
    """Correct present/absent on KBC history and live-register records."""
    try:
        body = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid request.'}, status=400)
    try:
        live, kbc = parse_attendance_changes(body.get('changes') if isinstance(body, dict) else None)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    from django.db import DatabaseError

    # Two databases cannot share a transaction: each source is all-or-nothing,
    # and a later failure reports exactly what the earlier one already saved.
    saved_kbc = []
    if kbc:
        try:
            dsn = kbc_dsn()
            if not dsn:
                return JsonResponse({'error': 'KBC attendance is not configured. Nothing was saved.'}, status=503)
            saved_kbc = save_kbc_attendance(dsn, kbc)
        except LookupError:
            return JsonResponse({'error': 'One or more KBC records no longer exist. Nothing was saved.'}, status=404)
        except (psycopg.Error, DatabaseError):
            return JsonResponse({'error': 'KBC attendance could not be saved. Nothing was changed; please try again.'}, status=503)

    saved_live = []
    if live:
        try:
            actor = str(getattr(getattr(request, 'login_account', None), 'email', '') or '').strip()
            saved_live = _save_live_attendance(live, actor=actor)
        except (LookupError, DatabaseError) as exc:
            missing = isinstance(exc, LookupError)
            if not saved_kbc:
                message = ('One or more live register records no longer exist. Nothing was saved.' if missing
                           else 'Attendance could not be saved. Nothing was changed; please try again.')
                return JsonResponse({'error': message}, status=404 if missing else 503)
            return JsonResponse({
                'error': (f'{len(saved_kbc)} KBC change(s) were saved, but the live register changes were not. '
                          'Please review and try those again.'),
                'updated': _change_keys([], saved_kbc),
                'partial': True,
            }, status=409 if missing else 503)
    return JsonResponse({'updated': _change_keys(saved_live, saved_kbc)})


@require_POST
def bulk_attendance_delete_attendance(request):
    """Delete one saved attendance record without deleting its session."""
    try:
        body = json.loads(request.body or b'{}')
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid request.'}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({'error': 'Invalid request.'}, status=400)
    source = str(body.get('source') or '').strip().lower()
    record_key = str(body.get('recordKey') or '').strip()
    if source == 'kbc':
        if not record_key or len(record_key) > 500:
            return JsonResponse({'error': 'A KBC record key is invalid.'}, status=400)
        try:
            dsn = kbc_dsn()
            if not dsn:
                return JsonResponse({'error': 'KBC attendance is not configured.'}, status=503)
            if dsn == NEW_DATABASE:
                with new_database_cursor(read_only=False) as cursor:
                    cursor.execute(f'DELETE FROM {LINKED_TABLE} WHERE "key" = %s RETURNING "key"', [record_key])
                    deleted = cursor.fetchone()
            else:
                with psycopg.connect(dsn, connect_timeout=10) as connection:
                    connection.execute("SET LOCAL statement_timeout = '10s'")
                    deleted = connection.execute(
                        'DELETE FROM public.kbc_attendance WHERE "key" = %s RETURNING "key"',
                        [record_key],
                    ).fetchone()
            if not deleted:
                return JsonResponse({'error': 'The attendance record no longer exists.'}, status=404)
        except (psycopg.Error, DatabaseError):
            return JsonResponse({'error': 'Attendance could not be deleted. Please try again.'}, status=503)
    elif source == 'live':
        match = re.fullmatch(r'live:(\d{1,18})', record_key)
        if not match:
            return JsonResponse({'error': 'A live register record key is invalid.'}, status=400)
        from django.db import router, transaction
        from .models import LiveSession, LiveSessionLearnerAttendance
        from coach_api.models import CoachAttendanceSourceAdjustment
        row_id = int(match.group(1))
        database = router.db_for_write(LiveSessionLearnerAttendance)
        with transaction.atomic(using=database):
            row = LiveSessionLearnerAttendance.objects.using(database).filter(id=row_id).values(
                'learner_profile_id', 'occurrence_id', 'live_session_id', 'module_catalogue_id',
            ).first()
            if not row:
                return JsonResponse({'error': 'The attendance record no longer exists.'}, status=404)
            owners = dict(LiveSession.objects.using(database).filter(
                id=row['live_session_id'],
            ).values_list('id', 'module_catalogue_id'))
            source_id = row['occurrence_id']
            if owners.get(row['live_session_id']) != row['module_catalogue_id']:
                source_id = f"{row['occurrence_id']}:{row['module_catalogue_id']}"
            actor = str(getattr(getattr(request, 'login_account', None), 'email', '') or '').strip()
            CoachAttendanceSourceAdjustment.objects.using(database).update_or_create(
                learner_profile_id=row['learner_profile_id'], source='microsoft-teams', source_id=source_id,
                defaults={'is_deleted': True, 'status': '', 'owner_email': actor, 'updated_by': actor},
            )
            LiveSessionLearnerAttendance.objects.using(database).filter(id=row_id).delete()
            from .parallel_attendance_register import reconcile_parallel_attendance
            reconcile_parallel_attendance([row['occurrence_id']], database=database)
    else:
        return JsonResponse({'error': 'The attendance record source is invalid.'}, status=400)
    return JsonResponse({'deleted': record_key})
