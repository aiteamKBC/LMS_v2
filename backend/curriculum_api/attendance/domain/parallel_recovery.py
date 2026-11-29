"""Pure decisions for crediting unambiguous parallel-session attendance."""
from collections import defaultdict


def resolve_parallel_links(originals, alternatives, targets, assignments, dates):
    """Project one guest record onto at most one missed required occurrence."""
    targets_by_profile = defaultdict(dict)
    for row in targets:
        targets_by_profile[row['learner_profile_id']][str(row['occurrence_id'])] = row['attendance_status']
    owners = defaultdict(set)
    status_by_original = {}
    for row in originals:
        profile_id = row['learner_profile_id']
        original = str(row['occurrence_id'])
        status_by_original[(profile_id, original)] = row['attendance_status']
        for item in alternatives.get(original, []):
            target = str(item['id'])
            if (target in targets_by_profile[profile_id]
                    and profile_id in assignments
                    and str(row.get('module_catalogue_id') or '') in assignments[profile_id]
                    and item.get('moduleCatalogueId')
                    and str(item['moduleCatalogueId']) not in assignments[profile_id]):
                owners[(profile_id, target)].add(original)
    guests = {key: next(iter(originals)) for key, originals in owners.items() if len(originals) == 1}
    covered = {}
    guest_details = {}
    for (profile_id, target), original in sorted(guests.items()):
        if original not in dates:
            continue
        guest_details[(profile_id, target)] = {'makeupForOccurrenceId': original,
                                                'makeupForDate': dates[original],
                                                'countsAsSession': False}
        if (targets_by_profile[profile_id][target] == 'present'
                and status_by_original[(profile_id, original)] == 'absent'):
            covered.setdefault((profile_id, original), {'effectiveAttendance': 'present',
                                                        'recoveryOccurrenceId': target})
    return covered, guest_details


def merge_target_presence(targets, raw_targets, profile_by_email):
    """Merge final-register and raw Teams evidence for guest occurrences."""
    target_status = {
        (row['learner_profile_id'], str(row['occurrence_id'])): row['attendance_status']
        for row in targets
    }
    for row in raw_targets:
        if int(row.get('total_attendance_seconds') or 0) <= 0:
            continue
        profile_id = profile_by_email.get(str(row.get('email') or '').strip().lower())
        key = (profile_id, str(row['occurrence_id']))
        if profile_id is not None and key not in target_status:
            target_status[key] = 'present'
    return [
        {'learner_profile_id': profile_id, 'occurrence_id': occurrence_id,
         'attendance_status': status}
        for (profile_id, occurrence_id), status in target_status.items()
    ]
