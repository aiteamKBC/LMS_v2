"""Report, and optionally repair, stale ``"Learner".learners.completed_hours``.

The column is a snapshot of the canonical accepted hours that
``monthly_actual_cache.sync_completed_hours`` copies only when something
triggers it, so on the new database most rows were never synchronised.

Read-only unless ``--apply`` is given. Both modes refuse to run unless the
connected Neon branch matches ``--expected-branch-id``. ``--apply`` touches
only the learners the report found out of step, one at a time, through
``sync_completed_hours`` (row lock + compare, nothing else written).
"""
from decimal import Decimal, ROUND_HALF_UP

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connections

from learner_api.canonical_learning import otjh_summary_bulk
from learner_api.monthly_actual_cache import sync_completed_hours

DATABASE = 'enrolment'
CHUNK = 200


def _hours(value):
    if value is None:
        return None
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def official_hours(facts):
    """The figure the snapshot should hold, as sync_completed_hours reads it."""
    if not facts:
        return None
    value = facts.get('completed_actual')
    if value is None:
        value = facts.get('actual')
    return _hours(value)


def classify(stored, official):
    """'unavailable' | 'match' | 'null' | 'differ' for one learner."""
    if official is None:
        return 'unavailable'
    if stored is None:
        return 'null'
    return 'match' if _hours(stored) == official else 'differ'


class Command(BaseCommand):
    help = 'Compare completed_hours with canonical accepted hours; --apply repairs the drifted rows.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--expected-branch-id', required=True)
        parser.add_argument('--programme-id', help='Only learners placed on this programme id.')
        parser.add_argument('--apply', action='store_true',
                            help='Write the official figure to every drifted row. Default: report only.')
        parser.add_argument('--show-ids', action='store_true',
                            help='List the drifted learner profile ids.')

    def handle(self, *args, **options):
        connection = connections[DATABASE]
        if connection.vendor != 'postgresql':
            raise CommandError('This command requires the PostgreSQL application database.')
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('neon.branch_id',true)")
            branch_id = cursor.fetchone()[0]
        if branch_id != options['expected_branch_id']:
            raise CommandError('Database branch does not match --expected-branch-id; nothing read or written.')

        sql = ('SELECT id, enrolment_id, completed_hours FROM "Learner".learners '
               'WHERE enrolment_id IS NOT NULL')
        params = []
        if options.get('programme_id'):
            sql += ' AND programme_id = %s'
            params.append(options['programme_id'])
        with connection.cursor() as cursor:
            cursor.execute(sql + ' ORDER BY id', params)
            rows = cursor.fetchall()

        counts = {'match': 0, 'null': 0, 'differ': 0, 'unavailable': 0}
        drifted = []
        for start in range(0, len(rows), CHUNK):
            chunk = rows[start:start + CHUNK]
            facts = otjh_summary_bulk([int(row[1]) for row in chunk])
            for profile_id, enrolment_id, stored in chunk:
                state = classify(stored, official_hours(facts.get(int(enrolment_id))))
                counts[state] += 1
                if state in ('null', 'differ'):
                    drifted.append(int(profile_id))

        self.stdout.write(
            f"Learners: {len(rows)}; match {counts['match']}; null {counts['null']}; "
            f"differ {counts['differ']}; official hours unavailable {counts['unavailable']} (left alone)."
        )
        if options['show_ids'] and drifted:
            self.stdout.write('Drifted profile ids: ' + ', '.join(str(pid) for pid in drifted))
        if not options['apply']:
            self.stdout.write('Report only; nothing written. Re-run with --apply to repair the drifted rows.')
            return

        result = {'synchronized': 0, 'unchanged': 0, 'busy': 0, 'failed': 0}
        for profile_id in drifted:
            try:
                outcome = sync_completed_hours(profile_id, database=DATABASE)
            except (DatabaseError, LookupError, ValueError) as exc:
                result['failed'] += 1
                self.stderr.write(f'Profile {profile_id}: not repaired ({exc}).')
                continue
            if outcome.get('status') == 'busy':
                result['busy'] += 1
            elif outcome.get('before') == outcome.get('after'):
                result['unchanged'] += 1
            else:
                result['synchronized'] += 1
        self.stdout.write(
            f"Repaired {result['synchronized']}; already right {result['unchanged']}; "
            f"busy {result['busy']} (re-run later); failed {result['failed']}."
        )
