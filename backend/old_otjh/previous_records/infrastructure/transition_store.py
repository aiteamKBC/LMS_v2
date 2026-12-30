"""Transition records: source months, the transition row, signatures, finalizations, pending revisions, events and completion."""
import json

from django.db import connections
from old_otjh.previous_records.domain.record_tables import (
    CUTOFF,
    DB,
    EVENTS,
    FINALIZATIONS,
    ROWS,
    SIGNOFFS,
    TRANSITIONS,
    VERSION,
    programme_key,
)
from old_otjh.previous_records.infrastructure.query_transport import (
    _query_alias,
    query,
    source_query,
)


def source_months(aptem_id):
    return source_query(f'''SELECT month, count(*) AS row_count,
        coalesce(sum(planned_hours),0) AS planned_hours,
        coalesce(sum(actual_hours) FILTER (WHERE accepted),0) AS actual_hours,
        coalesce(sum(actual_hours) FILTER (WHERE NOT accepted),0) AS not_accepted_hours
        , coalesce(sum(actual_hours),0) AS total_actual_hours
        FROM {ROWS} WHERE aptem_id=%s AND deleted_at IS NULL
        AND month ~ '^[0-9]{{4}}-(0[1-9]|1[0-2])$' AND month<=%s
        GROUP BY month ORDER BY month''', [aptem_id, CUTOFF])


def transition(learner_id, lock=False):
    rows = query(f'SELECT * FROM {TRANSITIONS} WHERE learner_id=%s'
                 + (' FOR UPDATE' if lock else ''), [learner_id])
    return rows[0] if rows else None


def create_transition(learner, months):
    query(f'''INSERT INTO {TRANSITIONS} (learner_id, aptem_id, required_months)
        VALUES (%s,%s,%s::jsonb) ON CONFLICT (learner_id) DO NOTHING''',
          [learner['id'], learner['aptem_id'], json.dumps(months)])
    return transition(learner['id'], lock=True)


def signatures(learner):
    return query(f'''SELECT id, report_month, signer_role, signer_name,
        signed_at, snapshot_hash, signature_source_document_id AS file_id
        FROM {SIGNOFFS} WHERE learner_id=%s AND programme_key=%s
        AND audit_version=%s AND review_confirmed IS TRUE
        AND coalesce(signature_data,'')<>'' ''',
        [str(learner['aptem_id']), programme_key(learner), VERSION])


def finalizations(aptem_id):
    from learner_api.canonical_learning import profile_by_aptem
    with connections[_query_alias.get() or DB].cursor() as cursor:
        owner = profile_by_aptem(aptem_id, cursor=cursor)
    return query(f'''SELECT DISTINCT ON (report_month)
        id, report_month, event_type, snapshot_hash, row_count, created_at
        FROM {FINALIZATIONS} WHERE learner_id=%s AND report_month<=%s
        ORDER BY report_month, id DESC''', [owner['id'], CUTOFF])


def pending_revisions(aptem_id):
    from learner_api.canonical_learning import profile_by_aptem
    with connections[_query_alias.get() or DB].cursor() as cursor:
        owner = profile_by_aptem(aptem_id, cursor=cursor)
    return query('''SELECT selected_month AS month, count(*) AS count
        FROM "Learner".manual_activity_hours_revision r
        JOIN "Learner".learner_journal_rows j ON j.id=r.row_id AND j.learner_id=r.learner_id
        WHERE r.learner_id=%s AND r.status='pending' AND j.deleted_at IS NULL
        GROUP BY selected_month''', [owner['id']])


def event(transition_id, month, kind, account, actor_role, metadata=None):
    query(f'''INSERT INTO {EVENTS} (transition_id, report_month, event_type,
        actor_id, actor_role, metadata) VALUES (%s,%s,%s,%s,%s,%s::jsonb)''',
        [transition_id, month, kind, account.id, actor_role, json.dumps(metadata or {}, default=str)])


def set_completed(transition_id, complete):
    rows = query(f'''UPDATE {TRANSITIONS} SET completed_at=
        CASE WHEN %s THEN coalesce(completed_at,now()) ELSE NULL END,
        updated_at=now() WHERE id=%s RETURNING completed_at''', [complete, transition_id])
    return rows[0]['completed_at'] if rows else None
