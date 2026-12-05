"""Create missing Quality tickets for completed coaching audits with Red or Amber."""
import json
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connections

from coach_api.quality_review_store import ReviewUnavailable, connect
from coach_api.quality_review_tickets import CONCERN_SQL, process
from learner_api.support_tickets import TicketError


ELIGIBLE = """
    FROM lms_quality.review r
    LEFT JOIN lms_quality.review_ticket t ON t.review_id = r.id
    WHERE r.status = 'completed'
      AND COALESCE(r.payload->>'scope', 'coaching') = 'coaching'
      AND t.review_id IS NULL
      AND """ + CONCERN_SQL


def _verified_quality(connection, options):
    target = connection.execute("SELECT current_setting('neon.project_id', true) AS project, "
                                "current_setting('neon.branch_id', true) AS branch").fetchone()
    if target != {'project': options['expected_quality_project'],
                  'branch': options['expected_quality_branch']}:
        raise CommandError('The configured Quality database is not the selected target.')


def _verified_ticketing(options):
    if 'assistant_conversations' not in connections.databases:
        raise CommandError('The Ticketing database is not configured.')
    with connections['assistant_conversations'].cursor() as cursor:
        cursor.execute("SELECT current_setting('neon.project_id', true), "
                       "current_setting('neon.branch_id', true)")
        target = cursor.fetchone()
    if target != (options['expected_ticketing_project'], options['expected_ticketing_branch']):
        raise CommandError('The configured Ticketing database is not the selected target.')


class Command(BaseCommand):
    help = 'Preview or create missing tickets for completed coaching Quality audits with Red or Amber ratings.'
    requires_system_checks = []

    def add_arguments(self, parser):
        for name in ('quality-project', 'quality-branch', 'ticketing-project', 'ticketing-branch'):
            parser.add_argument(f'--expected-{name}', required=True)
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        try:
            with connect(write=options['apply']) as connection:
                _verified_quality(connection, options)
                _verified_ticketing(options)
                rows = connection.execute('SELECT r.id ' + ELIGIBLE + ' ORDER BY r.id').fetchall()
                if not options['apply']:
                    self.stdout.write(json.dumps({'eligible': len(rows), 'applied': False}))
                    return
                review_ids = [row['id'] for row in rows]
                if review_ids:
                    ticket_ids = [uuid.uuid5(uuid.NAMESPACE_URL, f'lms-quality-review:{review_id}')
                                  for review_id in review_ids]
                    inserted = connection.execute('''INSERT INTO lms_quality.review_ticket (review_id, ticket_id)
                        SELECT r.id, input.ticket_id
                        FROM unnest(%s::uuid[], %s::uuid[]) AS input(review_id, ticket_id)
                        JOIN lms_quality.review r ON r.id = input.review_id
                        WHERE r.status = 'completed'
                          AND COALESCE(r.payload->>'scope', 'coaching') = 'coaching'
                          AND ''' + CONCERN_SQL + '''
                        ON CONFLICT (review_id) DO NOTHING
                        RETURNING review_id''', [review_ids, ticket_ids]).fetchall()
                    created = [row['review_id'] for row in inserted]
                else:
                    created = []
        except ReviewUnavailable as error:
            raise CommandError(str(error)) from None
        result = {'eligible': len(rows), 'queued': len(created), 'synced': 0, 'failed': 0}
        # One job's error never stops the run; queued jobs stay retryable.
        for review_id in created:
            try:
                state = process(review_id)
            except (ReviewUnavailable, DatabaseError, TicketError):
                state = 'failed'
            result['synced' if state == 'synced' else 'failed'] += 1
        self.stdout.write(json.dumps(result, sort_keys=True))
        if result['failed']:
            raise CommandError('Some Quality tickets remain pending. They are already queued, so rerunning this '
                               'backfill will not retry them; run `manage.py process_quality_review_tickets` to retry.')
