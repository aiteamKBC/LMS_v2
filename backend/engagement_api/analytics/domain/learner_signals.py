"""Quiz average, last activity and risk band of one learner; no I/O.

Moved from engagement_api/views.py unchanged.
"""

def _quiz_average(progress_entries):
    """Average achievedScore/totalScore across a learner's quiz attempts, or
    None if they haven't attempted any — never fabricate a 0 for "no data"."""
    ratios = [
        entry['achievedScore'] / entry['totalScore']
        for entry in progress_entries
        if entry.get('kind') == 'quiz' and entry.get('achievedScore') is not None and entry.get('totalScore')
    ]
    return round(sum(ratios) / len(ratios) * 100) if ratios else None


def _last_active(progress_entries, attendance):
    """Most recent real activity timestamp: latest progress submission, or
    (failing that) the learner's last attendance date."""
    submitted = [entry['submittedAt'] for entry in progress_entries if entry.get('submittedAt')]
    if submitted:
        return max(submitted)
    return attendance['lastSessionDate'] if attendance else None


def _risk_level(score):
    if score is None:
        return None
    if score < 55:
        return 'red'
    if score < 70:
        return 'amber'
    return 'green'
