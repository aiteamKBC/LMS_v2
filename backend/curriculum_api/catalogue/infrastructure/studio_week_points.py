"""Studio-only storage. Never modifies shared Points or canonical learning data."""
import json
import re
from django.db import connection, transaction
from django.utils import timezone
from curriculum_api.catalogue.api.web_week_points import RevisionConflict, validate_points

TABLE = 'curriculum.studio_week_points'


def release_module_configuration(module_id, *, db=connection):
    """Only called inside an already-authorized permanent module deletion transaction."""
    with db.cursor() as cursor:
        cursor.execute('SELECT to_regclass(%s)', [TABLE])
        if cursor.fetchone()[0] is None:
            return 0
        cursor.execute(f'DELETE FROM {TABLE} WHERE module_id=%s', [module_id])
        return cursor.rowcount


def read_configurations(week_ids, *, db=connection):
    if not week_ids:
        return {}
    with db.cursor() as cursor:
        cursor.execute(f'SELECT week_id,module_id,points_json,revision FROM {TABLE} WHERE week_id=ANY(%s)', [list(week_ids)])
        return {w: {'moduleId': m, 'points': json.loads(p) if isinstance(p, str) else p, 'revision': r}
                for w, m, p, r in cursor.fetchall()}


def active_components(module_id, week_id, *, db=connection):
    with db.cursor() as cursor:
        cursor.execute('''SELECT w.id FROM curriculum.weeks w JOIN curriculum.modules m
            ON m.module_catalogue_id=w.module_catalogue_id WHERE w.id=%s AND w.module_catalogue_id=%s
            AND lower(btrim(coalesce(w.status,''))) NOT IN ('inactive','archived')
            AND lower(btrim(coalesce(m.status,''))) NOT IN ('inactive','archived')''', [week_id,module_id])
        if not cursor.fetchone():
            raise ValueError('Choose an active saved week in this module.')
        cursor.execute('''SELECT id,title,type FROM curriculum.components WHERE week_id=%s AND module_catalogue_id=%s
            AND lower(btrim(coalesce(status,''))) NOT IN ('inactive','archived') ORDER BY display_order,id''', [week_id,module_id])
        return [{'id': cid, 'title': title, 'type': kind} for cid,title,kind in cursor.fetchall()]


def save_configuration(module_id, week_id, points, expected_revision, actor_id, *, db=connection):
    if type(expected_revision) is not int or not 0 <= expected_revision < 2147483647:
        raise ValueError('Invalid Studio Points revision.')
    if type(actor_id) is not int or actor_id <= 0:
        raise ValueError('An authorized editor identity is required.')
    with transaction.atomic(using=db.alias):
        # Same parent row lock used by curriculum structure edits, including first saves.
        with db.cursor() as cursor:
            cursor.execute('SELECT module_catalogue_id FROM curriculum.modules WHERE module_catalogue_id=%s FOR UPDATE', [module_id])
            if not cursor.fetchone():
                raise ValueError('Module not found.')
        components = active_components(module_id,week_id,db=db)
        points = validate_points(points,{c['id'] for c in components})
        if any(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}', p['id']) is None for p in points):
            raise ValueError('Point identifiers must start with a letter or number and contain only letters, numbers, dots, underscores, colons or hyphens.')
        current = read_configurations([week_id],db=db).get(week_id)
        if current and current['moduleId'] != module_id:
            raise RevisionConflict()
        if current and current['points'] == points and expected_revision <= current['revision']:
            # Lost-response retries and repeated saves do not create revisions/audit writes.
            return current['revision']
        if (current['revision'] if current else 0) != expected_revision:
            raise RevisionConflict()
        with db.cursor() as cursor:
            if current:
                cursor.execute(f'''UPDATE {TABLE} SET points_json=%s::jsonb,revision=revision+1,
                    updated_by=%s,updated_at=%s WHERE week_id=%s AND module_id=%s AND revision=%s RETURNING revision''',
                    [json.dumps(points),actor_id,timezone.now(),week_id,module_id,expected_revision])
            else:
                cursor.execute(f'''INSERT INTO {TABLE} (week_id,module_id,points_json,revision,updated_by,updated_at)
                    VALUES (%s,%s,%s::jsonb,1,%s,%s) ON CONFLICT (week_id) DO NOTHING RETURNING revision''',
                    [week_id,module_id,json.dumps(points),actor_id,timezone.now()])
            row = cursor.fetchone()
            if row is None:
                raise RevisionConflict()
            return row[0]
