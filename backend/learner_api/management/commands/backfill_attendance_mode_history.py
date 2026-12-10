"""Install attendance history and verified legacy events in one transaction.

No dates are inferred. The private manifest is the retained evidence record;
only its digest and aggregate counts are printed by this command.
"""
from collections import defaultdict
from datetime import datetime, timezone as utc
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone


TARGET = ('learner_api', '0028_attendance_mode_history')
PREFERENCES = '"Learner".attendance_preferences'
HISTORY = '"Learner".attendance_mode_changes'
MODES = {'live', 'lazy'}


def identity(connection):
    return import_module('learner_api.migrations.0024_activity_timing_drafts')._database_identity(connection)


def target_fingerprint(connection):
    values = list(identity(connection))
    # A Neon endpoint's direct and pooled names address the same database.
    labels = values[2].lower().split('.')
    labels[0] = labels[0].removesuffix('-pooler')
    values[2] = '.'.join(labels)
    return sha256(json.dumps(values).encode()).hexdigest()


def instant(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise CommandError('Every timestamp must be an ISO timestamp with an explicit UTC offset.') from None
    if result.tzinfo is None:
        raise CommandError('Naive timestamps are not accepted; include an explicit UTC offset.')
    return result.astimezone(utc.utc)


def parse_manifest(raw, *, now):
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeError):
        raise CommandError('The manifest must be valid UTF-8 JSON.') from None
    if (not isinstance(payload, dict) or payload.get('version') != 1
            or not isinstance(payload.get('learners'), list)
            or not isinstance(payload.get('target_fingerprint'), str)):
        raise CommandError('Expected a version 1 manifest produced by --template.')
    entries = {}
    for item in payload['learners']:
        if not isinstance(item, dict):
            raise CommandError('Each learner entry must be an object.')
        learner_id = item.get('learner_id')
        if type(learner_id) is not int or learner_id <= 0 or learner_id in entries:
            raise CommandError('Learner IDs must be unique positive integers.')
        mode = item.get('expected_mode')
        if not isinstance(mode, str) or mode not in MODES:
            raise CommandError('Each expected_mode must be live or lazy.')
        updated_at = instant(item.get('expected_updated_at'))
        if not isinstance(item.get('events'), list) or not item['events']:
            raise CommandError('Verified events are required for every manifest learner; no date is inferred.')
        events = []
        for event in item['events']:
            if not isinstance(event, dict):
                raise CommandError('Each event must be an object.')
            previous, changed = event.get('previous_mode'), event.get('mode')
            if not isinstance(previous, str) or not isinstance(changed, str) or previous not in MODES or changed not in MODES:
                raise CommandError('Event modes must be live or lazy.')
            if event.get('inferred') is not False:
                raise CommandError('Only explicitly verified events with inferred=false are accepted.')
            if not isinstance(event.get('evidence'), str) or not event['evidence'].strip():
                raise CommandError('Every event needs a reference to its verified source evidence.')
            at = instant(event.get('effective_at'))
            if at > now:
                raise CommandError('Future events cannot be backfilled.')
            if events and (previous != events[-1][1] or at <= events[-1][2] or previous == changed):
                raise CommandError('Events must be chronological, continuous mode changes with distinct instants.')
            events.append((previous, changed, at, False))
        if events[-1][1] != mode:
            raise CommandError('The final verified event must match expected_mode.')
        entries[learner_id] = (mode, updated_at, events)
    return payload['target_fingerprint'], entries


def snapshot(cursor):
    cursor.execute('SELECT to_regclass(%s), to_regclass(%s)', [PREFERENCES, HISTORY])
    preferences_table, history_table = cursor.fetchone()
    if not preferences_table:
        raise CommandError('Attendance preferences are missing; this is not the legacy database expected by this repair.')
    cursor.execute(f'SELECT learner_id, mode, updated_at FROM {PREFERENCES} ORDER BY learner_id')
    preferences = {key: (mode, at) for key, mode, at in cursor.fetchall()}
    history = defaultdict(list)
    if history_table:
        cursor.execute(f'''SELECT learner_id, previous_mode, mode, effective_at, inferred
            FROM {HISTORY} ORDER BY learner_id, effective_at, id''')
        for key, previous, mode, at, inferred in cursor.fetchall():
            history[key].append((previous, mode, at, inferred))
    return preferences, dict(history), bool(history_table)


def plan_backfill(entries, preferences, history):
    uncovered = {key for key, (mode, _) in preferences.items()
                 if mode == 'lazy' and not history.get(key)} - entries.keys()
    if uncovered:
        raise CommandError(f'{len(uncovered)} Recorded learners still lack verified history; nothing can be applied.')
    inserts = []
    for key, (mode, updated_at, events) in entries.items():
        if preferences.get(key) != (mode, updated_at):
            raise CommandError('A manifest learner is missing or its preference changed; regenerate and review the manifest.')
        saved = history.get(key, [])
        if saved:
            if saved != events:
                raise CommandError('Existing history differs from the manifest; this command never overwrites or appends to it.')
            continue
        inserts.extend((key, *event) for event in events)
    return inserts


def checked_migration_plan(executor, has_history):
    applied = TARGET in executor.loader.applied_migrations
    if applied != has_history:
        raise CommandError('Migration records and attendance history disagree; investigate without faking migrations.')
    if ('learner_api', '0027_free_course_progress_state') not in executor.loader.applied_migrations:
        raise CommandError('Migration 0027 must already be applied; this repair will not run earlier migrations.')
    plan = executor.migration_plan([TARGET])
    if [(migration.app_label, migration.name, backwards) for migration, backwards in plan] != (
            [] if applied else [(TARGET[0], TARGET[1], False)]):
        raise CommandError('The migration plan contains changes other than attendance history 0028.')
    return plan


class Command(BaseCommand):
    help = 'Preview or atomically install 0028 plus verified legacy attendance history. Dry-run by default.'

    def add_arguments(self, parser):
        source = parser.add_mutually_exclusive_group(required=True)
        source.add_argument('--template', help='Write a private JSON template for Recorded learners without history.')
        source.add_argument('--manifest', help='Read the completed private JSON manifest.')
        parser.add_argument('--apply', action='store_true', help='Commit the validated migration and events together.')

    def handle(self, *args, **options):
        if options['apply'] and options['template']:
            raise CommandError('--template is read-only and cannot be used with --apply.')
        connection = connections['default']
        if connection.vendor != 'postgresql' or identity(connection) != identity(connections['enrolment']):
            raise CommandError('Default and enrolment must identify the same PostgreSQL database.')
        if options['apply'] and '-pooler' in connection.settings_dict.get('HOST', ''):
            raise CommandError('Apply requires direct default/enrolment connections, not a Neon pooler.')
        fingerprint = target_fingerprint(connection)
        raw = None
        entries = None
        if options['manifest']:
            try:
                raw = Path(options['manifest']).read_bytes()
            except OSError:
                raise CommandError('The manifest could not be read.') from None
            target, entries = parse_manifest(raw, now=timezone.now())
            if target != fingerprint:
                raise CommandError('The manifest belongs to a different database target.')

        template = None
        inserted = 0
        migration_pending = False
        with transaction.atomic(using='default'):
            with connection.cursor() as cursor:
                if not options['apply']:
                    cursor.execute('SET TRANSACTION READ ONLY, ISOLATION LEVEL REPEATABLE READ')
                cursor.execute("SET LOCAL lock_timeout = '5s'")
                cursor.execute("SET LOCAL statement_timeout = '30s'")
                cursor.execute('SELECT current_database(), pg_is_in_recovery()')
                name, replica = cursor.fetchone()
                if name != connection.settings_dict['NAME'] or (options['apply'] and replica):
                    raise CommandError('The connected database is not the expected writable target.')
                if options['apply']:
                    # Freeze preferences before inspecting history or installing
                    # its trigger. Existing reads can continue during this lock.
                    cursor.execute(f'LOCK TABLE {PREFERENCES} IN SHARE ROW EXCLUSIVE MODE')
                    cursor.execute('SELECT to_regclass(%s)', [HISTORY])
                    if cursor.fetchone()[0]:
                        cursor.execute(f'LOCK TABLE {HISTORY} IN SHARE ROW EXCLUSIVE MODE')
                preferences, history, has_history = snapshot(cursor)
                executor = MigrationExecutor(connection)
                executor.loader.check_consistent_history(connection)
                migration_plan = checked_migration_plan(executor, has_history)
                migration_pending = bool(migration_plan)
                if options['template']:
                    template = {'version': 1, 'target_fingerprint': fingerprint, 'learners': [
                        {'learner_id': key, 'expected_mode': mode,
                         'expected_updated_at': at.isoformat(), 'events': []}
                        for key, (mode, at) in preferences.items() if mode == 'lazy' and not history.get(key)
                    ]}
                else:
                    inserts = plan_backfill(entries, preferences, history)
                    inserted = len(inserts)
                    if options['apply']:
                        if migration_plan:
                            executor.migrate([TARGET], plan=migration_plan)
                        cursor.execute(f'LOCK TABLE {HISTORY} IN SHARE ROW EXCLUSIVE MODE')
                        if inserts:
                            cursor.executemany(f'''INSERT INTO {HISTORY}
                                (learner_id, previous_mode, mode, effective_at, inferred)
                                VALUES (%s, %s, %s, %s, %s)''', inserts)
                        after_preferences, after_history, after_exists = snapshot(cursor)
                        if (not after_exists or after_preferences != preferences
                                or plan_backfill(entries, after_preferences, after_history)):
                            raise CommandError('Post-write verification failed; the entire operation will roll back.')
                        expected = dict(history)
                        expected.update({key: event_list for key, (_, _, event_list) in entries.items()})
                        if after_history != expected:
                            raise CommandError('Unexpected history changes; the entire operation will roll back.')
                        cursor.execute('''SELECT EXISTS (
                            SELECT 1 FROM pg_trigger WHERE tgrelid=to_regclass(%s)
                            AND tgname='attendance_mode_change_history' AND NOT tgisinternal
                            AND tgenabled IN ('O', 'A')
                            AND tgfoid=to_regprocedure(%s))''',
                                       [HISTORY, '"Learner".record_attendance_mode_change()'])
                        if not cursor.fetchone()[0]:
                            raise CommandError('The attendance history trigger is missing or disabled; rolling back.')

        if template is not None:
            try:
                descriptor = os.open(options['template'], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                    json.dump(template, stream, indent=2)
                    stream.write('\n')
            except OSError:
                raise CommandError('Cannot create template; choose a new file in an existing private directory.') from None
            self.stdout.write(f'Template created: {len(template["learners"])} learners need verified events. No database changes.')
        else:
            self.stdout.write(f'Manifest SHA256: {sha256(raw).hexdigest()}')
            self.stdout.write(f'{"APPLIED" if options["apply"] else "DRY RUN"}: '
                              f'{len(entries)} learners; {inserted} new events; '
                              f'0028 {"included" if migration_pending else "already applied"}.')
            if not options['apply']:
                self.stdout.write('No database changes. Validate on an isolated PostgreSQL copy before production use.')
