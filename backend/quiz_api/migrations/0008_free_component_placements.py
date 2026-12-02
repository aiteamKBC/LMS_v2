"""Add typed Free Course placements without changing existing IDs or history.

Existing JSON references remain readable. Only references to existing quiz and
component rows can be backfilled; unresolved historical references stay intact.
The new writer always records the FK placement and the compatibility JSON in
one transaction. Run only after reviewing the target database and deployment.
"""
from django.db import migrations


SQL = '''
CREATE TABLE curriculum.quiz_free_component_links (
    quiz_id bigint NOT NULL REFERENCES curriculum.quizzes(id) ON DELETE RESTRICT,
    component_id varchar(128) NOT NULL REFERENCES curriculum.free_programme_components(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    unlinked_at timestamptz,
    PRIMARY KEY (quiz_id, component_id)
);
CREATE UNIQUE INDEX quiz_free_component_active_uniq
    ON curriculum.quiz_free_component_links(component_id) WHERE unlinked_at IS NULL;
INSERT INTO curriculum.quiz_free_component_links(quiz_id,component_id,unlinked_at)
SELECT q.id,c.id,LEAST(c.deleted_at,w.deleted_at)
FROM curriculum.free_programme_components c
LEFT JOIN curriculum.free_course_weeks w ON w.id=c.free_module_id
JOIN curriculum.quizzes q ON q.id::text=c.settings_json->>'linkedQuizId';
'''


def install(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        raise RuntimeError('Quiz placements require PostgreSQL.')
    schema_editor.execute("SET LOCAL lock_timeout = '5s'")
    schema_editor.execute(SQL)


class Migration(migrations.Migration):
    dependencies = [('quiz_api', '0007_remove_quiz_defaults'),
                    ('curriculum_api', '0084_free_course_authoring_prerequisites')]
    # Application rollback retains the additive table and all placement history.
    operations = [migrations.RunPython(install)]
