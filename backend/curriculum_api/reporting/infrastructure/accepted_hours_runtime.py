"""Completed OTJH from the canonical accepted-hours read, not the learners snapshot."""


def learners_with_accepted_hours(learners):
    """Replace each learner's ``completedHours`` with canonical accepted hours.

    ``"Learner".learners.completed_hours`` is a snapshot that
    ``monthly_actual_cache.sync_completed_hours`` copies from this same
    canonical figure, and only when something triggers it; on the new database
    most rows were never synchronised (null, or 0 against hundreds of accepted
    hours). The Coach dashboard reads the same ``otjh_summary_bulk``.

    A learner without an enrolment id, or whose canonical identity is
    unavailable, reads as missing hours; the snapshot is never used instead.
    """
    from learner_api.canonical_learning import otjh_summary_bulk
    learners = list(learners or [])
    enrolment_ids = [_int(row.get('enrolmentId')) for row in learners]
    facts = otjh_summary_bulk([value for value in enrolment_ids if value is not None]) if learners else {}
    result = []
    for row, enrolment_id in zip(learners, enrolment_ids):
        otjh = facts.get(enrolment_id) if enrolment_id is not None else None
        value = None
        if otjh:
            value = otjh.get('completed_actual')
            if value is None:
                value = otjh.get('actual')
        result.append({**row, 'completedHours': value})
    return result


def _int(value):
    try:
        return int(value) if value not in (None, '') else None
    except (TypeError, ValueError):
        return None
