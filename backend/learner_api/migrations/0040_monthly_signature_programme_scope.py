"""Resolve new monthly signoffs within a programme; preserve linked history.

No historical relinking/backfill, startup hooks, polling, or new workers.
"""
from django.db import migrations


RESOLVE = r'''
CREATE OR REPLACE FUNCTION "Learner".monthly_signature_target(
    owner_id bigint, month_key text, signature_programme text)
RETURNS bigint LANGUAGE plpgsql SET search_path TO pg_catalog AS $body$
DECLARE
    owner_programme text;
    owner_enrolment bigint;
    requested_programme text;
    key_prefix text;
    candidates bigint[];
BEGIN
    SELECT programme_id,enrolment_id INTO owner_programme,owner_enrolment
      FROM "Learner".learners WHERE id=owner_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Monthly signature owner is unavailable'; END IF;
    key_prefix := 'lms:' || owner_enrolment::text || ':programme:';
    IF signature_programme LIKE 'lms:%:programme:%' THEN
        IF key_prefix IS NULL OR left(signature_programme,length(key_prefix))<>key_prefix THEN
            RAISE EXCEPTION 'Monthly signature programme owner mismatch';
        END IF;
        requested_programme := nullif(substring(signature_programme FROM length(key_prefix)+1),'');
        IF requested_programme IS NULL THEN RAISE EXCEPTION 'Monthly signature programme is missing'; END IF;
    ELSE
        -- An old, unlinked signature does not prove which historical programme
        -- was signed. Never guess when multiple programme targets exist.
        IF (SELECT count(*) FROM "Learner".learner_monthly_targets
            WHERE learner_id=owner_id AND report_month=month_key)>1 THEN
            RAISE EXCEPTION 'Monthly signature programme needs review';
        END IF;
        requested_programme := owner_programme;
    END IF;
    SELECT array_agg(t.id ORDER BY t.id) INTO candidates
      FROM "Learner".learner_monthly_targets t
      WHERE t.learner_id=owner_id AND t.report_month=month_key
        AND coalesce(t.programme_profile_id,'')=''
        AND (t.programme_id IS NOT DISTINCT FROM requested_programme OR
          (t.programme_id IS NULL AND NOT EXISTS (
            SELECT 1 FROM "Learner".learner_monthly_targets exact_target
            WHERE exact_target.learner_id=owner_id AND exact_target.report_month=month_key
              AND coalesce(exact_target.programme_profile_id,'')=''
              AND exact_target.programme_id IS NOT DISTINCT FROM requested_programme)));
    IF coalesce(cardinality(candidates),0)>1 THEN
        RAISE EXCEPTION 'Monthly signature programme is ambiguous';
    END IF;
    RETURN candidates[1];
END $body$;
'''

LINK = r'''
CREATE OR REPLACE FUNCTION "Learner".link_monthly_log_signature()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $body$
DECLARE selected_target bigint;
BEGIN
    IF TG_OP='UPDATE' AND OLD.monthly_target_id IS NOT NULL THEN
        IF (NEW.learner_id,NEW.report_month,NEW.monthly_target_id,NEW.programme_key,
            NEW.source_system,NEW.source_ref) IS DISTINCT FROM
           (OLD.learner_id,OLD.report_month,OLD.monthly_target_id,OLD.programme_key,
            OLD.source_system,OLD.source_ref) THEN
            RAISE EXCEPTION 'An existing monthly signature target cannot be reassigned';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.source_system='lms' AND NEW.source_ref LIKE 'lms-monthly:%' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(NEW.learner_id::text || ':' || NEW.report_month,0));
        selected_target := "Learner".monthly_signature_target(NEW.learner_id,NEW.report_month,NEW.programme_key);
        IF NEW.monthly_target_id IS NOT NULL AND NEW.monthly_target_id IS DISTINCT FROM selected_target THEN
            RAISE EXCEPTION 'Monthly signature target scope mismatch';
        END IF;
        NEW.monthly_target_id := selected_target;
    ELSE
        NEW.monthly_target_id := NULL;
    END IF;
    RETURN NEW;
END $body$;
'''

LINK_EXISTING = r'''
CREATE OR REPLACE FUNCTION "Learner".link_existing_monthly_signatures()
RETURNS trigger LANGUAGE plpgsql SET search_path TO pg_catalog AS $body$
DECLARE signature_row record; selected_target bigint; target_count integer;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.learner_id::text || ':' || NEW.report_month,0));
    SELECT count(*) INTO target_count FROM "Learner".learner_monthly_targets
      WHERE learner_id=NEW.learner_id AND report_month=NEW.report_month;
    FOR signature_row IN
        SELECT id,programme_key FROM "Learner".learner_monthly_signatures
        WHERE learner_id=NEW.learner_id AND report_month=NEW.report_month
          AND monthly_target_id IS NULL AND source_system='lms'
          AND source_ref LIKE 'lms-monthly:%' ORDER BY id FOR UPDATE
    LOOP
        IF signature_row.programme_key NOT LIKE 'lms:%:programme:%' AND target_count>1 THEN
            CONTINUE; -- Retain ambiguous historical signoffs for explicit review.
        END IF;
        selected_target := "Learner".monthly_signature_target(
            NEW.learner_id,NEW.report_month,signature_row.programme_key);
        IF selected_target=NEW.id THEN
            UPDATE "Learner".learner_monthly_signatures SET monthly_target_id=NEW.id
              WHERE id=signature_row.id AND monthly_target_id IS NULL;
        END IF;
    END LOOP;
    RETURN NEW;
END $body$;
'''

TRIGGER = '''CREATE OR REPLACE TRIGGER trg_link_monthly_log_signature
BEFORE INSERT OR UPDATE OF learner_id,report_month,source_system,source_ref,monthly_target_id,programme_key
ON "Learner".learner_monthly_signatures
FOR EACH ROW EXECUTE FUNCTION "Learner".link_monthly_log_signature()'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='30s'")
        cursor.execute('SELECT to_regclass(%s),to_regclass(%s)',
                       ['"Learner".learner_monthly_targets','"Learner".learner_monthly_signatures'])
        present = cursor.fetchone()
        if not any(present):
            return
        if not all(present):
            raise RuntimeError('Monthly targets and signatures must both exist.')
        for name, new_sql in (('link_monthly_log_signature',LINK),('link_existing_monthly_signatures',LINK_EXISTING)):
            cursor.execute('SELECT prosrc,prosecdef FROM pg_proc WHERE oid=to_regprocedure(%s)', [f'"Learner".{name}()'])
            existing = cursor.fetchone()
            if not existing or existing[1]:
                raise RuntimeError('Expected existing monthly signature trigger function is missing or privileged.')
            body = existing[0]
            if 'monthly_signature_target(' not in body and not (
                    'Multiple monthly targets found' in body and 'target_ids' in body
                    and 'learner_monthly_targets' in body and 'monthly_target_id' in body):
                raise RuntimeError('Unrecognized monthly signature function; preserve for review.')
        cursor.execute(RESOLVE)
        cursor.execute(LINK)
        cursor.execute(LINK_EXISTING)
        cursor.execute(TRIGGER)


class Migration(migrations.Migration):
    dependencies = [('learner_api','0039_progress_update_revisions')]
    # Restoring a learner/month-only resolver would break retained programme
    # history. Reversal requires a separately reviewed migration, not deletion.
    operations = [migrations.RunPython(install, hints={'learner_schema_migration':True})]
