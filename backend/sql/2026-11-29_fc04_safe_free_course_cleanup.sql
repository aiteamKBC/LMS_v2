-- FC-04: proven-safe partial Free Course database cleanup.
--
-- Prepared for Development branch br-raspy-sky-abvs8lq9. Do not execute until
-- the FC-03 backend is deployed. This transaction deliberately leaves the 174
-- learner_progress_entries that own 754 KSB mappings; their eligibility policy
-- requires separate approval. It removes the other 616 historical rows and the
-- obsolete learner_free_course_activity_entries table.
--
-- Re-running this script after a successful commit is a verified no-op. Backup
-- tables exclude defaults and identity definitions so their rows can be copied
-- without GENERATED ALWAYS identity failures.

BEGIN ISOLATION LEVEL SERIALIZABLE;

SET LOCAL lock_timeout = '120s';
SET LOCAL statement_timeout = '15min';

DO $environment_guard$
BEGIN
    IF current_database() <> 'neondb'
       OR current_setting('neon.branch_id', true)
            IS DISTINCT FROM 'br-raspy-sky-abvs8lq9' THEN
        RAISE EXCEPTION
            'FC-04 stopped: expected neondb / br-raspy-sky-abvs8lq9';
    END IF;
END
$environment_guard$;

LOCK TABLE
    "Learner".learner_progress_entries,
    "Learner".learner_free_course_progress,
    "Learner".subject_activity_attempts,
    "Learner".learner_free_courses,
    "Learner".ksb_learner_progress,
    "Learner".learner_activity_reporting_segments,
    "Learner".learner_activity_revisions,
    "Learner".learner_activity_sources,
    "Learner".learner_journal_rows,
    "Learner".learner_progress_historical_components,
    "Learner".learner_activity_documents,
    "Learner".evidence_files,
    "Learner".extra_activities,
    "Learner".learner_quiz_answers,
    "Learner".learning_reflection_submissions,
    "Learner".learner_quiz_grade_corrections,
    curriculum.source_planned_hours_bulk_items,
    "Engagement".shared_reward_acceptances,
    "Engagement".shared_reward_outbox,
    "Engagement".shared_reward_saved_progress
IN SHARE ROW EXCLUSIVE MODE;

LOCK TABLE
    "Learner".learner_monthly_targets,
    "Learner".learner_monthly_signatures,
    "Learner".manual_month_finalization_events,
    "Learner".learner_certificates,
    curriculum.free_courses,
    curriculum.free_course_weeks,
    curriculum.free_programme_components
IN SHARE MODE;

DO $optional_activity_lock$
BEGIN
    IF to_regclass(
        '"Learner".learner_free_course_activity_entries'
    ) IS NOT NULL THEN
        EXECUTE
            'LOCK TABLE '
            '"Learner".learner_free_course_activity_entries '
            'IN SHARE ROW EXCLUSIVE MODE';
    END IF;
END
$optional_activity_lock$;

CREATE SCHEMA IF NOT EXISTS refactor_backup;

CREATE TABLE IF NOT EXISTS refactor_backup.fc04_ksb_before
    (LIKE "Learner".ksb_learner_progress
     INCLUDING ALL EXCLUDING DEFAULTS EXCLUDING IDENTITY);
CREATE TABLE IF NOT EXISTS refactor_backup.fc04_segments_before
    (LIKE "Learner".learner_activity_reporting_segments
     INCLUDING ALL EXCLUDING DEFAULTS EXCLUDING IDENTITY);
CREATE TABLE IF NOT EXISTS refactor_backup.fc04_revisions_before
    (LIKE "Learner".learner_activity_revisions
     INCLUDING ALL EXCLUDING DEFAULTS EXCLUDING IDENTITY);
CREATE TABLE IF NOT EXISTS refactor_backup.fc04_sources_before
    (LIKE "Learner".learner_activity_sources
     INCLUDING ALL EXCLUDING DEFAULTS EXCLUDING IDENTITY);
CREATE TABLE IF NOT EXISTS refactor_backup.fc04_journal_before
    (LIKE "Learner".learner_journal_rows
     INCLUDING ALL EXCLUDING DEFAULTS EXCLUDING IDENTITY);
CREATE TABLE IF NOT EXISTS refactor_backup.fc04_historical_components_before
    (LIKE "Learner".learner_progress_historical_components
     INCLUDING ALL EXCLUDING DEFAULTS EXCLUDING IDENTITY);
CREATE TABLE IF NOT EXISTS refactor_backup.fc04_targets_before
    (LIKE "Learner".learner_monthly_targets
     INCLUDING ALL EXCLUDING DEFAULTS EXCLUDING IDENTITY);

CREATE TABLE IF NOT EXISTS refactor_backup.fc04_safe_lpe_ids (
    progress_id bigint PRIMARY KEY,
    learner_id bigint NOT NULL,
    report_month text
);

CREATE TABLE IF NOT EXISTS refactor_backup.fc04_safe_scopes (
    learner_id bigint NOT NULL,
    report_month text NOT NULL,
    PRIMARY KEY (learner_id, report_month)
);

CREATE TABLE IF NOT EXISTS refactor_backup.fc04_pass_only_before (
    progress_id bigint PRIMARY KEY,
    learner_id bigint NOT NULL,
    free_course_ref text NOT NULL,
    free_component_ref text NOT NULL,
    dedicated_progress_id bigint NOT NULL,
    progress_status text NOT NULL,
    progress_deleted boolean NOT NULL,
    is_completed boolean NOT NULL,
    activity_state text NOT NULL,
    assigned boolean NOT NULL
);

CREATE TABLE IF NOT EXISTS refactor_backup.fc04_manifest (
    migration_key text PRIMARY KEY,
    created_at timestamptz NOT NULL,
    completed_at timestamptz,
    source_lpe_count bigint NOT NULL,
    source_lpe_digest text NOT NULL,
    safe_lpe_count bigint NOT NULL,
    blocked_lpe_count bigint NOT NULL,
    activity_count bigint NOT NULL,
    activity_digest text NOT NULL,
    progress_count bigint NOT NULL,
    progress_digest text NOT NULL,
    attempts_count bigint NOT NULL,
    attempts_digest text NOT NULL,
    certificate_count bigint NOT NULL,
    certificate_digest text NOT NULL,
    signature_count bigint NOT NULL,
    signature_digest text NOT NULL,
    finalization_count bigint NOT NULL,
    finalization_digest text NOT NULL,
    dependency_counts jsonb NOT NULL,
    dependency_digests jsonb NOT NULL,
    safe_deleted_count bigint NOT NULL DEFAULT 0,
    activity_table_dropped boolean NOT NULL DEFAULT false
);

DO $source_contract$
DECLARE
    current_lpe_count bigint;
    already_completed boolean;
BEGIN
    SELECT count(*)
    INTO current_lpe_count
    FROM "Learner".learner_progress_entries
    WHERE free_course_ref IS NOT NULL
      AND free_component_ref IS NOT NULL;

    SELECT EXISTS (
        SELECT 1
        FROM refactor_backup.fc04_manifest
        WHERE migration_key = 'FC-04'
          AND completed_at IS NOT NULL
          AND safe_deleted_count = 616
          AND activity_table_dropped IS TRUE
    )
    INTO already_completed;

    IF (SELECT count(*)
        FROM "Learner".learner_free_course_progress) <> 9188 THEN
        RAISE EXCEPTION 'FC-04 stopped: dedicated progress count changed';
    END IF;

    IF already_completed THEN
        IF current_lpe_count <> 174
           OR to_regclass(
               '"Learner".learner_free_course_activity_entries'
           ) IS NOT NULL THEN
            RAISE EXCEPTION 'FC-04 completed-state contract changed';
        END IF;
        RETURN;
    END IF;

    IF (SELECT count(*)
        FROM "Learner".learner_progress_entries
        WHERE free_course_ref IS NOT NULL
           OR free_component_ref IS NOT NULL) <> current_lpe_count THEN
        RAISE EXCEPTION 'FC-04 found a one-sided Free Course identity';
    END IF;

    IF current_lpe_count <> 790
       OR to_regclass(
           '"Learner".learner_free_course_activity_entries'
       ) IS NULL THEN
        RAISE EXCEPTION 'FC-04 expected the untouched 790-row source state';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM refactor_backup.fc02_manifest
        WHERE migration_key = 'FC-02'
          AND activity_count = 790
          AND lpe_count = 790
          AND progress_count = 8944
    ) THEN
        RAISE EXCEPTION 'FC-04 requires the verified FC-02 manifest';
    END IF;

    IF EXISTS (
        (SELECT *
         FROM "Learner".learner_progress_entries
         WHERE free_course_ref IS NOT NULL
           AND free_component_ref IS NOT NULL
         EXCEPT
         SELECT * FROM refactor_backup.fc02_lpe_before)
        UNION ALL
        (SELECT * FROM refactor_backup.fc02_lpe_before
         EXCEPT
         SELECT *
         FROM "Learner".learner_progress_entries
         WHERE free_course_ref IS NOT NULL
           AND free_component_ref IS NOT NULL)
    ) THEN
        RAISE EXCEPTION 'FC-04 live LPE rows differ from FC-02 backup';
    END IF;

    IF EXISTS (
        (SELECT *
         FROM "Learner".learner_free_course_activity_entries
         EXCEPT
         SELECT * FROM refactor_backup.fc02_activity_entries_before)
        UNION ALL
        (SELECT * FROM refactor_backup.fc02_activity_entries_before
         EXCEPT
         SELECT *
         FROM "Learner".learner_free_course_activity_entries)
    ) THEN
        RAISE EXCEPTION
            'FC-04 activity rows differ from FC-02 backup';
    END IF;
END
$source_contract$;

DO $backup$
DECLARE
    fc02_lpe_digest text;
    fc02_activity_digest text;
BEGIN
    IF EXISTS (
        SELECT 1 FROM refactor_backup.fc04_manifest
        WHERE migration_key = 'FC-04'
    ) THEN
        RETURN;
    END IF;

    INSERT INTO refactor_backup.fc04_safe_lpe_ids
        (progress_id, learner_id, report_month)
    SELECT p.id, p.learner_id, p.reporting_month
    FROM "Learner".learner_progress_entries p
    WHERE p.free_course_ref IS NOT NULL
      AND p.free_component_ref IS NOT NULL
      AND NOT EXISTS (
          SELECT 1
          FROM "Learner".ksb_learner_progress k
          WHERE k.progress_id = p.id
      )
    ORDER BY p.id;

    INSERT INTO refactor_backup.fc04_safe_scopes
        (learner_id, report_month)
    SELECT DISTINCT learner_id, report_month
    FROM refactor_backup.fc04_safe_lpe_ids
    WHERE report_month IS NOT NULL
    ORDER BY learner_id, report_month;

    INSERT INTO refactor_backup.fc04_ksb_before
    SELECT k.*
    FROM "Learner".ksb_learner_progress k
    JOIN refactor_backup.fc02_lpe_before p
      ON p.id = k.progress_id
    ORDER BY k.progress_id, k.position;

    INSERT INTO refactor_backup.fc04_segments_before
    SELECT s.*
    FROM "Learner".learner_activity_reporting_segments s
    JOIN refactor_backup.fc02_lpe_before p
      ON p.id = s.progress_id
    ORDER BY s.id;

    INSERT INTO refactor_backup.fc04_revisions_before
    SELECT r.*
    FROM "Learner".learner_activity_revisions r
    JOIN refactor_backup.fc02_lpe_before p
      ON p.id = r.progress_id
    ORDER BY r.id;

    INSERT INTO refactor_backup.fc04_sources_before
    SELECT s.*
    FROM "Learner".learner_activity_sources s
    JOIN refactor_backup.fc02_lpe_before p
      ON p.id = s.canonical_progress_id
    ORDER BY s.id;

    INSERT INTO refactor_backup.fc04_journal_before
    SELECT j.*
    FROM "Learner".learner_journal_rows j
    JOIN refactor_backup.fc02_lpe_before p
      ON p.id = j.progress_id
    ORDER BY j.id;

    INSERT INTO refactor_backup.fc04_historical_components_before
    SELECT h.*
    FROM "Learner".learner_progress_historical_components h
    JOIN refactor_backup.fc02_lpe_before p
      ON p.id = h.progress_id
    ORDER BY h.progress_id, h.historical_component_ref, h.source_row_id;

    INSERT INTO refactor_backup.fc04_targets_before
    SELECT t.*
    FROM "Learner".learner_monthly_targets t
    WHERE EXISTS (
        SELECT 1 FROM refactor_backup.fc02_lpe_before p
        WHERE p.learner_id = t.learner_id
    )
    ORDER BY t.id;

    INSERT INTO refactor_backup.fc04_pass_only_before
        (progress_id, learner_id, free_course_ref, free_component_ref,
         dedicated_progress_id, progress_status, progress_deleted,
         is_completed, activity_state, assigned)
    SELECT DISTINCT ON (p.learner_id, p.free_component_ref)
        p.id,
        p.learner_id,
        p.free_course_ref,
        p.free_component_ref,
        dedicated.id,
        dedicated.status,
        dedicated.deleted_at IS NOT NULL,
        dedicated.is_completed,
        dedicated.activity_state,
        EXISTS (
            SELECT 1
            FROM "Learner".learner_free_courses assignment
            WHERE assignment.learner_id = p.learner_id
              AND assignment.free_course_ref = p.free_course_ref
        )
    FROM "Learner".learner_progress_entries p
    JOIN curriculum.free_programme_components component
      ON component.id = p.free_component_ref
    JOIN "Learner".learner_free_course_progress dedicated
      ON dedicated.learner_id = p.learner_id
     AND dedicated.component_ref = p.free_component_ref
    WHERE p.free_course_ref IS NOT NULL
      AND lower(component.type) LIKE '%quiz%'
      AND (
          lower(coalesce(p.activity_status, '')) = 'passed'
          OR coalesce(
              (p.source_payload #>>
                  '{verified_reconciliation,fact,passed}')::boolean,
              false
          )
      )
      AND NOT EXISTS (
          SELECT 1
          FROM "Learner".subject_activity_attempts attempt
          WHERE attempt.learner_id = p.learner_id
            AND attempt.free_component_ref = p.free_component_ref
      )
    ORDER BY p.learner_id, p.free_component_ref, p.id;

    SELECT manifest.lpe_digest, manifest.activity_digest
    INTO STRICT fc02_lpe_digest, fc02_activity_digest
    FROM refactor_backup.fc02_manifest manifest
    WHERE manifest.migration_key = 'FC-02';

    INSERT INTO refactor_backup.fc04_manifest (
        migration_key, created_at,
        source_lpe_count, source_lpe_digest,
        safe_lpe_count, blocked_lpe_count,
        activity_count, activity_digest,
        progress_count, progress_digest,
        attempts_count, attempts_digest,
        certificate_count, certificate_digest,
        signature_count, signature_digest,
        finalization_count, finalization_digest,
        dependency_counts, dependency_digests
    )
    SELECT
        'FC-04',
        clock_timestamp(),
        790,
        fc02_lpe_digest,
        (SELECT count(*)
         FROM refactor_backup.fc04_safe_lpe_ids),
        (SELECT count(DISTINCT p.id)
         FROM refactor_backup.fc02_lpe_before p
         JOIN refactor_backup.fc04_ksb_before k
           ON k.progress_id = p.id),
        790,
        fc02_activity_digest,
        (SELECT count(*)
         FROM "Learner".learner_free_course_progress),
        (SELECT md5(coalesce(
             string_agg(md5(to_jsonb(x)::text), '' ORDER BY x.id),
             ''))
         FROM "Learner".learner_free_course_progress x),
        (SELECT count(*)
         FROM "Learner".subject_activity_attempts
         WHERE free_component_ref IS NOT NULL),
        (SELECT md5(coalesce(
             string_agg(md5(to_jsonb(x)::text), '' ORDER BY x.id),
             ''))
         FROM "Learner".subject_activity_attempts x
         WHERE x.free_component_ref IS NOT NULL),
        (SELECT count(*) FROM "Learner".learner_certificates),
        (SELECT md5(coalesce(
             string_agg(md5(to_jsonb(x)::text), '' ORDER BY x.id),
             ''))
         FROM "Learner".learner_certificates x),
        (SELECT count(*) FROM "Learner".learner_monthly_signatures),
        (SELECT md5(coalesce(
             string_agg(md5(to_jsonb(x)::text), '' ORDER BY x.id),
             ''))
         FROM "Learner".learner_monthly_signatures x),
        (SELECT count(*)
         FROM "Learner".manual_month_finalization_events),
        (SELECT md5(coalesce(
             string_agg(md5(to_jsonb(x)::text), '' ORDER BY x.id),
             ''))
         FROM "Learner".manual_month_finalization_events x),
        jsonb_build_object(
            'ksb', (SELECT count(*)
                    FROM refactor_backup.fc04_ksb_before),
            'segments', (SELECT count(*)
                         FROM refactor_backup.fc04_segments_before),
            'revisions', (SELECT count(*)
                          FROM refactor_backup.fc04_revisions_before),
            'sources', (SELECT count(*)
                        FROM refactor_backup.fc04_sources_before),
            'journal', (SELECT count(*)
                        FROM refactor_backup.fc04_journal_before),
            'historical_components',
                (SELECT count(*)
                 FROM refactor_backup.fc04_historical_components_before),
            'owner_targets', (SELECT count(*)
                              FROM refactor_backup.fc04_targets_before),
            'pass_only', (SELECT count(*)
                          FROM refactor_backup.fc04_pass_only_before)
        ),
        jsonb_build_object(
            'ksb', (SELECT md5(coalesce(string_agg(
                md5(to_jsonb(x)::text), ''
                ORDER BY x.progress_id, x.position), ''))
                FROM refactor_backup.fc04_ksb_before x),
            'segments', (SELECT md5(coalesce(string_agg(
                md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
                FROM refactor_backup.fc04_segments_before x),
            'revisions', (SELECT md5(coalesce(string_agg(
                md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
                FROM refactor_backup.fc04_revisions_before x),
            'sources', (SELECT md5(coalesce(string_agg(
                md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
                FROM refactor_backup.fc04_sources_before x),
            'journal', (SELECT md5(coalesce(string_agg(
                md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
                FROM refactor_backup.fc04_journal_before x),
            'historical_components', (SELECT md5(coalesce(string_agg(
                md5(to_jsonb(x)::text), ''
                ORDER BY x.progress_id, x.historical_component_ref,
                         x.source_row_id), ''))
                FROM refactor_backup.fc04_historical_components_before x),
            'owner_targets', (SELECT md5(coalesce(string_agg(
                md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
                FROM refactor_backup.fc04_targets_before x)
        );
END
$backup$;

DO $backup_contract$
DECLARE
    manifest refactor_backup.fc04_manifest%ROWTYPE;
BEGIN
    SELECT *
    INTO STRICT manifest
    FROM refactor_backup.fc04_manifest
    WHERE migration_key = 'FC-04';

    IF manifest.source_lpe_count <> 790
       OR manifest.safe_lpe_count <> 616
       OR manifest.blocked_lpe_count <> 174
       OR manifest.activity_count <> 790
       OR manifest.progress_count <> 9188
       OR manifest.attempts_count <> 128
       OR manifest.certificate_count <> 43
       OR manifest.signature_count <> 687
       OR manifest.finalization_count <> 1618
       OR manifest.dependency_counts <> jsonb_build_object(
           'ksb', 754,
           'segments', 29,
           'revisions', 386,
           'sources', 965,
           'journal', 175,
           'historical_components', 245,
           'owner_targets', 673,
           'pass_only', 165
       ) THEN
        RAISE EXCEPTION 'FC-04 backup counts changed';
    END IF;

    IF (SELECT count(*)
        FROM refactor_backup.fc04_safe_scopes) <> 15 THEN
        RAISE EXCEPTION 'FC-04 safe scope count changed';
    END IF;

    IF pg_get_serial_sequence(
           'refactor_backup.fc04_segments_before', 'id') IS NOT NULL
       OR pg_get_serial_sequence(
           'refactor_backup.fc04_revisions_before', 'id') IS NOT NULL
       OR pg_get_serial_sequence(
           'refactor_backup.fc04_sources_before', 'id') IS NOT NULL
       OR pg_get_serial_sequence(
           'refactor_backup.fc04_journal_before', 'id') IS NOT NULL
       OR pg_get_serial_sequence(
           'refactor_backup.fc04_targets_before', 'id') IS NOT NULL THEN
        RAISE EXCEPTION
            'FC-04 backup tables retained a sequence/default';
    END IF;

    IF manifest.dependency_digests->>'ksb' IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), ''
               ORDER BY x.progress_id, x.position), ''))
           FROM refactor_backup.fc04_ksb_before x
       )
       OR manifest.dependency_digests->>'segments' IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM refactor_backup.fc04_segments_before x
       )
       OR manifest.dependency_digests->>'revisions' IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM refactor_backup.fc04_revisions_before x
       )
       OR manifest.dependency_digests->>'sources' IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM refactor_backup.fc04_sources_before x
       )
       OR manifest.dependency_digests->>'journal' IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM refactor_backup.fc04_journal_before x
       )
       OR manifest.dependency_digests->>'historical_components'
          IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), ''
               ORDER BY x.progress_id, x.historical_component_ref,
                        x.source_row_id), ''))
           FROM refactor_backup.fc04_historical_components_before x
       )
       OR manifest.dependency_digests->>'owner_targets'
          IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM refactor_backup.fc04_targets_before x
       ) THEN
        RAISE EXCEPTION 'FC-04 backup digest mismatch';
    END IF;
END
$backup_contract$;

-- No dependent business records outside the explicitly reconciled relations
-- may point to a row selected for safe removal.
DO $dependency_guard$
BEGIN
    IF EXISTS (
        SELECT 1 FROM "Learner".evidence_files d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_entry_id
    )
    OR EXISTS (
        SELECT 1 FROM "Learner".extra_activities d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_entry_id
    )
    OR EXISTS (
        SELECT 1 FROM "Learner".learner_activity_documents d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    )
    OR EXISTS (
        SELECT 1 FROM "Learner".learner_quiz_answers d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    )
    OR EXISTS (
        SELECT 1 FROM "Learner".learning_reflection_submissions d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_entry_id
    )
    OR EXISTS (
        SELECT 1 FROM curriculum.source_planned_hours_bulk_items d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    )
    OR EXISTS (
        SELECT 1 FROM "Engagement".shared_reward_acceptances d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    )
    OR EXISTS (
        SELECT 1 FROM "Engagement".shared_reward_outbox d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    )
    OR EXISTS (
        SELECT 1 FROM "Engagement".shared_reward_saved_progress d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    )
    OR EXISTS (
        SELECT 1 FROM "Learner".learner_quiz_grade_corrections d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    )
    OR EXISTS (
        SELECT 1 FROM "Learner".ksb_learner_progress d
        JOIN refactor_backup.fc04_safe_lpe_ids s
          ON s.progress_id = d.progress_id
    ) THEN
        RAISE EXCEPTION
            'FC-04 safe scope gained an unresolved dependency';
    END IF;
END
$dependency_guard$;

-- FC-03 trigger correction. Free Course-only attempts no longer invalidate
-- Main Monthly Actual; main/free identity transitions still invalidate.
DO $attempt_trigger_guard$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'Learner'
          AND table_name = 'subject_activity_attempts'
          AND column_name = 'free_component_ref'
    ) THEN
        RAISE EXCEPTION 'FC-04 stopped: free_component_ref is missing';
    END IF;
    IF (SELECT count(*) FROM pg_trigger
        WHERE tgrelid =
            '"Learner".subject_activity_attempts'::regclass
          AND NOT tgisinternal
          AND tgfoid =
            '"Learner".monthly_actual_event_11()'::regprocedure) <> 3 THEN
        RAISE EXCEPTION
            'FC-04 stopped: expected three attempt-cache triggers';
    END IF;
END
$attempt_trigger_guard$;

CREATE OR REPLACE FUNCTION "Learner".monthly_actual_event_11()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE
    owner_ids bigint[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        WITH changed AS (
            SELECT id, enrolment_id, aptem_id, group_id, activity_id,
                   definition, completed, score_percent, submitted_at,
                   learner_id
            FROM new_rows
            WHERE free_component_ref IS NULL
        ), owners AS (
            SELECT learner_id FROM changed
            UNION
            SELECT learner.id
            FROM changed
            JOIN "Learner".learners learner
              ON learner.enrolment_id = changed.enrolment_id
             AND learner.aptem_id = changed.aptem_id
        )
        SELECT array_agg(DISTINCT learner_id ORDER BY learner_id)
        INTO owner_ids FROM owners WHERE learner_id IS NOT NULL;
    ELSIF TG_OP = 'DELETE' THEN
        WITH changed AS (
            SELECT id, enrolment_id, aptem_id, group_id, activity_id,
                   definition, completed, score_percent, submitted_at,
                   learner_id
            FROM old_rows
            WHERE free_component_ref IS NULL
        ), owners AS (
            SELECT learner_id FROM changed
            UNION
            SELECT learner.id
            FROM changed
            JOIN "Learner".learners learner
              ON learner.enrolment_id = changed.enrolment_id
             AND learner.aptem_id = changed.aptem_id
        )
        SELECT array_agg(DISTINCT learner_id ORDER BY learner_id)
        INTO owner_ids FROM owners WHERE learner_id IS NOT NULL;
    ELSIF TG_OP = 'UPDATE' THEN
        WITH changed AS (
            (SELECT id, enrolment_id, aptem_id, group_id, activity_id,
                    definition, completed, score_percent, submitted_at,
                    learner_id
             FROM new_rows WHERE free_component_ref IS NULL
             EXCEPT
             SELECT id, enrolment_id, aptem_id, group_id, activity_id,
                    definition, completed, score_percent, submitted_at,
                    learner_id
             FROM old_rows WHERE free_component_ref IS NULL)
            UNION
            (SELECT id, enrolment_id, aptem_id, group_id, activity_id,
                    definition, completed, score_percent, submitted_at,
                    learner_id
             FROM old_rows WHERE free_component_ref IS NULL
             EXCEPT
             SELECT id, enrolment_id, aptem_id, group_id, activity_id,
                    definition, completed, score_percent, submitted_at,
                    learner_id
             FROM new_rows WHERE free_component_ref IS NULL)
        ), owners AS (
            SELECT learner_id FROM changed
            UNION
            SELECT learner.id
            FROM changed
            JOIN "Learner".learners learner
              ON learner.enrolment_id = changed.enrolment_id
             AND learner.aptem_id = changed.aptem_id
        )
        SELECT array_agg(DISTINCT learner_id ORDER BY learner_id)
        INTO owner_ids FROM owners WHERE learner_id IS NOT NULL;
    END IF;

    IF coalesce(cardinality(owner_ids), 0) > 0 THEN
        PERFORM "Learner".invalidate_monthly_actuals(owner_ids);
    END IF;
    RETURN NULL;
END
$function$;

DROP TABLE IF EXISTS
    "Learner".learner_free_course_activity_entries
RESTRICT;

DO $safe_delete$
DECLARE
    deleted_count bigint;
BEGIN
    DELETE FROM "Learner".learner_activity_reporting_segments d
    USING refactor_backup.fc04_safe_lpe_ids s
    WHERE d.progress_id = s.progress_id;

    DELETE FROM "Learner".learner_progress_historical_components d
    USING refactor_backup.fc04_safe_lpe_ids s
    WHERE d.progress_id = s.progress_id;

    UPDATE "Learner".learner_activity_revisions d
    SET progress_id = NULL
    FROM refactor_backup.fc04_safe_lpe_ids s
    WHERE d.progress_id = s.progress_id;

    UPDATE "Learner".learner_activity_sources d
    SET canonical_progress_id = NULL
    FROM refactor_backup.fc04_safe_lpe_ids s
    WHERE d.canonical_progress_id = s.progress_id;

    UPDATE "Learner".learner_journal_rows d
    SET progress_id = NULL
    FROM refactor_backup.fc04_safe_lpe_ids s
    WHERE d.progress_id = s.progress_id;

    DELETE FROM "Learner".learner_progress_entries p
    USING refactor_backup.fc04_safe_lpe_ids s
    WHERE p.id = s.progress_id;

    GET DIAGNOSTICS deleted_count = ROW_COUNT;

    IF deleted_count NOT IN (0, 616) THEN
        RAISE EXCEPTION
            'FC-04 expected 616 first-run deletions or a repeat no-op; got %',
            deleted_count;
    END IF;

    IF deleted_count = 616 THEN
        -- The delete trigger invalidates every eligible open target for the
        -- affected owners. Restore unrelated months byte-for-byte and leave
        -- only the six affected, unprotected target caches invalidated for the
        -- canonical application refresh worker.
        UPDATE "Learner".learner_monthly_targets target
        SET actual_seconds_total = backup.actual_seconds_total,
            actual_updated_at = backup.actual_updated_at,
            actual_summary = backup.actual_summary
        FROM refactor_backup.fc04_targets_before backup
        WHERE target.id = backup.id
          AND target.learner_id = backup.learner_id
          AND target.month_status = 'open'
          AND NOT EXISTS (
              SELECT 1
              FROM refactor_backup.fc04_safe_scopes scope
              WHERE scope.learner_id = target.learner_id
                AND scope.report_month = target.report_month
          )
          AND NOT EXISTS (
              SELECT 1
              FROM "Learner".learner_monthly_signatures signature
              WHERE signature.learner_id = target.learner_id
                AND signature.report_month = target.report_month
                AND signature.review_confirmed IS TRUE
          )
          AND (
              SELECT event.event_type
              FROM "Learner".manual_month_finalization_events event
              WHERE event.learner_id = target.learner_id
                AND event.report_month = target.report_month
              ORDER BY event.id DESC LIMIT 1
          ) IS DISTINCT FROM 'finalized';

        IF (SELECT count(*)
            FROM "Learner".learner_monthly_targets target
            JOIN refactor_backup.fc04_safe_scopes scope
              ON scope.learner_id = target.learner_id
             AND scope.report_month = target.report_month
            WHERE target.month_status = 'open'
              AND NOT EXISTS (
                  SELECT 1
                  FROM "Learner".learner_monthly_signatures signature
                  WHERE signature.learner_id = target.learner_id
                    AND signature.report_month = target.report_month
                    AND signature.review_confirmed IS TRUE
              )
              AND (
                  SELECT event.event_type
                  FROM "Learner".manual_month_finalization_events event
                  WHERE event.learner_id = target.learner_id
                    AND event.report_month = target.report_month
                  ORDER BY event.id DESC LIMIT 1
              ) IS DISTINCT FROM 'finalized'
              AND (
                  target.actual_seconds_total IS NOT NULL
                  OR target.actual_updated_at IS NOT NULL
                  OR target.actual_summary IS NOT NULL
              )) <> 0 THEN
            RAISE EXCEPTION
                'FC-04 affected unprotected cache was not invalidated';
        END IF;
    END IF;

    UPDATE refactor_backup.fc04_manifest
    SET completed_at = coalesce(completed_at, clock_timestamp()),
        safe_deleted_count = greatest(safe_deleted_count, deleted_count),
        activity_table_dropped = true
    WHERE migration_key = 'FC-04';
END
$safe_delete$;

DO $postconditions$
DECLARE
    manifest refactor_backup.fc04_manifest%ROWTYPE;
    free_actual numeric;
    free_planned numeric;
BEGIN
    SELECT *
    INTO STRICT manifest
    FROM refactor_backup.fc04_manifest
    WHERE migration_key = 'FC-04';

    IF manifest.safe_deleted_count <> 616
       OR manifest.activity_table_dropped IS NOT TRUE
       OR to_regclass(
           '"Learner".learner_free_course_activity_entries'
       ) IS NOT NULL THEN
        RAISE EXCEPTION 'FC-04 cleanup state is incomplete';
    END IF;

    IF (SELECT count(*)
        FROM "Learner".learner_progress_entries
        WHERE free_course_ref IS NOT NULL
          AND free_component_ref IS NOT NULL) <> 174
       OR EXISTS (
           SELECT 1
           FROM "Learner".learner_progress_entries p
           WHERE p.free_course_ref IS NOT NULL
             AND p.free_component_ref IS NOT NULL
             AND NOT EXISTS (
                 SELECT 1
                 FROM "Learner".ksb_learner_progress k
                 WHERE k.progress_id = p.id
             )
       )
       OR (SELECT count(*)
           FROM "Learner".ksb_learner_progress k
           JOIN "Learner".learner_progress_entries p
             ON p.id = k.progress_id
           WHERE p.free_course_ref IS NOT NULL
             AND p.free_component_ref IS NOT NULL) <> 754 THEN
        RAISE EXCEPTION 'FC-04 KSB-blocked scope changed';
    END IF;

    IF (SELECT count(*)
        FROM "Learner".learner_free_course_progress) <> 9188
       OR manifest.progress_digest IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM "Learner".learner_free_course_progress x
       ) THEN
        RAISE EXCEPTION 'FC-04 changed dedicated progress';
    END IF;

    IF manifest.attempts_count IS DISTINCT FROM (
           SELECT count(*)
           FROM "Learner".subject_activity_attempts
           WHERE free_component_ref IS NOT NULL
       )
       OR manifest.attempts_digest IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM "Learner".subject_activity_attempts x
           WHERE x.free_component_ref IS NOT NULL
       ) THEN
        RAISE EXCEPTION 'FC-04 changed canonical Free Course attempts';
    END IF;

    IF manifest.certificate_count IS DISTINCT FROM (
           SELECT count(*) FROM "Learner".learner_certificates
       )
       OR manifest.certificate_digest IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM "Learner".learner_certificates x
       )
       OR manifest.signature_count IS DISTINCT FROM (
           SELECT count(*) FROM "Learner".learner_monthly_signatures
       )
       OR manifest.signature_digest IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM "Learner".learner_monthly_signatures x
       )
       OR manifest.finalization_count IS DISTINCT FROM (
           SELECT count(*)
           FROM "Learner".manual_month_finalization_events
       )
       OR manifest.finalization_digest IS DISTINCT FROM (
           SELECT md5(coalesce(string_agg(
               md5(to_jsonb(x)::text), '' ORDER BY x.id), ''))
           FROM "Learner".manual_month_finalization_events x
       ) THEN
        RAISE EXCEPTION
            'FC-04 changed certificates, signatures, or finalizations';
    END IF;

    IF (SELECT count(*)
        FROM refactor_backup.fc04_pass_only_before) <> 165
       OR (SELECT count(*)
           FROM refactor_backup.fc04_pass_only_before fact
           JOIN "Learner".learner_free_course_progress progress
             ON progress.id = fact.dedicated_progress_id
            AND progress.learner_id = fact.learner_id
            AND progress.component_ref = fact.free_component_ref
           WHERE progress.status = 'active'
             AND progress.deleted_at IS NULL
             AND progress.is_completed
             AND progress.activity_state = 'completed') <> 161
       OR (SELECT count(*)
           FROM refactor_backup.fc04_pass_only_before fact
           JOIN "Learner".learner_free_course_progress progress
             ON progress.id = fact.dedicated_progress_id
           WHERE progress.status = 'active'
             AND progress.deleted_at IS NULL
             AND NOT progress.is_completed
             AND progress.activity_state = 'not_started') <> 4
       OR (SELECT count(*)
           FROM refactor_backup.fc04_pass_only_before
           WHERE assigned) <> 43 THEN
        RAISE EXCEPTION 'FC-04 pass-only fact behavior changed';
    END IF;

    SELECT coalesce(sum(component.expected_otjh), 0)
    INTO free_actual
    FROM "Learner".learner_free_course_progress progress
    JOIN "Learner".learner_free_courses assignment
      ON assignment.learner_id = progress.learner_id
     AND assignment.free_course_ref = progress.free_course_ref
    JOIN curriculum.free_programme_components component
      ON component.id = progress.component_ref
     AND component.deleted_at IS NULL
    JOIN curriculum.free_course_weeks week
      ON week.id = component.free_module_id
     AND week.course_id = progress.free_course_ref
     AND week.deleted_at IS NULL
     AND week.status = 'active'
    JOIN curriculum.free_courses course
      ON course.id = week.course_id
     AND course.status = 'active'
    WHERE progress.is_completed IS TRUE
      AND progress.status = 'active'
      AND progress.deleted_at IS NULL;

    SELECT coalesce(sum(component.expected_otjh), 0)
    INTO free_planned
    FROM "Learner".learner_free_courses assignment
    JOIN curriculum.free_courses course
      ON course.id = assignment.free_course_ref
     AND course.status = 'active'
    JOIN curriculum.free_course_weeks week
      ON week.course_id = course.id
     AND week.deleted_at IS NULL
     AND week.status = 'active'
    JOIN curriculum.free_programme_components component
      ON component.free_module_id = week.id
     AND component.deleted_at IS NULL;

    IF free_actual <> 56.57 OR free_planned <> 267.92 THEN
        RAISE EXCEPTION
            'FC-04 Free Course totals changed: actual %, planned %',
            free_actual, free_planned;
    END IF;

    IF (SELECT count(*) FROM pg_trigger
        WHERE tgrelid =
            '"Learner".subject_activity_attempts'::regclass
          AND NOT tgisinternal
          AND tgfoid =
            '"Learner".monthly_actual_event_11()'::regprocedure) <> 3
       OR pg_get_functiondef(
           '"Learner".monthly_actual_event_11()'::regprocedure
       ) NOT LIKE '%free_component_ref IS NULL%' THEN
        RAISE EXCEPTION 'FC-04 attempt-cache correction is absent';
    END IF;
END
$postconditions$;

COMMIT;

-- Required immediately after this commit, with the FC-03 application already
-- deployed: run refresh_monthly_actual_cache for the distinct learner_id values
-- in refactor_backup.fc04_safe_scopes. The six invalidated, unprotected target
-- rows must then be non-null and must match the canonical main-only Monthly Logs
-- projection. Do not pass --sync-completed-hours.
