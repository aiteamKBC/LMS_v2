"""Atomically bind accepted submissions to owned Progress on their write event.

No startup hooks, polling or automatic historical backfill. Extra Activities
retain their independent approval workflow.
"""
from django.db import migrations

TABLE = '"Learner".learning_reflection_submissions'
PROGRESS = '"Learner".learner_progress_entries'
FUNCTION = '"Learner".link_accepted_reflection_progress()'
TRIGGER = 'reflection_accepted_progress_link'
OWNER_FK = 'learning_reflections_progress_owner_fk'
INDEX = 'reflection_progress_source_unique'
BODY = r"""
DECLARE
    owner_type text;
    owner_programme text;
    wanted_ref text := 'reflection:' || NEW.id::text;
    linked "Learner".learner_progress_entries%ROWTYPE;
    candidates bigint[];
    hours_text text := btrim(coalesce(NEW.actual_time_hours, ''));
    parts text[];
    seconds_value bigint;
    month_value text;
    target_id bigint;
    quiz_reference text := coalesce(NEW.quiz_id::text,
        CASE WHEN NEW.activity_type='quiz' AND NEW.activity_id ~ '^quiz-[0-9]+$'
             THEN substr(NEW.activity_id,6) END);
    receipt_id text := NEW.full_submission->'lectureReflectionTime'->>'progressEntryId';
    receipt_matches boolean := false;
BEGIN
    IF NEW.activity_type = 'extra_activity' THEN RETURN NEW; END IF;
    -- Submission saves use INSERT ... ON CONFLICT with a fresh proposed UUID.
    -- Only the eventual UPDATE has the persisted submission identity. The
    -- composite FK still checks ownership for unreviewed inserts.
    IF TG_OP='INSERT' AND NEW.status NOT IN ('accepted','partial') THEN RETURN NEW; END IF;
    IF TG_OP='UPDATE' AND OLD.progress_entry_id IS DISTINCT FROM NEW.progress_entry_id
       AND EXISTS (SELECT 1 FROM "Learner".learner_progress_entries p
           WHERE p.id=OLD.progress_entry_id AND p.source_system='reflection_submission'
             AND p.source_activity_id=NEW.id::text) THEN
        IF NEW.progress_entry_id IS NULL THEN
            NEW.progress_entry_id:=OLD.progress_entry_id;
        ELSE
            RAISE EXCEPTION 'A submission-owned activity cannot be replaced by another attempt' USING ERRCODE='23514';
        END IF;
    END IF;
    IF NEW.status NOT IN ('accepted','partial') AND NEW.progress_entry_id IS NULL THEN RETURN NEW; END IF;
    IF NEW.progress_entry_id IS NULL
       AND NEW.full_submission->>'submissionOrigin' = 'imported_legacy' THEN RETURN NEW; END IF;
    SELECT learner_type,programme_id INTO owner_type,owner_programme
      FROM "Learner".learners WHERE id=NEW.learner_id FOR UPDATE;
    IF NOT FOUND OR owner_type IS DISTINCT FROM NEW.learner_kind THEN
        RAISE EXCEPTION 'Submission and Progress require the same canonical learner'
            USING ERRCODE='23503';
    END IF;
    IF NEW.progress_entry_id IS NOT NULL THEN
        SELECT * INTO linked FROM "Learner".learner_progress_entries
          WHERE id=NEW.progress_entry_id FOR UPDATE;
        IF NOT FOUND OR linked.learner_id<>NEW.learner_id THEN
            RAISE EXCEPTION 'Submission Progress belongs to a different learner' USING ERRCODE='23503';
        END IF;
        IF linked.source_system='reflection_submission' AND linked.source_activity_id<>NEW.id::text THEN
            IF NEW.activity_type='assignment' AND nullif(NEW.assignment_topic_id,'') IS NOT NULL
               AND linked.component_ref=NEW.component_ref
               AND nullif(linked.source_payload->>'assignment_topic_id','') IS NOT NULL
               AND linked.source_payload->>'assignment_topic_id'<>NEW.assignment_topic_id THEN
                -- The legacy lineage lookup returns the last topic on a card.
                -- Resolve this topic by its own submission identity below.
                NEW.progress_entry_id:=NULL;
            ELSE
                RAISE EXCEPTION 'Progress belongs to another submission' USING ERRCODE='23514';
            END IF;
        END IF;
    END IF;
    IF NEW.progress_entry_id IS NULL THEN
        -- A server-owned lecture receipt can refer to its linked recording card.
        -- Ownership and the curriculum relationship must both hold.
        IF receipt_id ~ '^[0-9]+$' THEN
            SELECT * INTO linked FROM "Learner".learner_progress_entries p
              WHERE p.id=receipt_id::bigint AND p.learner_id=NEW.learner_id
                AND (p.component_ref=NEW.component_ref OR EXISTS (
                    SELECT 1 FROM curriculum.components recording
                    JOIN curriculum.components live ON live.id=NEW.component_ref
                    WHERE recording.id=p.component_ref AND recording.type='recording_placeholder'
                      AND recording.module_catalogue_id=live.module_catalogue_id
                      AND recording.settings_json->>'linkedLiveSessionComponentId'=live.id));
            IF FOUND THEN
                IF linked.deleted_at IS NOT NULL THEN
                    RAISE EXCEPTION 'Reflection time receipt refers to an archived activity' USING ERRCODE='23514';
                END IF;
                NEW.progress_entry_id:=linked.id;
                receipt_matches:=true;
            END IF;
        END IF;
        IF NEW.progress_entry_id IS NULL THEN
        SELECT array_agg(id ORDER BY id) INTO candidates
          FROM "Learner".learner_progress_entries
          WHERE learner_id=NEW.learner_id
            AND ((source_system='reflection_submission' AND source_activity_id=NEW.id::text)
                 OR source_payload->>'original_source_ref'=wanted_ref);
        IF coalesce(cardinality(candidates),0)>1 THEN
            RAISE EXCEPTION 'Submission has conflicting source activities' USING ERRCODE='23514';
        END IF;
        IF coalesce(cardinality(candidates),0)=0 AND coalesce(NEW.assignment_topic_id,'')='' THEN
            SELECT array_agg(p.id ORDER BY p.id) INTO candidates
              FROM "Learner".learner_progress_entries p
              WHERE p.learner_id=NEW.learner_id AND p.deleted_at IS NULL
                AND p.kind<>'activity_event'
                AND (nullif(p.component_ref,'')=nullif(NEW.component_ref,'')
                     OR (NEW.activity_type='quiz' AND p.kind='quiz' AND p.quiz_ref=quiz_reference))
                AND (NEW.plan_component_id IS NULL OR p.plan_component_id IS NULL
                     OR p.plan_component_id=NEW.plan_component_id)
                AND NOT EXISTS (SELECT 1 FROM "Learner".learning_reflection_submissions other
                    WHERE other.progress_entry_id=p.id AND other.id<>NEW.id);
        END IF;
        END IF;
        IF coalesce(cardinality(candidates),0)>1 THEN
            RAISE EXCEPTION 'More than one attempt matches; provide the verified Progress link'
                USING ERRCODE='23514';
        END IF;
        IF coalesce(cardinality(candidates),0)=1 THEN
            NEW.progress_entry_id:=candidates[1];
            SELECT * INTO linked FROM "Learner".learner_progress_entries
                WHERE id=NEW.progress_entry_id FOR UPDATE;
        END IF;
    END IF;
    -- Linking a real activity never overwrites its time or evidence.
    IF NEW.progress_entry_id IS NOT NULL AND linked.source_system<>'reflection_submission' THEN
        IF NEW.status IN ('accepted','partial') OR TG_OP='INSERT' OR OLD.progress_entry_id IS DISTINCT FROM NEW.progress_entry_id
           OR OLD.component_ref IS DISTINCT FROM NEW.component_ref
           OR OLD.plan_component_id IS DISTINCT FROM NEW.plan_component_id THEN
            IF linked.deleted_at IS NOT NULL
               OR (NOT receipt_matches AND nullif(NEW.component_ref,'') IS NOT NULL
                   AND nullif(linked.component_ref,'') IS DISTINCT FROM nullif(NEW.component_ref,''))
               OR (NEW.activity_type='quiz' AND quiz_reference IS NOT NULL
                   AND nullif(NEW.component_ref,'') IS NULL AND linked.quiz_ref IS DISTINCT FROM quiz_reference)
               OR (NEW.plan_component_id IS NOT NULL AND linked.plan_component_id IS NOT NULL
                   AND NEW.plan_component_id<>linked.plan_component_id) THEN
                RAISE EXCEPTION 'Progress does not match this submission activity' USING ERRCODE='23514';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF hours_text ~ '^[+]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]+)?$' THEN
        seconds_value:=round(hours_text::numeric*3600);
    ELSIF hours_text ~ '^[0-9]+:[0-9]+$' THEN
        parts:=string_to_array(hours_text,':');
        IF parts[2]::numeric>=60 THEN
            RAISE EXCEPTION 'Accepted submission duration is invalid' USING ERRCODE='23514';
        END IF;
        seconds_value:=parts[1]::bigint*60+parts[2]::bigint;
    ELSIF hours_text ~ '^[0-9]+:[0-5][0-9]:[0-5][0-9]([.][0-9]+)?$' THEN
        parts:=string_to_array(hours_text,':');
        seconds_value:=round(parts[1]::numeric*3600+parts[2]::numeric*60+parts[3]::numeric);
    ELSIF hours_text<>'' THEN
        RAISE EXCEPTION 'Accepted submission duration is invalid' USING ERRCODE='23514';
    END IF;
    month_value:=to_char(NEW.submitted_at AT TIME ZONE 'Europe/London','YYYY-MM');
    SELECT id INTO target_id FROM "Learner".learner_monthly_targets
      WHERE learner_id=NEW.learner_id AND report_month=month_value
        AND coalesce(programme_profile_id,'')=''
        AND (programme_id IS NULL OR programme_id IS NOT DISTINCT FROM owner_programme)
      ORDER BY (programme_id IS NOT DISTINCT FROM owner_programme) DESC,updated_at DESC,id DESC LIMIT 1;
    IF NEW.monthly_target_id IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM "Learner".learner_monthly_targets
            WHERE id=NEW.monthly_target_id AND learner_id=NEW.learner_id AND report_month=month_value) THEN
            RAISE EXCEPTION 'Submission monthly target does not match its owner and month' USING ERRCODE='23503';
        END IF;
        target_id:=NEW.monthly_target_id;
    END IF;
    IF NEW.progress_entry_id IS NULL THEN
        INSERT INTO "Learner".learner_progress_entries (
            learner_id,entry_order,kind,module_title,week_title,component_title,component_type,
            component_ref,quiz_ref,plan_component_id,programme_ref,cohort_ref,group_ref,module_ref,week_ref,
            submitted_at,feed_kind,feed_action,feed_title,feed_occurred_at,
            component_link_status,component_link_source,source_system,source_activity_id,
            canonical_activity_key,activity_status,accepted,actual_seconds,actual_basis,
            reporting_started_at,reporting_month,source_payload,monthly_target_id)
        SELECT NEW.learner_id,coalesce(max(entry_order),0)+1,'reflection',
            coalesce(NEW.module_title,''),coalesce(NEW.week_title,''),coalesce(NEW.activity_title,''),
            NEW.activity_type,NEW.component_ref,quiz_reference,NEW.plan_component_id,NEW.programme_ref,
            NEW.cohort_ref,NEW.group_ref,NEW.module_ref,NEW.week_ref,NEW.submitted_at,
            'activity','reviewed',coalesce(NEW.activity_title,''),NEW.reviewed_at,
            CASE WHEN nullif(NEW.component_ref,'') IS NULL THEN 'non_component_activity' ELSE 'linked' END,
            'reflection_submission','reflection_submission',NEW.id::text,wanted_ref,
            NEW.status,NEW.status IN ('accepted','partial'),seconds_value,'reflection:coach_review',
            NEW.submitted_at,month_value,jsonb_build_object(
                'original_source_ref',wanted_ref,'reflection_submission_id',NEW.id::text,
                'assignment_topic_id',NEW.assignment_topic_id,'ksb_codes',NEW.ksb_codes,
                'activity_date',NEW.date_completed),
            target_id
        FROM "Learner".learner_progress_entries WHERE learner_id=NEW.learner_id
        RETURNING id INTO NEW.progress_entry_id;
        -- Preserve the submission's KSBs using the same exact standard/version
        -- resolution as ksb_definition_links.assigned_definition_ids. Ambiguous
        -- or unavailable definitions remain unresolved, never guessed.
        INSERT INTO "Learner".ksb_learner_progress
            (progress_id,position,ksb_code,source_type,source_id,standard_ksb_id)
        WITH codes AS (
            SELECT upper(btrim(value)) AS code,ordinality AS position
              FROM jsonb_array_elements_text(coalesce(NEW.ksb_codes,'[]'::jsonb)) WITH ORDINALITY
        ), definitions AS (
            SELECT upper(btrim(d.ksb_code)) AS code,min(d.id) AS definition_id
              FROM "Learner".learners l
              LEFT JOIN curriculum.programmes p ON p.programme_id=l.programme_id
              JOIN curriculum.ksb_standard_versions v
                ON v.standard_ref=coalesce(l.standard_ref,p.standard_ref)
               AND v.standard_version=coalesce(l.standard_version,p.standard_version)
              JOIN curriculum.ksb_standard_definitions d
                ON d.standard_ref=v.standard_ref AND d.standard_version=v.standard_version
             WHERE l.id=NEW.learner_id AND upper(btrim(d.ksb_code)) IN (SELECT code FROM codes)
               AND (l.standard_ref IS NULL OR p.standard_ref IS NULL OR l.standard_ref=p.standard_ref)
             GROUP BY upper(btrim(d.ksb_code)) HAVING count(DISTINCT d.id)=1
        ) SELECT NEW.progress_entry_id,c.position,c.code,'reflection_submission',NEW.id::text,d.definition_id
            FROM codes c LEFT JOIN definitions d ON d.code=c.code WHERE c.code<>'';
    ELSE
        IF linked.deleted_at IS NOT NULL THEN
            RAISE EXCEPTION 'Submission activity is archived; review its history first' USING ERRCODE='23514';
        END IF;
        IF TG_OP='UPDATE' AND (OLD.learner_id IS DISTINCT FROM NEW.learner_id
            OR OLD.component_ref IS DISTINCT FROM NEW.component_ref
            OR OLD.assignment_topic_id IS DISTINCT FROM NEW.assignment_topic_id
            OR OLD.activity_id IS DISTINCT FROM NEW.activity_id
            OR OLD.activity_type IS DISTINCT FROM NEW.activity_type
            OR OLD.quiz_id IS DISTINCT FROM NEW.quiz_id
            OR OLD.plan_component_id IS DISTINCT FROM NEW.plan_component_id) THEN
            RAISE EXCEPTION 'Linked submission activity identity cannot be reassigned' USING ERRCODE='23514';
        END IF;
        UPDATE "Learner".learner_progress_entries
          SET accepted=NEW.status IN ('accepted','partial'),activity_status=NEW.status,
              actual_seconds=CASE WHEN TG_OP='INSERT'
                  OR OLD.actual_time_hours IS DISTINCT FROM NEW.actual_time_hours
                  THEN seconds_value ELSE actual_seconds END,
              ssot_updated_at=now()
          WHERE id=NEW.progress_entry_id
            AND (accepted IS DISTINCT FROM (NEW.status IN ('accepted','partial'))
                 OR activity_status IS DISTINCT FROM NEW.status
                 OR (TG_OP='UPDATE' AND OLD.actual_time_hours IS DISTINCT FROM NEW.actual_time_hours));
    END IF;
    RETURN NEW;
END
"""


def normalise(value):
    return ' '.join(value.replace('"', '').replace('(', ' ( ').replace(')', ' ) ').replace(',', ' , ').split())


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='60s'")
        cursor.execute('SELECT to_regclass(%s),to_regclass(%s)', [TABLE, PROGRESS])
        present = cursor.fetchone()
        if not any(present):
            return
        if not all(present):
            raise RuntimeError('Submissions and Progress must both exist.')
        cursor.execute('''SELECT format_type(atttypid,atttypmod) FROM pg_attribute
            WHERE attrelid=%s::regclass AND attname='learner_id' AND NOT attisdropped''', [TABLE])
        if cursor.fetchone() != ('bigint',):
            raise RuntimeError('Canonical submission learner ownership must be migrated first.')
        cursor.execute('SELECT prosrc FROM pg_proc WHERE oid=to_regprocedure(%s)', [FUNCTION])
        existing = cursor.fetchone()
        if existing and existing[0].strip() != BODY.strip():
            raise RuntimeError('Preserve the existing reflection link function; its definition differs.')
        index_sql = f'''CREATE UNIQUE INDEX {INDEX} ON {PROGRESS}
            USING btree (source_activity_id) WHERE source_system='reflection_submission' AND deleted_at IS NULL'''
        cursor.execute('''SELECT pg_get_indexdef(indexrelid),indisvalid,indisunique,indrelid::regclass::text,
            pg_get_indexdef(indexrelid,1,true),indnkeyatts,indnatts,pg_get_expr(indpred,indrelid)
            FROM pg_index WHERE indexrelid=to_regclass(%s)''', [f'"Learner".{INDEX}'])
        index = cursor.fetchone()
        if index and (not index[1] or index[2:7] != (True,PROGRESS,'source_activity_id',1,1)
                      or normalise(index[7]) != normalise("((source_system = 'reflection_submission'::text) AND (deleted_at IS NULL))")):
            raise RuntimeError('Preserve the existing reflection source index.')
        if not index:
            cursor.execute(index_sql)
        cursor.execute('''SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conrelid=%s::regclass AND conname=%s''', [TABLE, OWNER_FK])
        existing_fk = cursor.fetchone()
        definition = f'FOREIGN KEY (progress_entry_id, learner_id) REFERENCES {PROGRESS}(id, learner_id) ON DELETE RESTRICT'
        if existing_fk and normalise(existing_fk[0]) != normalise(definition):
            raise RuntimeError('Preserve the existing submission ownership constraint.')
        if not existing_fk:
            cursor.execute(f'ALTER TABLE {TABLE} ADD CONSTRAINT {OWNER_FK} {definition} NOT VALID')
            cursor.execute(f'ALTER TABLE {TABLE} VALIDATE CONSTRAINT {OWNER_FK}')
        cursor.execute(f'''CREATE OR REPLACE FUNCTION {FUNCTION} RETURNS trigger LANGUAGE plpgsql AS $link$
{BODY}
$link$''')
        trigger_sql = f'''CREATE TRIGGER {TRIGGER} BEFORE INSERT OR UPDATE OF status,
                progress_entry_id,learner_id,learner_kind,component_ref,plan_component_id,
                assignment_topic_id,actual_time_hours,activity_id,activity_type,quiz_id ON {TABLE}
                FOR EACH ROW EXECUTE FUNCTION {FUNCTION}'''
        cursor.execute('SELECT pg_get_triggerdef(oid),tgenabled FROM pg_trigger WHERE tgrelid=%s::regclass AND tgname=%s', [TABLE, TRIGGER])
        existing_trigger = cursor.fetchone()
        if existing_trigger and (normalise(existing_trigger[0]) != normalise(trigger_sql) or existing_trigger[1]!='O'):
            raise RuntimeError('Preserve the existing submission trigger.')
        if not existing_trigger:
            cursor.execute(trigger_sql)


def uninstall(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute(f'DROP TRIGGER IF EXISTS {TRIGGER} ON {TABLE}')
        cursor.execute(f'DROP FUNCTION IF EXISTS {FUNCTION}')
        cursor.execute(f'ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {OWNER_FK}')
        cursor.execute(f'DROP INDEX IF EXISTS "Learner".{INDEX}')


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0037_activity_revision_owner_integrity')]
    operations = [migrations.RunPython(install, uninstall, hints={'learner_schema_migration': True})]

