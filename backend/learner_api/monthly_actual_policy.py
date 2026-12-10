"""Eligibility shared by the canonical refresh worker and scoped remediation."""


def eligible(alias='t'):
    # Fixed application aliases only; no user input is interpolated.
    if alias not in ('t', 'chosen'):
        raise ValueError('Unknown target alias')
    return f'''{alias}.month_status='open'
        AND NOT EXISTS (SELECT 1 FROM "Learner".learner_monthly_signatures s
            WHERE s.learner_id={alias}.learner_id
              AND s.report_month={alias}.report_month)
        AND NOT EXISTS (SELECT 1
            FROM "Learner".learners learner
            JOIN "Learner".monthly_audit_signoffs s
              ON s.learner_id::text=learner.aptem_id::text
            WHERE learner.id={alias}.learner_id
              AND s.report_month={alias}.report_month)
        AND NOT EXISTS (SELECT 1
            FROM "Learner".learners learner
            JOIN "Audit".monthly_audit_signoffs s
              ON s.learner_id::text=learner.aptem_id::text
            WHERE learner.id={alias}.learner_id
              AND s.report_month={alias}.report_month)
        AND (SELECT e.event_type FROM "Learner".manual_month_finalization_events e
             WHERE e.learner_id={alias}.learner_id AND e.report_month={alias}.report_month
             ORDER BY e.id DESC LIMIT 1) IS DISTINCT FROM 'finalized' '''


MISSING = '(t.actual_seconds_total IS NULL OR t.actual_updated_at IS NULL OR t.actual_summary IS NULL)'
