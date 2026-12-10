"""Canonical reflection identity for the verified disposable PostgreSQL runner.

The legacy deployment SQL calls the enrolment text key learner_id. The canonical
schema retains that key as legacy_enrolment_id and stores the LearnerProfile FK
in bigint learner_id. This is empty test-table provisioning, never a data repair
or production migration. Other reflection features are outside this fixture.
"""
from pathlib import Path

from django.db import transaction


def provision_canonical_marking(connection, expected_database):
    if (connection.vendor != 'postgresql'
            or not getattr(connection, '_verified_merge_fixture', False)
            or not expected_database.startswith('test_lms_gate_')
            or connection.settings_dict['NAME'] != expected_database):
        raise RuntimeError('Canonical marking requires the verified disposable runner.')
    with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
        cursor.execute('SELECT current_database()')
        if cursor.fetchone()[0] != expected_database:
            raise RuntimeError('Unexpected marking database target.')
        cursor.execute('LOCK TABLE "Learner".learning_reflection_submissions IN ACCESS EXCLUSIVE MODE')
        cursor.execute('SELECT EXISTS (SELECT 1 FROM "Learner".learning_reflection_submissions)')
        if cursor.fetchone()[0]:
            raise RuntimeError('Refusing to rewrite a populated reflection fixture.')
        cursor.execute("""SELECT data_type FROM information_schema.columns
            WHERE table_schema='Learner' AND table_name='learning_reflection_submissions'
              AND column_name='learner_id'""")
        if cursor.fetchone() != ('character varying',):
            raise RuntimeError('Expected the legacy reflection fixture before canonical provisioning.')
        cursor.execute('''ALTER TABLE "Learner".learning_reflection_submissions
            RENAME COLUMN learner_id TO legacy_enrolment_id''')
        cursor.execute('''ALTER TABLE "Learner".learning_reflection_submissions
            ADD COLUMN learner_id bigint NOT NULL
                REFERENCES "Learner".learners(id) ON DELETE RESTRICT''')
        # The old indexes followed the renamed legacy key. Build canonical
        # ownership indexes while keeping all unrelated columns and checks.
        for index in ('idx_learning_reflections_learner', 'idx_learning_reflections_queue',
                      'uq_learning_reflections_topic'):
            cursor.execute(f'DROP INDEX "Learner".{index}')
        cursor.execute('''CREATE INDEX idx_learning_reflections_learner
            ON "Learner".learning_reflection_submissions (learner_kind, learner_id)''')
        cursor.execute('''CREATE INDEX idx_learning_reflections_queue
            ON "Learner".learning_reflection_submissions (learner_id, status, submitted_at, id)''')
        cursor.execute('''CREATE UNIQUE INDEX uq_learning_reflections_topic
            ON "Learner".learning_reflection_submissions
            (learner_kind, learner_id, activity_type, activity_id, assignment_topic_id)''')
        # Directory metrics join this externally provisioned source to the same
        # canonical LearnerProfile owner. It has no Django ORM model to syncdb.
        cursor.execute((Path(__file__).with_name('canonical_reviews.sql')).read_text())
    print('Canonical marking fixture: legacy text identity retained; bigint profile FK enforced.', flush=True)
