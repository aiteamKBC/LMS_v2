"""Allow conditional links without changing existing questions or answers."""
from django.db import migrations


SQL = '''
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$ DECLARE constraint_row record;
BEGIN
  FOR constraint_row IN
    SELECT conname FROM pg_constraint
    WHERE conrelid = '"Feedback".feedback_questions'::regclass AND contype = 'c'
      AND conkey = ARRAY[(SELECT attnum FROM pg_attribute
        WHERE attrelid = '"Feedback".feedback_questions'::regclass
          AND attname = 'question_type')]::smallint[]
  LOOP
    EXECUTE format('ALTER TABLE "Feedback".feedback_questions DROP CONSTRAINT %I', constraint_row.conname);
  END LOOP;
  ALTER TABLE "Feedback".feedback_questions ADD CONSTRAINT feedback_question_type_check
    CHECK (question_type IN ('short_text','long_text','yes_no','yes_no_link','single_choice',
      'multiple_choice','dropdown','rating','likert','number','date','name','email','photo_upload'));
END $$;
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor == 'sqlite':
        return  # The isolated runner creates the unmanaged table explicitly.
    if schema_editor.connection.vendor != 'postgresql' or schema_editor.connection.alias != 'default':
        raise RuntimeError('Feedback question types require the canonical PostgreSQL default database.')
    schema_editor.execute(SQL, params=None)


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0018_attendee_email_settings')]
    operations = [migrations.RunPython(install, migrations.RunPython.noop)]
