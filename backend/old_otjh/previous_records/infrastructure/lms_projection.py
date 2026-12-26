"""Read-only projection of marked LMS activities missing from the historical journal."""
from old_otjh.previous_records.domain.record_tables import CUTOFF, ROWS
from old_otjh.previous_records.domain.row_values import _lms_marked_where, _lms_row_id, ksb_codes
from old_otjh.previous_records.infrastructure.query_transport import source_query


def lms_activity_rows(learner, month, existing_rows=None):
    """Project marked LMS activities missing from the historical journal.

    The migration is intentionally read-only.  Manual rows remain the source
    of truth when an activity is already present; only the missing LMS result
    is projected.  An approved ``activity_actual_hours`` value wins, followed
    by the LMS ``mapped_hours`` value.  Missing mappings are exposed as
    ``actual_pending`` instead of deriving a duration from a configured length.
    """
    if not learner.get('lms_id'):
        return []
    existing_rows = existing_rows or []
    existing = {(row.get('activity_id'), row.get('group_id'))
                for row in existing_rows if row.get('activity_id') is not None}
    from audit_api.last_audit_ledger_views import _duration_min_sql
    activity_rows = source_query(f'''SELECT r.group_id, r.activity_id, r.status,
            r.video_started, r.video_completed, r.reading_viewed,
            r.quiz_attempted, r.quiz_passed, r.quiz_score,
            r.quiz_maximum_score, r.quiz_attempt_number, r.mapped_hours,
            ph.planned_hours AS mapped_planned_hours,
            ah.actual_hours AS mapped_actual_hours,
            ah.reporting_method, ah.timestamp_label, ah.start_time, ah.end_time,
            a.activity_type, a.title, a.activity_date,
            a.raw #> '{{live_lms_component,ksbs}}' AS component_ksbs,
            g.group_name, {_duration_min_sql('a')} AS duration_minutes
        FROM "Last_audit".activity_results r
        JOIN "Last_audit".activities a ON a.activity_id=r.activity_id
        LEFT JOIN "Last_audit".groups g ON g.group_id=r.group_id
        LEFT JOIN "Last_audit".activity_planned_hours ph
          ON ph.learner_id=r.learner_id AND ph.ref=r.activity_id::text
        LEFT JOIN "Last_audit".activity_actual_hours ah
          ON ah.learner_id=r.learner_id AND ah.ref=r.activity_id::text
        WHERE r.learner_id=%s
          AND to_char(a.activity_date, 'YYYY-MM')=%s
          AND {_lms_marked_where('r')}
        ORDER BY a.activity_date, r.group_id, r.activity_id''',
        [learner['lms_id'], month])
    result = []
    for source in activity_rows:
        key = (source.get('activity_id'), source.get('group_id'))
        if key in existing:
            continue
        actual = source.get('mapped_actual_hours')
        if actual is None:
            actual = source.get('mapped_hours')
        actual_pending = actual is None
        category = str(source.get('activity_type') or 'activity').strip().lower()
        source_ref = f"la:{source.get('group_id')}:{source.get('activity_id')}"
        result.append({
            'id': _lms_row_id(learner['lms_id'], source.get('group_id'), source.get('activity_id')),
            'month': month,
            'category': category,
            'source_ref': source_ref,
            'group_id': source.get('group_id'),
            'activity_id': source.get('activity_id'),
            'title': source.get('title') or f"LMS activity {source.get('activity_id')}",
            'activity_date': source.get('activity_date'),
            'activity_time': None,
            'planned_hours': float(source.get('mapped_planned_hours') or 0),
            'actual_hours': float(actual or 0),
            'actual_pending': actual_pending,
            'timestamp_label': source.get('timestamp_label'),
            'completion_note': ('Recorded on LMS. Actual hours pending mapping.'
                                if actual_pending else 'Recorded on LMS.'),
            'accepted': True,
            'updated_at': None,
            'group_name': source.get('group_name'),
            'duration_minutes': source.get('duration_minutes'),
            'component_name': None,
            # Keep an explicit source mapping when one exists.  The demo
            # overlay may fill an empty mapping for presentation only.
            'component_ksbs': source.get('component_ksbs'),
            'ksb_codes': ksb_codes(source.get('component_ksbs')),
            'documents': [],
            'results': [{
                'activity_id': source.get('activity_id'),
                'group_id': source.get('group_id'),
                'status': source.get('status'),
                'video_started': source.get('video_started'),
                'video_completed': source.get('video_completed'),
                'reading_viewed': source.get('reading_viewed'),
                'quiz_attempted': source.get('quiz_attempted'),
                'quiz_passed': source.get('quiz_passed'),
                'quiz_score': source.get('quiz_score'),
                'quiz_maximum_score': source.get('quiz_maximum_score'),
                'quiz_attempt_number': source.get('quiz_attempt_number'),
                'mapped_hours': actual,
                'updated_at': None,
            }],
        })
    return result


def lms_activity_month_totals(learner):
    """Return counts and mapped actuals for projected LMS rows by month."""
    if not learner.get('lms_id'):
        return {}
    rows = source_query(f'''SELECT to_char(a.activity_date, 'YYYY-MM') AS month,
            count(*) AS row_count,
            coalesce(sum(coalesce(ah.actual_hours, r.mapped_hours))
                     FILTER (WHERE coalesce(ah.actual_hours, r.mapped_hours) IS NOT NULL), 0) AS actual_hours
        FROM "Last_audit".activity_results r
        JOIN "Last_audit".activities a ON a.activity_id=r.activity_id
        LEFT JOIN "Last_audit".activity_actual_hours ah
          ON ah.learner_id=r.learner_id AND ah.ref=r.activity_id::text
        WHERE r.learner_id=%s AND a.activity_date IS NOT NULL
          AND a.activity_date <= %s::date
          AND {_lms_marked_where('r')}
          AND NOT EXISTS (
            SELECT 1 FROM {ROWS} existing
            WHERE existing.aptem_id=%s AND existing.month=to_char(a.activity_date, 'YYYY-MM')
              AND existing.activity_id=r.activity_id
              AND coalesce(existing.group_id, -1)=coalesce(r.group_id, -1)
              AND existing.deleted_at IS NULL
          )
        GROUP BY to_char(a.activity_date, 'YYYY-MM')''',
        [learner['lms_id'], f'{CUTOFF}-31', learner['aptem_id']])
    return {row['month']: {'row_count': int(row['row_count'] or 0),
                           'actual_hours': float(row['actual_hours'] or 0)} for row in rows}
