-- HISTORICAL EXECUTION RECORD: this consolidation completed before the
-- canonical learner_id migration. Do not rerun it against the 3,122-row contract.
-- Final, manually executed consolidation for monthly_log_provisional_rows.
-- Preconditions: both relations contain the approved 3,584-row identical snapshot.
-- This script is intentionally fail-closed and must be run against the confirmed target.

BEGIN;

SET LOCAL lock_timeout = '30s';
SET LOCAL statement_timeout = '10min';

LOCK TABLE
    "Learner".monthly_log_provisional_rows,
    structured_manual_activities.monthly_log_provisional_rows
IN ACCESS EXCLUSIVE MODE;

DO $verify_before$
DECLARE
    learner_count bigint;
    structured_count bigint;
    retained_column_count integer;
BEGIN
    SELECT count(*) INTO learner_count
    FROM "Learner".monthly_log_provisional_rows;

    SELECT count(*) INTO structured_count
    FROM structured_manual_activities.monthly_log_provisional_rows;

    IF learner_count <> 3584 OR structured_count <> 3584 THEN
        RAISE EXCEPTION
            'Expected 3584 rows in each relation; Learner=%, structured=%',
            learner_count, structured_count;
    END IF;

    IF EXISTS (
        (SELECT id, run_id, aptem_id, month, source_ref, payload,
                provisional_fields, formula_rule, status, created_by,
                created_at, updated_at
           FROM "Learner".monthly_log_provisional_rows
         EXCEPT
         SELECT id, run_id, aptem_id, month, source_ref, payload,
                provisional_fields, formula_rule, status, created_by,
                created_at, updated_at
           FROM structured_manual_activities.monthly_log_provisional_rows)
        UNION ALL
        (SELECT id, run_id, aptem_id, month, source_ref, payload,
                provisional_fields, formula_rule, status, created_by,
                created_at, updated_at
           FROM structured_manual_activities.monthly_log_provisional_rows
         EXCEPT
         SELECT id, run_id, aptem_id, month, source_ref, payload,
                provisional_fields, formula_rule, status, created_by,
                created_at, updated_at
           FROM "Learner".monthly_log_provisional_rows)
    ) THEN
        RAISE EXCEPTION 'The two monthly_log_provisional_rows relations are not exactly equal';
    END IF;

    SELECT count(*) INTO retained_column_count
    FROM pg_attribute
    WHERE attrelid = '"Learner".monthly_log_provisional_rows'::regclass
      AND attnum > 0
      AND NOT attisdropped;

    IF retained_column_count <> 12 THEN
        RAISE EXCEPTION 'Expected 12 retained columns, found %', retained_column_count;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_attribute
        WHERE attrelid = '"Learner".monthly_log_provisional_rows'::regclass
          AND attnum > 0
          AND NOT attisdropped
          AND NOT attnotnull
    ) THEN
        RAISE EXCEPTION 'Every retained column must remain NOT NULL';
    END IF;

    IF to_regclass('structured_manual_activities.monthly_log_provisional_rows_id_seq') IS NULL THEN
        RAISE EXCEPTION 'The existing structured sequence is missing';
    END IF;

    IF to_regclass('"Learner".monthly_log_provisional_rows_id_seq') IS NOT NULL THEN
        RAISE EXCEPTION 'A conflicting Learner sequence already exists';
    END IF;

    IF pg_get_serial_sequence('structured_manual_activities.monthly_log_provisional_rows', 'id')
       IS DISTINCT FROM 'structured_manual_activities.monthly_log_provisional_rows_id_seq' THEN
        RAISE EXCEPTION 'The structured id sequence does not have the expected ownership';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_attrdef d
        JOIN pg_attribute a
          ON a.attrelid = d.adrelid AND a.attnum = d.adnum
        WHERE d.adrelid = '"Learner".monthly_log_provisional_rows'::regclass
          AND a.attname = 'id'
          AND pg_get_expr(d.adbin, d.adrelid)
              LIKE '%structured_manual_activities.monthly_log_provisional_rows_id_seq%'
    ) THEN
        RAISE EXCEPTION 'The retained id default does not use the existing structured sequence';
    END IF;
END
$verify_before$;

ALTER SEQUENCE structured_manual_activities.monthly_log_provisional_rows_id_seq
    OWNED BY NONE;

ALTER SEQUENCE structured_manual_activities.monthly_log_provisional_rows_id_seq
    SET SCHEMA "Learner";

ALTER TABLE "Learner".monthly_log_provisional_rows
    ALTER COLUMN id SET DEFAULT
        nextval('"Learner".monthly_log_provisional_rows_id_seq'::regclass);

SELECT setval(
    '"Learner".monthly_log_provisional_rows_id_seq'::regclass,
    GREATEST(
        (SELECT max(id) FROM "Learner".monthly_log_provisional_rows),
        (SELECT last_value FROM "Learner".monthly_log_provisional_rows_id_seq)
    ),
    true
);

ALTER SEQUENCE "Learner".monthly_log_provisional_rows_id_seq
    OWNED BY "Learner".monthly_log_provisional_rows.id;

DROP TABLE structured_manual_activities.monthly_log_provisional_rows RESTRICT;

DO $verify_after$
DECLARE
    retained_count bigint;
    sequence_last_value bigint;
    retained_max_id bigint;
BEGIN
    IF to_regclass('structured_manual_activities.monthly_log_provisional_rows') IS NOT NULL THEN
        RAISE EXCEPTION 'The obsolete structured relation still exists';
    END IF;

    SELECT count(*), max(id)
      INTO retained_count, retained_max_id
      FROM "Learner".monthly_log_provisional_rows;

    IF retained_count <> 3584 THEN
        RAISE EXCEPTION 'Expected 3584 retained rows, found %', retained_count;
    END IF;

    IF (SELECT count(*) FROM "Learner".monthly_log_provisional_rows WHERE status = 'promoted') <> 2941
       OR (SELECT count(*) FROM "Learner".monthly_log_provisional_rows WHERE status = 'provisional') <> 643 THEN
        RAISE EXCEPTION 'The promoted/provisional status totals changed';
    END IF;

    IF to_regclass('"Learner".monthly_log_provisional_rows_id_seq') IS NULL THEN
        RAISE EXCEPTION 'The transferred Learner sequence is missing';
    END IF;

    SELECT last_value INTO sequence_last_value
    FROM "Learner".monthly_log_provisional_rows_id_seq;

    IF sequence_last_value < retained_max_id THEN
        RAISE EXCEPTION 'Sequence value % is below retained maximum id %',
            sequence_last_value, retained_max_id;
    END IF;

    IF pg_get_serial_sequence('"Learner".monthly_log_provisional_rows', 'id')
       IS DISTINCT FROM '"Learner".monthly_log_provisional_rows_id_seq' THEN
        RAISE EXCEPTION 'The transferred sequence is not owned by the retained id column';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_attrdef d
        JOIN pg_attribute a
          ON a.attrelid = d.adrelid AND a.attnum = d.adnum
        WHERE d.adrelid = '"Learner".monthly_log_provisional_rows'::regclass
          AND a.attname = 'id'
          AND pg_get_expr(d.adbin, d.adrelid)
              LIKE '%"Learner".monthly_log_provisional_rows_id_seq%'
    ) THEN
        RAISE EXCEPTION 'The retained id default does not use the transferred Learner sequence';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = '"Learner".monthly_log_provisional_rows'::regclass
          AND contype = 'p'
          AND convalidated
    ) THEN
        RAISE EXCEPTION 'The retained primary key is missing or invalid';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint c
        WHERE c.conrelid = '"Learner".monthly_log_provisional_rows'::regclass
          AND c.contype = 'u'
          AND c.convalidated
          AND (
              SELECT array_agg(a.attname ORDER BY u.ordinality)
              FROM unnest(c.conkey) WITH ORDINALITY AS u(attnum, ordinality)
              JOIN pg_attribute a
                ON a.attrelid = c.conrelid AND a.attnum = u.attnum
          ) = ARRAY['aptem_id', 'month', 'source_ref']::name[]
    ) THEN
        RAISE EXCEPTION 'The retained Aptem/month/source unique constraint is missing or invalid';
    END IF;

    IF EXISTS (
        SELECT required.index_name
        FROM (VALUES
            ('monthly_log_provisional_rows_pkey'),
            ('monthly_log_provisional_rows_aptem_id_month_source_ref_key'),
            ('monthly_log_provisional_rows_aptem_id_month_status_idx')
        ) AS required(index_name)
        LEFT JOIN pg_class i
          ON i.relnamespace = '"Learner"'::regnamespace
         AND i.relname = required.index_name
        LEFT JOIN pg_index x
          ON x.indexrelid = i.oid
        WHERE i.oid IS NULL OR NOT x.indisvalid OR NOT x.indisready
    ) THEN
        RAISE EXCEPTION 'A required retained index is missing or invalid';
    END IF;
END
$verify_after$;

SELECT
    (SELECT count(*) FROM "Learner".monthly_log_provisional_rows) AS retained_rows,
    (SELECT count(*) FROM "Learner".monthly_log_provisional_rows WHERE status = 'promoted') AS promoted_rows,
    (SELECT count(*) FROM "Learner".monthly_log_provisional_rows WHERE status = 'provisional') AS provisional_rows,
    pg_get_serial_sequence('"Learner".monthly_log_provisional_rows', 'id') AS owned_sequence,
    pg_get_expr(d.adbin, d.adrelid) AS id_default
FROM pg_attrdef d
JOIN pg_attribute a
  ON a.attrelid = d.adrelid AND a.attnum = d.adnum
WHERE d.adrelid = '"Learner".monthly_log_provisional_rows'::regclass
  AND a.attname = 'id';

COMMIT;
