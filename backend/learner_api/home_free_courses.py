"""Home-only partition of existing programme and Free Course evidence."""
from . import canonical_learning
from .free_course_hours import accepted_activity_seconds
from .free_course_selectors import assigned_course_ids
from .models import LearnerProfile
from .my_learning import free_course_exclusions
from django.db import connections


def training_modules(modules, learner_id):
    """Reuse My Learning's verified identities, including migrated sources."""
    if not modules:
        return []
    identities, sources = [], []
    for module in modules:
        kind, _, identity = module['id'].partition(':')
        (sources if kind == 'legacy' else identities).append(identity)
    with connections['enrolment'].cursor() as cursor:
        excluded, legacy = free_course_exclusions(cursor, learner_id, identities, sources)
    excluded_ids = {*(f'current:{key}' for key in excluded),
                    *(f'legacy:{key}' for key in legacy)}
    return [module for module in modules if module['id'] not in excluded_ids]


def combined_seconds(records, native):
    return sum(combined_seconds_by_course(records, native).values())


def combined_seconds_by_course(records, native):
    """Keep accepted recorded time once; native awards cover other activities.

    An authored native completion award must not replace or duplicate recorded
    historical time for the same canonical Free Course activity. Records arrive
    from the reconciled, owner-scoped ledger; separate recorded sessions retain
    their seconds, while repeated projections of the same record are ignored.
    """
    totals, seen, represented = {}, set(), set()
    for record in records:
        if not canonical_learning.is_free_course_record(record) or record.get('accepted') is not True:
            continue
        if not any(part.get('actual_seconds') is not None for part in canonical_learning.allocations(record)):
            continue  # Completion alone must not suppress a genuine native award.
        identity = record.get('id')
        if identity is not None:
            if identity in seen:
                continue
            seen.add(identity)
        seconds = canonical_learning.recorded_seconds(record)
        course, component = record.get('free_course_ref'), record.get('free_component_ref')
        # Unattributed history remains in Home's total, never guessed onto a card.
        totals[course] = totals.get(course, 0) + seconds
        if component:
            represented.update(key for key in native if key[1] == component
                               and (not course or key[0] == course))
    for key, seconds in native.items():
        if key not in represented:
            totals[key[0]] = totals.get(key[0], 0) + seconds
    return totals


def actual_hours(owner, records):
    if records is None:
        records = canonical_learning.entries_for(owner, monthly_summary=True)
    profile = LearnerProfile(id=owner['id'])
    native = accepted_activity_seconds(owner['id'], assigned_course_ids(profile))
    return round(combined_seconds(records, native) / 3600, 4)
