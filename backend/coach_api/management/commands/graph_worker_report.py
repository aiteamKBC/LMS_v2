"""Read-only counts. Never include a meeting, job, recipient, payload or secret."""
from collections import Counter
import json
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction


def counters(lines):
    from config.db_activity import SOURCES
    active = {}
    counts = Counter()
    for line in lines:
        try:
            item = json.loads(line)
        except (ValueError, RecursionError):
            counts['invalid_lines'] += 1
            continue
        if not isinstance(item, dict):
            counts['invalid_lines'] += 1
            continue
        event = item.get('event')
        if event == 'db_activity':
            minute, stage = item.get('activity_minute'), item.get('stage')
            if type(minute) is int and minute > 0 and isinstance(stage, str) and stage in SOURCES:
                active.setdefault(minute, set()).add(stage)
            else:
                counts['invalid_lines'] += 1
        elif event == 'graph_call':
            status = str(item.get('graph_status', ''))
            counts['calls'] += 1
            if not re.fullmatch('success|token_error|network_error|http_[1-5][0-9]{2}', status):
                status = 'unknown'
            counts[status] += 1
        elif event == 'graph_notification':
            outcome = item.get('outcome')
            category = {'verified': 'verified', 'duplicate': 'duplicates', 'rejected': 'rejections'}
            counts[category.get(outcome, 'unknown_notifications') if isinstance(outcome, str)
                   else 'unknown_notifications'] += 1
        elif event == 'graph_calendar_comparison':
            rows = item.get('row_count')
            if type(rows) is int and rows > 0:
                counts['unchanged_versions'] += rows
        elif event in ('graph_job_retry', 'graph_job_parked', 'graph_watch_alarm', 'graph_provider_pause'):
            counts[event] += 1
    if active:
        counts['db_minutes_seen'] = len(active)
        for sources in active.values():
            for source in sources:
                counts['db_minutes_' + source] += 1
                if len(sources) == 1:
                    counts['db_solo_minutes_' + source] += 1
        minutes = sorted(active)
        # Round defensively for partial first/last minutes. Never count an
        # unobserved tail or call a gap proof that the compute suspended.
        counts['db_possible_idle_minutes_5m'] = sum(
            max(0, end-start-6) for start, end in zip(minutes, minutes[1:]))
    return dict(counts)


def snapshot():
    if connection.vendor != 'postgresql':
        raise CommandError('Requires the migrated PostgreSQL database.')
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET LOCAL statement_timeout='5s'")
        cursor.execute("""WITH pending AS (
            SELECT 'lecture' AS source,created_at,due_at FROM "Feedback".lecture_events WHERE completed_at IS NULL
            UNION ALL SELECT 'review',created_at,due_at FROM "Coach".review_events WHERE finished_at IS NULL
            UNION ALL SELECT 'calendar',received_at,due_at FROM "Feedback".calendar_hints WHERE due_at IS NOT NULL
            UNION ALL SELECT 'portal',h.received_at,greatest(w.due_at,w.lease_until)
                FROM "Feedback".quality_hints h LEFT JOIN "Feedback".worker_clock w ON w.name='portal'
                WHERE h.completed_at IS NULL)
            SELECT source,count(*),count(*) FILTER (WHERE due_at>now()),
                greatest(0,extract(epoch FROM now()-min(created_at)))::bigint
            FROM pending GROUP BY source""")
        inbox = {source: dict(pending=total, deferred=later, oldest_seconds=age)
                 for source, total, later, age in cursor.fetchall()}
        cursor.execute("""SELECT kind,count(*) FILTER (WHERE expires_at>now()),
            count(*) FILTER (WHERE expires_at BETWEEN now() AND now()+interval '2 hours'),
            count(*) FILTER (WHERE expires_at<=now())
            FROM (SELECT kind,expires_at FROM "Feedback".graph_watches UNION ALL
                  SELECT kind,expires_at FROM "Feedback".lecture_subscriptions) watches GROUP BY kind""")
        watches = {kind: dict(active=active, expiring=soon, expired=expired)
                   for kind, active, soon, expired in cursor.fetchall()}
        cursor.execute("""SELECT kind,count(*),count(*) FILTER (WHERE retry_at>now()),
            count(*) FILTER (WHERE last_status=400), count(*) FILTER (WHERE last_status=403),
            count(*) FILTER (WHERE last_status=404)
            FROM "Feedback".graph_watch_health GROUP BY kind""")
        failures = {kind: dict(unresolved=total, deferred=paused, http_400=bad_request,
                               http_403=forbidden, http_404=missing)
                    for kind, total, paused, bad_request, forbidden, missing in cursor.fetchall()}
        cursor.execute("""SELECT count(*),count(*) FILTER (WHERE due_at<=now()),
            count(*) FILTER (WHERE attempts>0),count(*) FILTER (WHERE lease_until<=now())
            FROM "Feedback".series_refresh""")
        series = dict(zip(('tracked','due','failed','expired_leases'), cursor.fetchone()))
        cursor.execute("""SELECT kind,count(*) FILTER (WHERE next_run_at<=now() AND state<>'running'),
            count(*) FILTER (WHERE state='running' AND lease_until<=now()),
            count(*) FILTER (WHERE state='failed'),count(*) FILTER (WHERE state='idle' AND next_run_at IS NULL),
            count(*) FILTER (WHERE state='failed' AND next_run_at IS NULL),
            count(*) FILTER (WHERE kind='calendar' AND error_code='calendar_incomplete'),
            count(*) FILTER (WHERE state='failed' AND error_code='access_revoked'),
            count(*) FILTER (WHERE state='failed' AND error_code='evidence_meeting_unresolved')
            FROM "Coach".coaching_recording_job GROUP BY kind""")
        jobs = {kind: dict(due=due, expired_leases=expired, failed=failed, retired=retired, parked=parked,
                          partial_calendars=partial, access_revoked=revoked, unresolved_meetings=unresolved)
                for kind, due, expired, failed, retired, parked, partial, revoked, unresolved in cursor.fetchall()}
        # Several review assignments can share one outbound email. Count notices only.
        cursor.execute("""SELECT kind,state,count(*) FROM "Feedback".assignment_notices
            WHERE updated_at>=now()-interval '24 hours' AND (
                (kind='delivery' AND starts_with(reason,'lecture:')) OR
                (kind='review' AND starts_with(reason,'learner_review:')))
            GROUP BY kind,state""")
        notices = {'review': {}, 'lecture': {}}
        for kind, state, total in cursor.fetchall():
            notices['lecture' if kind == 'delivery' else 'review'][state] = total
        cursor.execute("""SELECT name,due_at<=now(),lease_until>now(),lease_until<=now()
            FROM "Feedback".worker_clock WHERE name IN ('quality','closures','integrity','activity','portal')""")
        clocks = {name: dict(due=due, busy=bool(busy), expired_lease=bool(expired))
                  for name, due, busy, expired in cursor.fetchall()}
        cursor.execute("""SELECT count(DISTINCT w.event_hash),
                count(DISTINCT w.event_hash) FILTER (WHERE EXISTS (
                    SELECT FROM "Feedback".graph_watches g WHERE g.kind='calls'
                    AND g.binding=w.binding AND g.expires_at>now()))
            FROM "Feedback".coach_occurrence w WHERE w.ends_at>=now()""")
        ordinary = dict(zip(('indexed_candidates','active_call_watch'), cursor.fetchone()))
        cursor.execute("""SELECT l.events_on,l.graph_on,l.mail_on,r.graph_on,l.next_sweep<now()-interval '15 minutes',
            l.next_renewal<now()-interval '15 minutes',r.next_scan<now()-interval '15 minutes'
            FROM "Feedback".lecture_runtime l CROSS JOIN "Coach".review_automation r WHERE l.singleton AND r.singleton""")
        runtime = dict(zip(('lecture_events','lecture_graph','lecture_mail','coach_graph','sweep_overdue',
                            'lecture_renewal_overdue','coach_scan_overdue'), cursor.fetchone() or ()))
    return dict(runtime=runtime, inbox=inbox, watches=watches, watch_errors=failures, series=series,
                coach_jobs=jobs, feedback_notices_updated_24h=notices, clocks=clocks, coach_occurrences=ordinary)


class Command(BaseCommand):
    help = 'Report worker backlog or compare two local structured log exports without contacting Graph.'

    def add_arguments(self, parser):
        parser.add_argument('--before', help='First matched interval in application JSON Lines format.')
        parser.add_argument('--after', help='Second matched interval in application JSON Lines format.')

    def handle(self, *args, **options):
        before, after = options['before'], options['after']
        if bool(before) != bool(after):
            raise CommandError('Supply both matched log intervals or neither.')
        if before:
            try:
                with open(before, encoding='utf-8-sig') as first, open(after, encoding='utf-8-sig') as second:
                    a, b = counters(first), counters(second)
            except (OSError, UnicodeError) as exc:
                raise CommandError('Cannot read the two JSON Lines exports.') from exc
            result = {'before': a, 'after': b, 'difference': {k: b.get(k, 0)-a.get(k, 0) for k in a.keys() | b.keys()}}
        else:
            result = snapshot()
        self.stdout.write(json.dumps(result, sort_keys=True))
