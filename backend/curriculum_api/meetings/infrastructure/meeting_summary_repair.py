"""PostgreSQL data repair; caller owns the transaction and database selection.

Reads form metadata only. Writes are additive, never touch answers, signatures,
documents or meeting state, and keep signed/submitted snapshots frozen.
"""
from collections import Counter
import json

from ...meetings.domain.meeting_summary_fields import ensure_summary, inherit_summary, require_summary, summary_fields


ACTOR = 'meeting-summary-coverage-repair'


def native_definition(cursor, template_id):
    cursor.execute('''SELECT id,title,enabled,estimated_minutes,display_order
        FROM curriculum.review_sections WHERE review_id=%s AND deleted_at IS NULL ORDER BY display_order,id''', [template_id])
    sections = {row[0]: dict(zip(('id', 'title', 'enabled', 'estimatedMinutes', 'displayOrder'), row), fields=[])
                for row in cursor.fetchall()}
    cursor.execute('''SELECT id,title,field_type,required,display_order,configuration,section_id,parent_field_id,condition_value
        FROM curriculum.review_fields WHERE review_id=%s ORDER BY display_order,id''', [template_id])
    rows = cursor.fetchall()
    fields = {row[0]: dict(zip(('id', 'title', 'fieldType', 'required', 'displayOrder', 'configuration'), row[:6])) for row in rows}
    for row in rows:
        field = fields[row[0]]
        if row[6] not in sections:
            continue
        if row[7] in fields:
            branch = 'yesFields' if str(row[8]).lower() in ('true', 'yes', '1') else 'noFields'
            fields[row[7]].setdefault(branch, []).append(field)
        else:
            sections[row[6]]['fields'].append(field)
    return {'sections': list(sections.values())}


def repair(cursor, *, apply=False):
    report = Counter()
    # Match the locks used by migrated template administration.
    if apply:
        for family_lock in (1, 2, 3):
            cursor.execute('SELECT pg_advisory_xact_lock(%s,%s)', [190702013, family_lock])
    cursor.execute('''SELECT id,review_family,definition_json FROM "Coach".coach_migrated_review_template
        WHERE review_family IN ('MCM','PR','PR_SKILLS_RADAR') ORDER BY id''' + (' FOR UPDATE' if apply else ''))
    migrated = {}
    for template_id, family, definition in cursor.fetchall():
        updated, action = ensure_summary(definition, migrated=True)
        migrated[template_id] = updated
        report['migrated_templates_' + action] += 1
        if apply and action != 'unchanged':
            cursor.execute('''UPDATE "Coach".coach_migrated_review_template
                SET definition_json=%s::jsonb,updated_at=clock_timestamp() WHERE id=%s''', [json.dumps(updated), template_id])

    cursor.execute('''SELECT t.id FROM curriculum.review_templates t
        JOIN curriculum.review_types rt ON rt.id=t.review_type_id
        WHERE rt.code IN ('mcm','progress_review') AND t.deleted_at IS NULL ORDER BY t.id'''
        + (' FOR UPDATE OF t' if apply else ''))
    native = {}
    for (template_id,) in cursor.fetchall():
        previous = native_definition(cursor, template_id)
        updated, action = ensure_summary(previous)
        native[template_id] = updated
        report['native_templates_' + action] += 1
        if not apply or action == 'unchanged':
            continue
        field = require_summary(updated)
        if action == 'mapped-existing':
            cursor.execute('''UPDATE curriculum.review_fields SET configuration=%s::jsonb,updated_at=clock_timestamp()
                WHERE id=%s AND review_id=%s''', [json.dumps(field['configuration']), field['id'], template_id])
        else:
            section = summary_fields(updated)[0][0]
            cursor.execute('''INSERT INTO curriculum.review_sections
                (id,review_id,title,enabled,estimated_minutes,display_order,created_by,updated_by,created_at,updated_at)
                VALUES (%s,%s,%s,true,0,%s,%s,%s,clock_timestamp(),clock_timestamp())''',
                [section['id'], template_id, section['title'], section['displayOrder'], ACTOR, ACTOR])
            cursor.execute('''INSERT INTO curriculum.review_fields
                (id,review_id,section_id,title,field_type,required,display_order,configuration,created_at,updated_at)
                VALUES (%s,%s,%s,%s,'text_multiline',false,0,%s::jsonb,clock_timestamp(),clock_timestamp())''',
                [field['id'], template_id, section['id'], field['title'], json.dumps(field['configuration'])])
        cursor.execute('''UPDATE curriculum.review_templates SET updated_by=%s,updated_at=clock_timestamp(),
            field_count=(SELECT count(*) FROM curriculum.review_fields WHERE review_id=%s) WHERE id=%s''',
            [ACTOR, template_id, template_id])

    cursor.execute('''SELECT i.id,i.status,i.template_snapshot,i.migrated_template_id,
        EXISTS(SELECT 1 FROM "Coach".coach_migrated_review_signature s WHERE s.overlay_id=i.id),i.completed_at
        FROM "Coach".coach_imported_review_instance i
        JOIN "Coach".coach_migrated_review_template t ON t.id=i.migrated_template_id
        WHERE t.review_family IN ('MCM','PR','PR_SKILLS_RADAR') ORDER BY i.id'''
        + (' FOR UPDATE OF i' if apply else ''))
    for ident, status, snapshot, template_id, signed, completed in cursor.fetchall():
        updated, action = inherit_summary(snapshot, migrated[template_id], status=status,
                                          signed=signed or bool(completed), migrated=True)
        report['migrated_instances_' + action] += 1
        if apply and action not in ('unchanged', 'protected'):
            cursor.execute('''UPDATE "Coach".coach_imported_review_instance
                SET template_snapshot=%s::jsonb,updated_at=clock_timestamp() WHERE id=%s''', [json.dumps(updated), ident])

    cursor.execute('''SELECT i.id,i.status,i.definition_snapshot,i.review_template_id,
        EXISTS(SELECT 1 FROM curriculum.review_instance_signatures s WHERE s.review_instance_id=i.id AND s.signed_at IS NOT NULL),i.completed_at
        FROM curriculum.review_instances i JOIN curriculum.review_templates t ON t.id=i.review_template_id
        JOIN curriculum.review_types rt ON rt.id=t.review_type_id
        WHERE rt.code IN ('mcm','progress_review') AND t.deleted_at IS NULL ORDER BY i.id'''
        + (' FOR UPDATE OF i' if apply else ''))
    for ident, status, snapshot, template_id, signed, completed in cursor.fetchall():
        updated, action = inherit_summary(snapshot, native[template_id], status=status, signed=signed or bool(completed))
        report['native_instances_' + action] += 1
        if apply and action not in ('unchanged', 'protected'):
            cursor.execute('''UPDATE curriculum.review_instances SET definition_snapshot=%s::jsonb,
                updated_at=clock_timestamp(),updated_by=%s WHERE id=%s''', [json.dumps(updated), ACTOR, ident])
    return dict(sorted(report.items()))
