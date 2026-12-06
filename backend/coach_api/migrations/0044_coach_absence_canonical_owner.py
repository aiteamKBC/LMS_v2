"""Normalize absence-report ownership without inventing an owner.

The canonical schema stores immutable foreign keys to ``curriculum.coaches``
and ``Learner.learners``.  Older installations stored copied names/emails and
used ``learner_id`` for the enrolment row.  Every conversion below must resolve
exactly once or the migration stops before dropping any copied identity data.
Already-normalized databases are validated and adopted idempotently.
"""
from django.db import migrations, models
import django.db.models.deletion


TABLE = '"Coach".coach_absence_report'


def _columns(cursor):
    cursor.execute(
        """SELECT column_name
             FROM information_schema.columns
            WHERE table_schema = 'Coach'
              AND table_name = 'coach_absence_report'"""
    )
    return {row[0] for row in cursor.fetchall()}


def _foreign_keys(cursor, column):
    cursor.execute(
        """SELECT constraint_name
             FROM information_schema.key_column_usage
            WHERE table_schema = 'Coach'
              AND table_name = 'coach_absence_report'
              AND column_name = %s
              AND constraint_name IN (
                  SELECT constraint_name
                    FROM information_schema.table_constraints
                   WHERE table_schema = 'Coach'
                     AND table_name = 'coach_absence_report'
                     AND constraint_type = 'FOREIGN KEY'
              )""",
        [column],
    )
    return [row[0] for row in cursor.fetchall()]


def _fk_targets(cursor, column):
    cursor.execute(
        """SELECT c.confrelid::regclass::text
             FROM pg_constraint c
             JOIN pg_attribute a
               ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
            WHERE c.conrelid = to_regclass(%s)
              AND c.contype = 'f'
              AND a.attname = %s""",
        [TABLE, column],
    )
    return {row[0] for row in cursor.fetchall()}


def _drop_foreign_keys(cursor, schema_editor, column):
    quote = schema_editor.connection.ops.quote_name
    for name in _foreign_keys(cursor, column):
        cursor.execute(f'ALTER TABLE {TABLE} DROP CONSTRAINT {quote(name)}')


def normalize_absence_ownership(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != 'postgresql':
        raise RuntimeError('Coach absence ownership normalization requires PostgreSQL.')

    quote = connection.ops.quote_name
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute('SELECT to_regclass(%s)', [TABLE])
        if cursor.fetchone()[0] is None:
            raise RuntimeError('Coach.coach_absence_report is missing.')
        for target in ('curriculum.coaches', '"Learner".learners'):
            cursor.execute('SELECT to_regclass(%s)', [target])
            if cursor.fetchone()[0] is None:
                raise RuntimeError(f'Required canonical owner relation {target} is missing.')

        columns = _columns(cursor)
        if 'coach_id' not in columns:
            cursor.execute(f'ALTER TABLE {TABLE} ADD COLUMN coach_id varchar(255)')
            columns.add('coach_id')

        cursor.execute(f'SELECT count(*) FROM {TABLE} WHERE coach_id IS NULL')
        missing_coaches = cursor.fetchone()[0]
        if missing_coaches:
            if 'owner_email' not in columns:
                raise RuntimeError(
                    f'{missing_coaches} absence report(s) have no canonical coach and no legacy owner identity.'
                )
            cursor.execute(
                f"""SELECT count(*)
                      FROM {TABLE} report
                     WHERE report.coach_id IS NULL
                       AND (SELECT count(*)
                              FROM curriculum.coaches coach
                             WHERE lower(btrim(coach.email)) =
                                   lower(btrim(report.owner_email))) <> 1"""
            )
            ambiguous = cursor.fetchone()[0]
            if ambiguous:
                raise RuntimeError(
                    f'{ambiguous} absence report owner(s) do not resolve to exactly one canonical coach.'
                )
            cursor.execute(
                f"""UPDATE {TABLE} report
                       SET coach_id = coach.id
                      FROM curriculum.coaches coach
                     WHERE report.coach_id IS NULL
                       AND lower(btrim(coach.email)) = lower(btrim(report.owner_email))"""
            )

        cursor.execute(
            f"""SELECT count(*)
                  FROM {TABLE} report
                  LEFT JOIN curriculum.coaches coach ON coach.id = report.coach_id
                 WHERE report.coach_id IS NULL OR coach.id IS NULL"""
        )
        invalid_coaches = cursor.fetchone()[0]
        if invalid_coaches:
            raise RuntimeError(f'{invalid_coaches} absence report(s) have an invalid canonical coach.')

        learner_targets = _fk_targets(cursor, 'learner_id')
        canonical_learner_target = '"Learner".learners' in learner_targets
        if not canonical_learner_target:
            cursor.execute(
                f"""SELECT count(*)
                      FROM {TABLE} report
                     WHERE (SELECT count(*)
                              FROM "Learner".learners learner
                             WHERE learner.enrolment_id = report.learner_id) <> 1"""
            )
            ambiguous = cursor.fetchone()[0]
            if ambiguous:
                raise RuntimeError(
                    f'{ambiguous} absence report learner(s) do not resolve to exactly one canonical profile.'
                )
            cursor.execute(
                f"""UPDATE {TABLE} report
                       SET learner_id = learner.id
                      FROM "Learner".learners learner
                     WHERE learner.enrolment_id = report.learner_id"""
            )

        cursor.execute(
            f"""SELECT count(*)
                  FROM {TABLE} report
                  LEFT JOIN "Learner".learners learner ON learner.id = report.learner_id
                 WHERE report.learner_id IS NULL OR learner.id IS NULL"""
        )
        invalid_learners = cursor.fetchone()[0]
        if invalid_learners:
            raise RuntimeError(f'{invalid_learners} absence report(s) have an invalid canonical learner.')

        # The old owner index depends on owner_email and must be rebuilt before
        # copied identity columns can be retired. The learner index remains
        # valid because its physical column name does not change.
        cursor.execute('DROP INDEX IF EXISTS "Coach".coach_abs_owner_status_idx')
        _drop_foreign_keys(cursor, schema_editor, 'coach_id')
        _drop_foreign_keys(cursor, schema_editor, 'learner_id')
        for column in ('owner_email', 'owner_name', 'learner_email', 'learner_name'):
            if column in columns:
                cursor.execute(f'ALTER TABLE {TABLE} DROP COLUMN {quote(column)}')

        cursor.execute(f'ALTER TABLE {TABLE} ALTER COLUMN coach_id SET NOT NULL')
        cursor.execute(f'ALTER TABLE {TABLE} ALTER COLUMN learner_id SET NOT NULL')
        cursor.execute(
            f"""ALTER TABLE {TABLE}
                 ADD CONSTRAINT coach_absence_report_coach_fk
                 FOREIGN KEY (coach_id) REFERENCES curriculum.coaches(id)
                 ON DELETE RESTRICT"""
        )
        cursor.execute(
            f"""ALTER TABLE {TABLE}
                 ADD CONSTRAINT coach_absence_report_learner_fk
                 FOREIGN KEY (learner_id) REFERENCES "Learner".learners(id)
                 ON DELETE RESTRICT"""
        )
        cursor.execute(
            f"""CREATE INDEX IF NOT EXISTS coach_abs_owner_status_idx
                   ON {TABLE} (coach_id, status, session_date DESC)"""
        )
        cursor.execute(
            f"""CREATE INDEX IF NOT EXISTS coach_abs_learner_date_idx
                   ON {TABLE} (learner_id, session_date DESC)"""
        )


class Migration(migrations.Migration):
    atomic = True
    dependencies = [
        ('coach_api', '0043_merge_unmatched_attendance'),
        ('learner_api', '0042_canonical_monthly_actual_invalidation'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(normalize_absence_ownership, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.AlterField(
                    'coachabsencereport',
                    'id',
                    models.BigAutoField(primary_key=True, serialize=False),
                ),
                migrations.RemoveIndex('coachabsencereport', 'coach_abs_owner_status_idx'),
                migrations.RemoveIndex('coachabsencereport', 'coach_abs_learner_date_idx'),
                migrations.RemoveField('coachabsencereport', 'enrolment_id'),
                migrations.RemoveField('coachabsencereport', 'owner_email'),
                migrations.RemoveField('coachabsencereport', 'owner_name'),
                migrations.RemoveField('coachabsencereport', 'learner_email'),
                migrations.RemoveField('coachabsencereport', 'learner_name'),
                migrations.AddField(
                    'coachabsencereport',
                    'coach',
                    models.ForeignKey(
                        to='learner_api.placementcoach',
                        db_column='coach_id',
                        db_index=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name='+',
                    ),
                ),
                migrations.AddField(
                    'coachabsencereport',
                    'learner_profile_id',
                    models.BigIntegerField(db_column='learner_id', db_index=True),
                ),
                migrations.AddIndex(
                    'coachabsencereport',
                    models.Index(
                        fields=['coach', 'status', '-session_date'],
                        name='coach_abs_owner_status_idx',
                    ),
                ),
                migrations.AddIndex(
                    'coachabsencereport',
                    models.Index(
                        fields=['learner_profile_id', '-session_date'],
                        name='coach_abs_learner_date_idx',
                    ),
                ),
            ],
        ),
    ]
