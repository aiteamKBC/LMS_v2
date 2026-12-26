"""The separately stored formula reconstruction (provisional rows) and its canonical owner check."""
from django.db import DatabaseError
from old_otjh.previous_records.domain.record_tables import PROVISIONAL_ROWS
from old_otjh.previous_records.infrastructure.query_transport import source_query


def provisional_rows(learner, month):
    """Read the separately stored formula reconstruction for one month.

    This table is intentionally independent from the accepted journal rows.
    Older deployments may not have it yet, so a missing table behaves as an
    empty provisional layer rather than making the canonical report fail.
    """
    try:
        table_info = source_query('SELECT to_regclass(%s) AS table_name', [PROVISIONAL_ROWS])
        if not table_info or 'table_name' not in table_info[0] or not table_info[0].get('table_name'):
            return []
        owner = _provisional_owner(learner)
        return source_query(f'''SELECT source_ref, payload, provisional_fields,
                                       formula_rule, created_at
                                  FROM {PROVISIONAL_ROWS}
                                 WHERE learner_id=%s AND aptem_id=%s
                                   AND month=%s AND status='provisional'
                                 ORDER BY source_ref''',
                            [owner['id'], owner['aptem_id'], month])
    except DatabaseError:
        return []


def _provisional_owner(learner):
    """Resolve one canonical owner and verify any caller-supplied owner hint."""
    from old_otjh.service import ServiceError

    aptem_id = learner.get('aptem_id')
    if aptem_id is None:
        raise ServiceError('The consolidated learner identity needs review.',
                           'identity_review_required', 409)
    owners = source_query('''SELECT id, aptem_id
        FROM "Learner".learners WHERE aptem_id=%s''', [aptem_id])
    if len(owners) != 1:
        raise ServiceError('The consolidated learner identity needs review.',
                           'identity_review_required', 409)
    owner = owners[0]
    supplied = learner.get('_canonical_profile') or {}
    supplied_id = supplied.get('id') or learner.get('canonical_learner_id')
    supplied_aptem = supplied.get('aptem_id')
    if ((supplied_id is not None and str(supplied_id) != str(owner['id']))
            or (supplied_aptem is not None and str(supplied_aptem) != str(owner['aptem_id']))):
        raise ServiceError('The consolidated learner identity needs review.',
                           'identity_review_required', 409)
    return owner


def provisional_month_totals(learner):
    """Return only formula-derived deltas, avoiding double-counting journal rows."""
    try:
        table_info = source_query('SELECT to_regclass(%s) AS table_name', [PROVISIONAL_ROWS])
        if not table_info or 'table_name' not in table_info[0] or not table_info[0].get('table_name'):
            return {}
        owner = _provisional_owner(learner)
        rows = source_query(f'''SELECT month,
                coalesce(sum(NULLIF(payload->>'actual_hours','')::numeric)
                         FILTER (WHERE provisional_fields @> '["actual"]'::jsonb), 0) AS actual_hours,
                coalesce(sum(NULLIF(payload->>'planned_hours','')::numeric)
                         FILTER (WHERE provisional_fields @> '["planned"]'::jsonb), 0) AS planned_hours
            FROM {PROVISIONAL_ROWS}
           WHERE learner_id=%s AND aptem_id=%s AND status='provisional'
           GROUP BY month''', [owner['id'], owner['aptem_id']])
    except DatabaseError:
        return {}
    return {row['month']: {'actual_hours': float(row['actual_hours'] or 0),
                           'planned_hours': float(row['planned_hours'] or 0)} for row in rows}
