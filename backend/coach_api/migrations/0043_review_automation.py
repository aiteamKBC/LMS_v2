"""Independent activation of review notifications and learner mail."""
from django.db import migrations


DDL = """
SET LOCAL lock_timeout='4s';
SET LOCAL statement_timeout='20s';
DO $$ BEGIN
 IF to_regclass('"Coach".review_automation') IS NOT NULL AND
    obj_description(to_regclass('"Coach".review_automation'),'pg_class')
      IS DISTINCT FROM 'Coach review automation v1' THEN
    RAISE EXCEPTION 'Unrecognised review automation';
 END IF;
END; $$;

CREATE TABLE IF NOT EXISTS "Coach".review_automation (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 origin text NOT NULL DEFAULT '',
 graph_on boolean NOT NULL DEFAULT false,
 next_scan timestamptz NOT NULL DEFAULT now(),
 mail_from timestamptz,
 activated_at timestamptz,
 next_mail timestamptz NOT NULL DEFAULT now(),
 last_mail timestamptz,
 next_discovery timestamptz NOT NULL DEFAULT now(),
 discovery_before bigint
);
COMMENT ON TABLE "Coach".review_automation IS 'Coach review automation v1';
INSERT INTO "Coach".review_automation(singleton) VALUES (true) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS "Coach".review_watch (
 binding varchar(128) PRIMARY KEY,
 next_check timestamptz NOT NULL,
 last_status text NOT NULL
);
CREATE TABLE IF NOT EXISTS "Coach".review_events (
 event_key varchar(64) PRIMARY KEY,
 binding varchar(128) NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 finished_at timestamptz,
 outcome text NOT NULL DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS review_events_waiting ON "Coach".review_events(created_at)
 WHERE finished_at IS NULL;
REVOKE ALL ON "Coach".review_automation, "Coach".review_watch, "Coach".review_events FROM PUBLIC;
"""


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Default PostgreSQL database required')
    schema_editor.execute(DDL, params=None)


class Migration(migrations.Migration):
    dependencies = [('coach_api', '0042_personal_support_pending_previous_slot'),
                    ('engagement_api', '0025_lecture_events')]
    operations = [migrations.RunPython(install)]
