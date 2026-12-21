"""Read/write version token for one learner's attendance on one occurrence."""
import hashlib
import json

from learner_api.attendance_rules import canonical_status


def attendance_version(profile_id, occurrence_id, row, adjustment):
    """Shared read/write token; the inputs and digest format remain unchanged."""
    # The register includes read-time calculated_at and display metadata. Neither
    # is an attendance revision. Hash only this learner/occurrence's state, after
    # canonical deduplication, plus its persisted correction state. Correction
    # timestamps also change for edits to titles/dates, outside this save scope.
    def state(value):
        status = canonical_status(value)
        return status if status in {'present', 'absent'} else 'unmarked'

    raw_status = row.get('raw_attendance_status') or row.get('attendance_status')
    version_state = {
        'learner_profile_id': str(profile_id), 'session_occurrence_id': str(occurrence_id),
        'raw_status': state(raw_status),
        'effective_status': state(row.get('effective_attendance_status') or raw_status),
        'effective_attendance': row.get('effective_attendance'),
        'correction': {
            'status': adjustment.status, 'is_deleted': adjustment.is_deleted,
        } if adjustment else None,
    }
    token = hashlib.sha256(json.dumps(version_state, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return token
