"""Synthetic fixture setup for the isolated PostgreSQL runner, never deployed DBs."""
from django.conf import settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from learner_api.models import PlacementProgramme, PlacementCohort, PlacementGroup, PlacementCoach, EnrolmentUser, LearnerProfile
from login.models import LoginAccount, LoginSession


def verify_target():
    cfg = settings.DATABASES['default']
    assert cfg['HOST'] == '127.0.0.1' and str(cfg['PORT']) == '55483' and cfg['NAME'] in ('studio_community_test', 'studio_community_schema_test')
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), host(inet_server_addr()), current_setting('listen_addresses')")
        assert cursor.fetchone() == (cfg['NAME'], '127.0.0.1', '127.0.0.1')


def install():
    verify_target()
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')")
        assert cursor.fetchone()[0] == 0, 'Fixture installation requires a fresh empty database.'
        for schema in ('login', 'Learner', 'enrolment', 'curriculum'):
            cursor.execute('CREATE SCHEMA "' + schema + '"')
    MigrationExecutor(connection).migrate([('studio_community', '0001_initial')])
    with connection.schema_editor() as editor:
        for model in (PlacementProgramme, PlacementCohort, PlacementGroup, PlacementCoach, EnrolmentUser, LearnerProfile, LoginAccount, LoginSession):
            editor.create_model(model)


def seed():
    verify_target()
    PlacementProgramme.objects.create(programme_id='programme-one', name='Digital Marketing')
    PlacementProgramme.objects.create(programme_id='programme-two', name='Leadership')
    for suffix in ('one', 'two'):
        PlacementCohort.objects.create(cohort_id=f'cohort-{suffix}', cohort_name='Autumn 2026', programme_id=f'programme-{suffix}')
        PlacementGroup.objects.create(group_id=f'group-{suffix}', group_name='Green Group', programme_id=f'programme-{suffix}', cohort_id=f'cohort-{suffix}')
    names = ['Alex Morgan', 'Sam Taylor', 'Jordan Casey', 'Robin Lane']
    for index, name in enumerate(names, 1):
        suffix = 'two' if index == 3 else 'one'
        kind = 'commercial' if index == 2 else 'apprenticeship'
        EnrolmentUser.all_learners.create(id=index, learner_type=kind, email=f'fixture-{index}@example.test',
            programme_id=f'programme-{suffix}', cohort_id=f'cohort-{suffix}', group_id=f'group-{suffix}')
        LearnerProfile.objects.create(id=100+index, enrolment_id=index, full_name=name, email=f'fixture-{index}@example.test',
            lifecycle_status='active', learner_type=kind, programme_id=f'programme-{suffix}', cohort_id=f'cohort-{suffix}', group_id=f'group-{suffix}')
        LoginAccount.objects.create(id=index, subject_type='learner', subject_id=index, role='learner', is_active=True, display_name=name, email=f'fixture-{index}@example.test')
