"""Retained metadata for historical Aptem evidence, independent of journal routing.

Only the authorized historical evidence reader consumes these relations. They
are display metadata, never an activity ledger or a reason to import credits.
Callers join by evidence ID and Aptem owner after resolving learner ownership.
"""

TABLES = {
    'evidence_content_classification': 'structured_manual_activities.evidence_content_classification',
    'evidence_overrides': 'structured_manual_activities.evidence_overrides',
    'evidence_replacements': 'structured_manual_activities.evidence_replacements',
}


def table(name):
    """Return only an explicitly supported retained historical relation."""
    return TABLES[name]
