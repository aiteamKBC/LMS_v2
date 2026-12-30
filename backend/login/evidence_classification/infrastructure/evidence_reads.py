"""Reads of the classification output: the audit connection, exclusion and manual-selection sources, the latest completed run, learners, report forms and authorised documents.

Moved from login/admin_evidence.py unchanged.
"""
from django.db import connections
from learner_api.aptem_identity import ADMIN_EVIDENCE_IDENTITY_CTES, CURRENT_APTEM_IDENTITY_CTE
from login.evidence_classification.domain.classification_rules import (
    EVALUATIONS,
    EVIDENCE_ITEMS,
    TEST_LEARNER_ID,
)


def _exclusions_available():
    return _manual_available()


def _exclusion_source():
    if not _exclusions_available():
        return 'SELECT NULL::bigint AS run_id, NULL::bigint AS learner_id, NULL::bigint AS component_id, NULL::bigint AS evidence_id WHERE false'
    return f'SELECT run_id, learner_id, component_id, evidence_id FROM {EVALUATIONS} WHERE manual_selected = false'


def _manual_available():
    return bool(_rows('''SELECT EXISTS (SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'fetching_evidence' AND table_name = 'assignment_classification_evaluations'
          AND column_name = 'manual_selected' AND data_type = 'boolean') AS available''')[0]['available'])


def _manual_source():
    # Keep existing read screens usable until the owner installs the table.
    if not _manual_available():
        return 'SELECT NULL::bigint AS run_id, NULL::bigint AS learner_id, NULL::bigint AS component_id, NULL::bigint AS evidence_id, NULL::int AS rank WHERE false'
    return f'''SELECT m.run_id, m.learner_id, m.component_id, m.evidence_id,
            coalesce((SELECT max(r.rank) FROM fetching_evidence.assignment_classification_results r
                WHERE r.run_id = m.run_id AND r.learner_id = m.learner_id), 0)
            + row_number() OVER (PARTITION BY m.run_id, m.learner_id ORDER BY m.id) AS rank
        FROM {EVALUATIONS} m
        WHERE m.manual_selected = true AND NOT EXISTS (
            SELECT 1 FROM fetching_evidence.assignment_classification_results r
            WHERE r.run_id = m.run_id AND r.learner_id = m.learner_id
              AND r.component_id = m.component_id
              AND NOT EXISTS (SELECT 1 FROM ({_exclusion_source()}) x
                  WHERE x.run_id = r.run_id AND x.learner_id = r.learner_id AND x.evidence_id = r.evidence_id)
        )'''


def _audit_alias():
    return "audit" if "audit" in connections.databases else "enrolment"


def _rows(sql, params=None):
    with connections[_audit_alias()].cursor() as cursor:
        cursor.execute(sql, params or [])
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


LATEST_COMPLETED_RUN = """
    SELECT r.*
    FROM fetching_evidence.assignment_classification_runs r
    WHERE r.learner_id = a.aptem_id AND r.status = 'completed'
    ORDER BY (r.source_fingerprint IS NOT NULL) DESC,
             r.completed_at DESC NULLS LAST,
             r.id DESC
    LIMIT 1
"""


def _programme_options():
    rows = _rows(f'''WITH {CURRENT_APTEM_IDENTITY_CTE}
        SELECT DISTINCT coalesce(nullif(btrim(a.programme_name), ''),
        nullif(btrim(a.group_name), ''), 'Unknown programme') AS programme
        FROM current_aptem_identity a
        WHERE lower(btrim(coalesce(a.programme_status, ''))) IN ('active', 'delivery')
          AND a.aptem_id <> %s
        ORDER BY programme''', [TEST_LEARNER_ID])
    return [row['programme'] for row in rows]


def _learner_and_run(learner_id):
    rows = _rows(
        f"""
        WITH {ADMIN_EVIDENCE_IDENTITY_CTES}
        SELECT a.aptem_id AS learner_id,
               coalesce(nullif(btrim(a.full_name), ''), 'Learner ' || a.aptem_id::text) AS full_name,
               coalesce(nullif(btrim(a.programme_name), ''),
                        nullif(btrim(a.group_name), ''), 'Unknown programme') AS programme,
               run.id AS run_id, run.assignments_selected,
               run.portfolio_readiness, run.selection_status,
               run.portfolio_summary, run.completed_at
               , source.assignment_slots, source.assignment_files,
               source.accepted_assignment_files, source.referred_assignment_files
        FROM admin_evidence_identity a
        LEFT JOIN LATERAL ({LATEST_COMPLETED_RUN}) run ON true
        LEFT JOIN LATERAL (
            SELECT count(DISTINCT e.component_id) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                   ) AS assignment_slots,
                   count(*) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                         AND e.file_blob IS NOT NULL
                   ) AS assignment_files,
                   count(*) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                         AND e.file_blob IS NOT NULL
                         AND lower(coalesce(e.evidence_status, '')) = 'accepted'
                   ) AS accepted_assignment_files,
                   count(*) FILTER (
                       WHERE lower(coalesce(e.component_name, '')) LIKE '%%assignment%%'
                         AND e.file_blob IS NOT NULL
                         AND lower(coalesce(e.evidence_status, '')) = 'referred'
                   ) AS referred_assignment_files
            FROM fetching_evidence.evidence_items e
            WHERE e.learner_id = a.aptem_id
        ) source ON run.id IS NULL
        WHERE a.aptem_id = %s
          AND a.aptem_id <> %s
        LIMIT 1
        """,
        [learner_id, TEST_LEARNER_ID],
    )
    return rows[0] if rows else None


def _report_form_row(learner_id, evidence_id):
    rows = _rows(
        f"""
        WITH {ADMIN_EVIDENCE_IDENTITY_CTES}
        SELECT run.id AS run_id, e.evidence_id, e.learner_id, e.full_name,
               e.program_name, e.evidence_name, e.evidence_status, e.spent_time,
               e.completed_date, e.report_blob,
               coalesce(nullif(e.component_name, ''), nullif(v.component_name, '')) AS activity_name
        FROM admin_evidence_identity a
        JOIN LATERAL ({LATEST_COMPLETED_RUN}) run ON true
        JOIN {EVALUATIONS} v
          ON v.run_id = run.id AND v.learner_id = run.learner_id
        JOIN {EVIDENCE_ITEMS} e
          ON e.evidence_id = v.evidence_id AND e.learner_id = v.learner_id
        WHERE a.aptem_id = %s AND a.aptem_id <> %s
          AND e.evidence_id = %s
        LIMIT 1
        """,
        [learner_id, TEST_LEARNER_ID, evidence_id],
    )
    return rows[0] if rows else None


def _authorised_document(learner_id, evidence_id):
    """Authoritative blob row, reachable only through the latest valid run."""
    rows = _rows(
        f"""
        WITH {ADMIN_EVIDENCE_IDENTITY_CTES}
        SELECT e.evidence_id, e.evidence_name, e.file_blob, e.report_blob
        FROM admin_evidence_identity a
        JOIN LATERAL ({LATEST_COMPLETED_RUN}) run ON true
        JOIN fetching_evidence.assignment_classification_evaluations v
          ON v.run_id = run.id AND v.learner_id = run.learner_id
        JOIN fetching_evidence.evidence_items e
          ON e.evidence_id = v.evidence_id AND e.learner_id = v.learner_id
        WHERE a.aptem_id = %s AND a.aptem_id <> %s
          AND e.evidence_id = %s
        LIMIT 1
        """,
        [learner_id, TEST_LEARNER_ID, evidence_id],
    )
    return rows[0] if rows else None
