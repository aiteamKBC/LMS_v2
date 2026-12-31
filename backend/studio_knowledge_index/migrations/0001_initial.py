"""Derived Studio curriculum index. No canonical data/backfill/provider writes.

The SQL is frozen beside this migration for explicit owner review. pgvector must
already be installed by the database operator. Reversal removes derived data
only; no CASCADE can remove canonical or independently owned objects.
"""
from pathlib import Path
from django.db import migrations

SQL = Path(__file__).with_suffix('.sql').read_text(encoding='utf-8')
REVERSE = '''
DROP TABLE studio_knowledge.index_jobs;
DROP TABLE studio_knowledge.embeddings;
DROP TABLE studio_knowledge.embedding_profiles;
DROP FUNCTION studio_knowledge.immutable_profile();
DROP TABLE studio_knowledge.source_associations;
ALTER TABLE studio_knowledge.document_versions DROP CONSTRAINT version_extraction_fk;
DROP TABLE studio_knowledge.chunk_occurrences;
DROP TABLE studio_knowledge.chunk_texts;
DROP TABLE studio_knowledge.extractions;
DROP TABLE studio_knowledge.document_versions;
DROP TABLE studio_knowledge.documents;
DROP FUNCTION studio_knowledge.source_revision(text,text,text);
DROP SCHEMA studio_knowledge;
'''


def preflight(apps, schema_editor):
    """Validate the existing canonical contract; never provision or repair it."""
    connection = schema_editor.connection
    if connection.alias != 'default' or connection.vendor != 'postgresql':
        raise RuntimeError('Studio knowledge migrations require PostgreSQL on the default alias.')
    if connection.pg_version < 160000:
        raise RuntimeError('Studio knowledge migrations require PostgreSQL 16 or newer.')
    required = {
        'modules': {'module_catalogue_id', 'deleted_at', 'deleted_via_parent'},
        'weeks': {'id', 'module_catalogue_id', 'deleted_at', 'deleted_via_parent', 'title', 'summary', 'learning_outcomes'},
        'components': {'id', 'module_catalogue_id', 'week_id', 'type', 'title', 'deleted_at', 'deleted_via_parent', 'description', 'settings_json'},
        'web_week_points': {'week_id', 'module_id', 'points_json', 'revision'},
    }
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regnamespace('studio_knowledge'),to_regclass('django_migrations')")
        namespace, history_table = cursor.fetchone()
        if namespace is not None:
            raise RuntimeError('Studio knowledge schema already exists; stop and reconcile its ownership.')
        if history_table is not None:
            cursor.execute("SELECT 1 FROM django_migrations WHERE app='learner_api' AND name='0048_studio_knowledge'")
            if cursor.fetchone():
                raise RuntimeError('Retired draft 0048 is recorded; do not install a second schema owner.')
        cursor.execute("""SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname='vector'),
            to_regtype('vector'),to_regprocedure('sha256(bytea)'),to_regprocedure('gen_random_uuid()')""")
        extension, vector_type, hashing, uuid = cursor.fetchone()
        if not all((extension, vector_type, hashing, uuid)):
            raise RuntimeError('Existing pgvector and PostgreSQL hashing/UUID functions are required.')
        cursor.execute("""SELECT c.relname,a.attname FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid
            WHERE n.nspname='curriculum' AND c.relname=ANY(%s) AND c.relkind IN ('r','p')
              AND a.attnum>0 AND NOT a.attisdropped""", [list(required)])
        found = set(cursor.fetchall())
        missing = sorted(f'curriculum.{table}.{column}' for table, columns in required.items()
                         for column in columns if (table, column) not in found)
        if missing:
            raise RuntimeError('Missing canonical prerequisite columns: ' + ', '.join(missing))
        cursor.execute("""SELECT c.relname,array_agg(a.attname::text ORDER BY key.ordinality)
            FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace
            CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS key(attnum,ordinality)
            JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=key.attnum
            WHERE n.nspname='curriculum' AND c.relname IN ('modules','weeks','components')
              AND i.indisunique AND i.indisvalid AND i.indisready AND i.indimmediate
              AND i.indpred IS NULL AND i.indexprs IS NULL AND key.ordinality<=i.indnkeyatts
            GROUP BY c.relname,i.indexrelid""")
        unique_keys = {(table, frozenset(columns)) for table, columns in cursor.fetchall()}
        required_keys = {
            'modules': ('module_catalogue_id',),
            'weeks': ('id', 'module_catalogue_id'),
            'components': ('id',),
        }
        missing_keys = [f'{table}({",".join(columns)})' for table, columns in required_keys.items()
                        if (table, frozenset(columns)) not in unique_keys]
        if missing_keys:
            raise RuntimeError('Missing canonical prerequisite unique keys: ' + ', '.join(missing_keys))
    # No canonical repair occurs here. The owner must separately approve any
    # missing prerequisite before this derived-only migration can proceed.


class Migration(migrations.Migration):
    # Depend on the existing main learner baseline and the Point table owner.
    # Studio does not install dev's unrelated learner-plan or Coach migrations.
    dependencies = [
        ('learner_api', '0029_assignment_booking_exemptions'),
        ('curriculum_api', '0082_web_week_points'),
    ]
    operations = [
        migrations.RunPython(preflight, migrations.RunPython.noop),
        migrations.RunSQL(SQL, REVERSE),
    ]
