"""Keep catalogue FKs while allowing the two existing structured MCM answer keys."""
from django.db import migrations


SQL = r'''
SET LOCAL lock_timeout='5s';
LOCK TABLE curriculum.review_instance_answers IN ACCESS EXCLUSIVE MODE;
ALTER TABLE curriculum.review_instance_answers
    ADD COLUMN catalogue_field_id varchar(128) GENERATED ALWAYS AS (
        CASE WHEN field_id IN ('__mcm_agreed_targets_v1__','__mcm_previous_target_outcomes_v1__')
             THEN NULL ELSE field_id END) STORED;
ALTER TABLE curriculum.review_instance_answers
    ADD CONSTRAINT review_answer_catalogue_field_fk FOREIGN KEY (catalogue_field_id)
        REFERENCES curriculum.review_fields(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
    ADD CONSTRAINT review_answer_catalogue_template_fk FOREIGN KEY (catalogue_field_id,review_template_id)
        REFERENCES curriculum.review_fields(id,review_id) ON UPDATE RESTRICT ON DELETE RESTRICT;
DO $migration$
DECLARE item record;
BEGIN
    -- Replace only the two field references. Instance/template ownership FKs stay intact.
    FOR item IN SELECT c.conname FROM pg_constraint c
        WHERE c.conrelid='curriculum.review_instance_answers'::regclass
          AND c.confrelid='curriculum.review_fields'::regclass AND c.contype='f'
          AND c.conkey @> ARRAY[(SELECT attnum FROM pg_attribute
              WHERE attrelid=c.conrelid AND attname='field_id')]::smallint[]
    LOOP
        EXECUTE format('ALTER TABLE curriculum.review_instance_answers DROP CONSTRAINT %I',item.conname);
    END LOOP;
END $migration$;
CREATE FUNCTION curriculum.guard_reserved_review_answer() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $function$
DECLARE snapshot jsonb; template_type text; mcm_type text;
BEGIN
    IF NEW.field_id NOT IN ('__mcm_agreed_targets_v1__','__mcm_previous_target_outcomes_v1__') THEN
        RETURN NEW;
    END IF;
    SELECT i.definition_snapshot,t.review_type_id INTO snapshot,template_type
      FROM curriculum.review_instances i JOIN curriculum.review_templates t ON t.id=i.review_template_id
      WHERE i.id=NEW.review_instance_id FOR KEY SHARE OF i,t;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Reserved answer requires an existing review instance' USING ERRCODE='23503';
    END IF;
    IF nullif(snapshot->>'reviewTypeCode','') IS NOT NULL THEN
        IF snapshot->>'reviewTypeCode'='mcm' THEN RETURN NEW; END IF;
    ELSE
        SELECT id INTO mcm_type FROM curriculum.review_types WHERE code='mcm';
        IF mcm_type IS NOT NULL AND coalesce(nullif(snapshot->>'reviewTypeId',''),template_type)=mcm_type THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'Reserved target answers require a native MCM' USING ERRCODE='23514';
END $function$;
CREATE TRIGGER review_answer_reserved_type_guard BEFORE INSERT OR UPDATE OF field_id,review_instance_id
    ON curriculum.review_instance_answers FOR EACH ROW EXECUTE FUNCTION curriculum.guard_reserved_review_answer();
'''


def forward(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Reserved review answer constraints require PostgreSQL.')
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    atomic = True
    # This repair can run on normalized Dev without applying the independent
    # Studio/calendar retirement migrations. 0106 joins the migration heads.
    dependencies = [('curriculum_api', '0102_coach_workspace_identity')]
    # Irreversible once original structured answers have been restored: reversing
    # the field FKs would require deleting those answers, which is not allowed.
    operations = [migrations.RunPython(forward)]
