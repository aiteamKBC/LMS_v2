"""Previous-record database aliases, table names, transition version, cut-off month and the programme key of a transition."""

DB = 'enrolment'
SOURCE_DB = 'audit'
VERSION = 'old-otjh-transition-v1'
CUTOFF = '2026-08'
TRANSITIONS = '"Audit".learner_transitions'
EVENTS = '"Audit".learner_transition_events'
SIGNOFFS = '"Audit".monthly_audit_signoffs'
FINALIZATIONS = '"Learner".manual_month_finalization_events'
ROWS = 'structured_manual_activities.manual_learner_activities'
# Explicit Previous Record archive only; canonical readers use journal_documents.
DOCS = 'structured_manual_activities.manual_activity_documents'
PROVISIONAL_ROWS = '"Learner".monthly_log_provisional_rows'


def programme_key(learner):
    return f"otjh-transition:{learner['id']}"
