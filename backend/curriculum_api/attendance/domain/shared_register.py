"""Pure projection of reviewed evidence into a module-owned attendance register."""
from collections import defaultdict

from curriculum_api.session_results_policy import instant


def project_shared_attendance(module_id, series_id, sessions, reports, corrections, calculated_at):
    """One row per eligible profile and completed occurrence, in this delivery."""
    rows = []
    for session in sessions:
        occurrence_id = str(session['id'])
        if not session.get('reportReady') or not reports.get(occurrence_id):
            continue
        candidates = defaultdict(set)
        for person in session.get('attendanceCandidates', []):
            if person.get('learnerProfileId'):
                candidates[str(person.get('email') or '').strip().casefold()].add(person['learnerProfileId'])
        for person in session.get('attendance', []):
            email = str(person.get('email') or '').strip().casefold()
            profiles = candidates.get(email, set())
            if len(profiles) != 1:
                continue
            profile_id = next(iter(profiles))
            raw_status = person.get('rawStatus') or person.get('status')
            correction = corrections.get((occurrence_id, profile_id))
            status = correction or raw_status
            # An unfinished report or unresolved identity never becomes absence.
            if status not in {'present', 'absent'}:
                continue
            visits = [(instant(v.get('joinedAt')), instant(v.get('leftAt')))
                      for v in person.get('intervals', [])]
            visits = [(start, end) for start, end in visits if start and end and end >= start]
            recovery = person.get('recoveryStatus') or 'none'
            rows.append({
                'occurrence_id': occurrence_id, 'live_session_id': series_id,
                'module_catalogue_id': module_id, 'learner_profile_id': profile_id,
                'learner_email': email, 'learner_name': person.get('name') or '',
                'attendance_status': status,
                'attendance_basis': 'staff' if correction else 'teams',
                'teams_attendance_status': raw_status if raw_status in {'present', 'absent'} else None,
                'recovery_status': recovery if recovery in {'none', 'requested', 'catchup_booked', 'completed'} else 'none',
                'attended_seconds': max(0, int(person.get('seconds') or 0)),
                'attendance_report_id': reports[occurrence_id],
                'first_join_at': min((start for start, _ in visits), default=None),
                'last_leave_at': max((end for _, end in visits), default=None),
                'calculated_at': calculated_at,
            })
    return rows
