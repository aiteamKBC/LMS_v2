"""Move legacy free courses into Module Builder, retaining source history."""
import json
from contextlib import contextmanager, ExitStack

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connections, transaction

from curriculum_api.catalogue.api.authoring_composition import save_module_authoring_structure
from curriculum_api.catalogue.api.cache_lifecycle import invalidate_curriculum_cache
from curriculum_api.catalogue.application.legacy_free_course_adoption import (
    adoption_snapshot, adopt_course, adopt_learners, save_backup, snapshot_counts,
)


@contextmanager
def read_only_databases():
    with ExitStack() as stack:
        for alias in ('default', 'enrolment'):
            stack.enter_context(transaction.atomic(using=alias))
            with connections[alias].cursor() as cursor:
                cursor.execute('SET TRANSACTION READ ONLY')
        yield


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--apply', action='store_true', help='Write the adoption. Without it nothing is written.')
        mode.add_argument('--dry-run', action='store_true',
                          help='Preview only (the default): read-only counts for the selected courses.')
        parser.add_argument('--include', action='append', default=[], metavar='FREE_COURSE_ID',
                            help='Adopt only these curriculum.free_courses ids (repeatable or comma-separated).')
        parser.add_argument('--exclude', action='append', default=[], metavar='FREE_COURSE_ID',
                            help='Leave these curriculum.free_courses ids untouched (repeatable or comma-separated).')
        parser.add_argument('--expected-database', required=True)
        parser.add_argument('--expected-host', required=True)
        parser.add_argument('--backup', help='New private JSON restore-point path; required with --apply.')

    def handle(self, *args, **options):
        # Schema is already owned by migrations. Neither preview nor adoption
        # may run the development schema bootstrap/backfill helpers.
        settings.CURRICULUM_ALLOW_RUNTIME_SCHEMA_BOOTSTRAP = False
        expected_host = options['expected_host'].replace('-pooler.', '.')
        for alias in ('default', 'enrolment'):
            db = connections[alias]
            if (db.vendor != 'postgresql'
                    or str(db.settings_dict['HOST']).replace('-pooler.', '.') != expected_host
                    or db.settings_dict['NAME'] != options['expected_database']):
                raise CommandError('Both configured aliases must match the explicitly identified database target.')
            with db.cursor() as cursor:
                cursor.execute('SELECT current_database()')
                if cursor.fetchone()[0] != options['expected_database']:
                    raise CommandError('Connected database does not match the intended target.')
        def ids(values):
            return [part.strip() for value in values for part in str(value).split(',') if part.strip()]
        selection = {'include': ids(options['include']), 'exclude': ids(options['exclude'])}
        try:
            with read_only_databases():
                snapshot = adoption_snapshot(**selection)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps({'preview': snapshot_counts(snapshot), 'selection': selection}))
        if not options['apply']:
            return
        if not options['backup']:
            raise CommandError('--backup is required for an application-database write.')
        save_backup(snapshot, options['backup'])
        created = sum(adopt_course(payload, save_module_authoring_structure=save_module_authoring_structure)
                      for payload in snapshot['payloads'])
        result = adopt_learners(snapshot, invalidate_curriculum_cache=invalidate_curriculum_cache)
        self.stdout.write(json.dumps({'coursesCreated': created, **result}))
        # Re-read the normal catalogue and the remaining old assignments.
        with read_only_databases():
            verified = adoption_snapshot(**selection)
        remaining = snapshot_counts(verified)
        if remaining['assignedLearners'] or remaining['assignments']:
            raise CommandError('Legacy assignments remain; rerun after resolving the reported failure.')
        self.stdout.write('Verified: legacy assignments moved; source content and completion history retained.')
