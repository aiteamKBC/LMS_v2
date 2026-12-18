"""Small, read-only teaching-date facts for the Module Builder catalogue.

No structure loads, schema repair, Graph calls, or per-module queries. Dates
are evidence of teaching, independent of publication and learner completion.
"""
from datetime import date, datetime, timedelta, timezone as utc_timezone

from django.db import DatabaseError
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_GET

from login.permissions import require_access
from curriculum_api.catalogue.infrastructure.database_reads import AUTHORING_MODULES_TABLE, authoring_table_name, fetch_all
from curriculum_api.meetings.domain.read_contracts import LIVE_SESSIONS_TABLE, LIVE_SESSION_OCCURRENCES_TABLE
from curriculum_api.meetings.domain.read_contracts import TEAMS_OFF_CALENDAR_OCCURRENCE_STATUSES
from curriculum_api.catalogue.infrastructure.authoring_runtime import authoring_fetch_all
from curriculum_api.catalogue.infrastructure.authoring_sql import live_authoring_rows_sql
from curriculum_api.catalogue.domain.archive_policy import programme_deleted_row


def teaching_day(value):
    if isinstance(value, datetime):
        instant = value
    elif isinstance(value, date):
        return value.isoformat()
    else:
        text = str(value or '').strip()
        if not text:
            return ''
        try:
            if len(text) == 10:
                day = parse_date(text)
                return day.isoformat() if day else ''
            instant = parse_datetime(text)
        except (ValueError, TypeError):
            return ''
    if not instant:
        return ''
    if timezone.is_naive(instant):
        instant = timezone.make_aware(instant, utc_timezone.utc)
    return timezone.localtime(instant, timezone.get_default_timezone()).date().isoformat()


def source_label(value):
    source = str(value or '').strip().lower()
    if source == 'mba-legacy':
        return 'old_lms'
    if source in {'module_authoring', 'authoring', 'training_plan', 'free_course'}:
        return 'new_lms'
    return 'unknown'


def catalogue_facts(modules, series):
    last_dates = {}

    def keep(module_id, value):
        day = teaching_day(value)
        if day:
            last_dates[module_id] = max(last_dates.get(module_id, ''), day)

    for row in series:
        if str(row.get('status') or '').strip().lower() in TEAMS_OFF_CALENDAR_OCCURRENCE_STATUSES:
            continue
        # A series with withdrawn occurrences must not fall back to its old
        # start date and manufacture another teaching session.
        last = row.get('last_live_end') or row.get('last_live_start')
        if not row.get('occurrence_count'):
            last = row.get('start_datetime')
            if last:
                try:
                    instant = last if isinstance(last, datetime) else parse_datetime(str(last))
                    if instant:
                        last = instant + timedelta(minutes=max(0, int(row.get('duration_minutes') or 0)))
                except (ValueError, TypeError, OverflowError):
                    last = None
        keep(str(row['module_catalogue_id']), last)

    # A shared calendar has one owner, but every explicitly linked copy uses
    # its dates. Keep each copy's own start and provenance.
    modules_by_id = {str(row['module_catalogue_id']): row for row in modules}
    def last_date(module_id, seen):
        if module_id in seen:
            return last_dates.get(module_id, '')
        linked = str(modules_by_id.get(module_id, {}).get('teams_shared_source_module_id') or '')
        return max(last_dates.get(module_id, ''), last_date(linked, seen | {module_id}) if linked else '')

    return {str(row['module_catalogue_id']): {
        'source': source_label(row.get('source_type')),
        'startDate': teaching_day(row.get('start_date')),
        'lastLiveDate': last_date(str(row['module_catalogue_id']), set()),
    } for row in modules}


def read_catalogue_facts():
    where, params = live_authoring_rows_sql(AUTHORING_MODULES_TABLE)
    modules = authoring_fetch_all(AUTHORING_MODULES_TABLE, where, params,
        ensure_tables=False, columns=['module_catalogue_id', 'start_date', 'source_type', 'status', 'teams_shared_source_module_id'])
    # live_authoring_rows_sql already keeps only active rows (status); the
    # Python check is the same rule for a store without the status column.
    modules = [row for row in modules if not programme_deleted_row(row)]
    series = []
    # Bound SQL parameters even for a large catalogue; never a read per card.
    ids = [str(row['module_catalogue_id']) for row in modules]
    excluded = sorted(TEAMS_OFF_CALENDAR_OCCURRENCE_STATUSES)
    status_slots = ','.join(['%s'] * len(excluded))
    batch_size = 400 - len(excluded)
    for offset in range(0, len(ids), batch_size):
        batch = ids[offset:offset + batch_size]
        slots = ','.join(['%s'] * len(batch))
        live_table = authoring_table_name(LIVE_SESSIONS_TABLE)
        occurrences = authoring_table_name(LIVE_SESSION_OCCURRENCES_TABLE)
        series.extend(fetch_all(f'''
            SELECT s.id, s.module_catalogue_id, s.status, s.start_datetime, s.duration_minutes,
                COUNT(o.id) AS occurrence_count,
                MAX(CASE WHEN lower(trim(coalesce(o.status, ''))) NOT IN ({status_slots})
                    THEN coalesce(o.scheduled_end, o.scheduled_start) END) AS last_live_end
            FROM {live_table} s LEFT JOIN {occurrences} o ON o.live_session_id = s.id
            WHERE s.module_catalogue_id IN ({slots})
              AND lower(trim(coalesce(s.provider, ''))) = 'microsoft teams'
              AND (trim(coalesce(s.graph_event_id, '')) <> ''
                   OR trim(coalesce(s.online_meeting_id, '')) <> ''
                   OR trim(coalesce(s.join_url, '')) <> '')
            GROUP BY s.id, s.module_catalogue_id, s.status, s.start_datetime, s.duration_minutes
        ''', [*excluded, *batch]))
    # The tracked Teams calendar is authoritative. Draft component dates can
    # lag a reschedule, or exist without any meeting, so never read them here.
    return catalogue_facts(modules, series)


@require_GET
@require_access('curriculum')
def catalogue_activity(request):
    try:
        payload = {'modules': read_catalogue_facts()}
    except DatabaseError:
        return JsonResponse({'error': 'Module activity could not be verified. Try again or view all modules.'}, status=503)
    response = JsonResponse(payload)
    response['Cache-Control'] = 'no-store'
    return response
