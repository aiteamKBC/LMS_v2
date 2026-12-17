"""Saved occurrence discovery for native, shared and explicitly replaced meetings."""
from curriculum_api.session_results import read
from learner_api.replaced_teams_attendance import REPLACED_ATTENDANCE_LATERAL_SQL


def review_targets(*, module_ids=None, series_id=None, since=None, page=None):
    if module_ids is not None and not module_ids:
        return []
    params = []
    scope = ''
    if module_ids is not None:
        scope = ' AND m.module_catalogue_id=ANY(%s)'
        params.append(list(module_ids))
    filters = ''
    if series_id:
        filters += ' AND source_o.live_session_id=%s'
        params.append(series_id)
    if since is not None:
        filters += " AND source_o.scheduled_end>=(%s::timestamptz AT TIME ZONE 'UTC')"
        params.append(since)
    pagination = ''
    if page is not None:
        pagination = ' LIMIT 11 OFFSET %s'
        params.append((page - 1) * 10)
    return read('''WITH RECURSIVE scope AS (
        SELECT m.module_catalogue_id,m.teams_shared_source_module_id
        FROM curriculum.modules m WHERE m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)''' + scope + '''
    ), shared AS (
        SELECT module_catalogue_id AS target_id,module_catalogue_id AS source_id,
            teams_shared_source_module_id AS next_id,ARRAY[module_catalogue_id]::text[] AS path,1 AS depth FROM scope
        UNION ALL
        SELECT shared.target_id,m.module_catalogue_id,m.teams_shared_source_module_id,
            shared.path || m.module_catalogue_id,shared.depth+1
        FROM shared JOIN curriculum.modules m ON m.module_catalogue_id=shared.next_id
        WHERE shared.depth<5 AND NOT m.module_catalogue_id=ANY(shared.path)
          AND m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)
    ), mapped AS (
        SELECT shared.target_id,coalesce(replaced_attendance.occurrence_id,o.id) AS occurrence_id
        FROM shared JOIN curriculum.live_sessions s ON s.module_catalogue_id=shared.source_id
        JOIN curriculum.live_session_occurrences o ON o.live_session_id=s.id
        ''' + REPLACED_ATTENDANCE_LATERAL_SQL + '''
        WHERE lower(btrim(s.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
          AND lower(btrim(o.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
    )
        SELECT DISTINCT source_o.live_session_id AS "seriesId",source_o.session_number AS "sessionNumber",
            mapped.target_id AS "moduleId",source_o.scheduled_start
        FROM mapped JOIN curriculum.live_session_occurrences source_o ON source_o.id=mapped.occurrence_id
        JOIN curriculum.live_sessions source_s ON source_s.id=source_o.live_session_id
        WHERE source_o.attendance_report_id IS NOT NULL
          AND source_o.scheduled_end <= (now() AT TIME ZONE 'UTC')
          AND lower(btrim(source_o.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
          AND lower(btrim(source_s.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
        ''' + filters + ''' ORDER BY source_o.scheduled_start DESC,source_o.live_session_id,source_o.session_number,mapped.target_id''' + pagination, params)
