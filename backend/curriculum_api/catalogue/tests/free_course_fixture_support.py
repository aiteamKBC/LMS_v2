"""Historical pre-cutover fixtures, never application schema preparation."""
from django.db import connection, connections
from psycopg import sql

from curriculum_api import views
from curriculum_api import learning_storage


def prepare_bridge_fixture():
    """Supply the module columns consumed by migration 0080's row triggers.

    These tests intentionally exercise the bridge before independent storage.
    Do not add these historical columns to the current application schema.
    """
    assert connection.vendor == 'postgresql'
    # This fixture adds historical columns which do not belong in the current
    # application database. Only the approved disposable runner may create it.
    assert set(connections) == {'default', 'enrolment', 'audit', 'audit_clone',
                                'kbc_attendance', 'assistant_conversations'}
    for alias in connections:
        cfg = connections[alias].settings_dict
        assert cfg['HOST'] == '127.0.0.1' and cfg['NAME'] == 'phase1f'
    learning_storage.reset()
    assert not learning_storage.enabled(), 'Historical fixture requires pre-cutover storage'
    from curriculum_api.catalogue.infrastructure.free_course_contract import COLUMNS
    with connection.cursor() as cursor:
        for table in ('modules', 'weeks', 'components'):
            for name, kind in COLUMNS[table]:
                cursor.execute(sql.SQL('ALTER TABLE curriculum.{} ADD COLUMN IF NOT EXISTS {} {}').format(
                    sql.Identifier(table), sql.Identifier(name), sql.SQL(kind)))
        cursor.execute("""ALTER TABLE curriculum.modules
            ADD COLUMN IF NOT EXISTS is_for_sale boolean NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS price numeric(10,2),
            ADD COLUMN IF NOT EXISTS currency varchar(3) NOT NULL DEFAULT 'GBP'""")
        # Empty current KSB propagation read dependencies. The fixture has no
        # journal/finalized-month records and does not mock the propagation gate.
        cursor.execute('''CREATE TABLE IF NOT EXISTS "Learner".learner_journal_rows
            (id bigint PRIMARY KEY, progress_id bigint, learner_id bigint,
             month text, activity_id bigint, deleted_at timestamptz)''')
        cursor.execute('''CREATE TABLE IF NOT EXISTS "Learner".ksb_learner_activity_mappings
            (id bigint PRIMARY KEY, learner_id bigint, source_kind text,
             activity_id bigint, source_preference text)''')
    views._TABLE_COLUMNS_CACHE.clear()


def seed_standard():
    """Use a real normalized synthetic standard instead of removed frameworks."""
    from learner_api.models import KsbDefinition, KsbStandardVersion

    KsbStandardVersion.objects.get_or_create(standard_ref='ST9999', standard_version='1.0')
    KsbDefinition.objects.update_or_create(
        standard_ref='ST9999', standard_version='1.0', code='K1',
        defaults={'ksb_type': 'Knowledge', 'description': 'Synthetic data basics'},
    )
    views.invalidate_curriculum_cache()
