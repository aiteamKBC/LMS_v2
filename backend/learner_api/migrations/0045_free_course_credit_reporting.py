"""Original monthly attribution for audited historical credits; no seed/backfill."""
from django.db import migrations


SQL = r'''
ALTER TABLE "Learner".free_course_credits ADD COLUMN reporting_allocations jsonb;
CREATE FUNCTION "Learner".free_credit_allocations_valid(parts jsonb, seconds bigint)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $body$
DECLARE part jsonb; months text[] := ARRAY[]::text[]; total numeric := 0; month text;
BEGIN
 IF parts IS NULL THEN RETURN true; END IF;
 IF seconds IS NULL OR jsonb_typeof(parts)<>'array' OR jsonb_array_length(parts)=0 THEN RETURN false; END IF;
 FOR part IN SELECT value FROM jsonb_array_elements(parts) LOOP
  IF jsonb_typeof(part)<>'object' OR NOT (part ?& ARRAY['month','seconds'])
     OR part-ARRAY['month','seconds']<>'{}'::jsonb THEN RETURN false; END IF;
  month := part->>'month';
  IF jsonb_typeof(part->'month')<>'string' OR month !~ '^[0-9]{4}-(0[1-9]|1[0-2])$'
     OR left(month,4)='0000' OR month=ANY(months) OR jsonb_typeof(part->'seconds')<>'number'
     OR (part->>'seconds') !~ '^[0-9]+$' THEN RETURN false; END IF;
  IF (part->>'seconds')::numeric>9223372036854775807 THEN RETURN false; END IF;
  months := array_append(months,month); total := total+(part->>'seconds')::numeric;
 END LOOP;
 RETURN total=seconds;
END $body$;
ALTER TABLE "Learner".free_course_credits ADD CONSTRAINT free_credit_exact_months
 CHECK ("Learner".free_credit_allocations_valid(reporting_allocations,actual_seconds));
CREATE FUNCTION "Learner".free_credit_historical_month_guard() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
 IF NEW.acceptance_status='accepted' AND NEW.reporting_allocations IS NULL AND EXISTS (
   SELECT 1 FROM curriculum.free_course_credit_policy_versions p WHERE p.id=NEW.policy_version_id
    AND p.approval_ref='OTJ-FC-HISTORICAL-20261212-01') THEN
  RAISE EXCEPTION 'Approved historical credit requires original monthly attribution';
 END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER free_credit_historical_months BEFORE INSERT OR UPDATE ON "Learner".free_course_credits
 FOR EACH ROW EXECUTE FUNCTION "Learner".free_credit_historical_month_guard();
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Free Course credit reporting requires PostgreSQL')
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0044_free_course_credits')]
    operations = [migrations.RunPython(install, hints={'learner_schema_migration': True})]
