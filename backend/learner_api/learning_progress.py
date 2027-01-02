"""One My Learning activity/module population for live progress summaries."""
from copy import copy
import logging

from django.db import DatabaseError
from old_otjh.service import ServiceError

from . import canonical_learning
from .journal_sources import learner_journal_reads

log = logging.getLogger(__name__)


def catalogue_progress(cards):
    """Count current successor progress while retaining programme history."""
    by_id = {card['id']: card for card in cards}
    cards = list(by_id.values())
    groups = {}
    for card in cards:
        parent = card.get('previousLearningFor')
        # Replacement history stays visible in the catalogue and programme
        # totals. The successor card already owns any approved credit.
        if parent in by_id and card.get('replacementHistory'):
            continue
        key = parent if parent in by_id else card['id']
        groups.setdefault(key, []).append(card)
    modules = []
    for key, members in groups.items():
        parent = by_id[key]
        if parent.get('source') == 'current' and not parent.get('importedCourseRef'):
            # Previous Learning remains in the programme, but is not unfinished
            # work in the authored successor. Exact imports keep their rollup.
            members = [parent]
        total = sum(card['activityCount'] for card in members)
        completed = sum(card['completedActivityCount'] for card in members)
        percent = (round(sum(card['progress'] * card['activityCount'] for card in members) / total, 2)
                   if total else None)
        modules.append({'id': key, 'title': by_id[key]['title'], 'total': total,
                        'completed': completed, 'percent': percent})
    modules.sort(key=lambda row: (row['title'].casefold(), row['id']))
    return {'modules': modules, 'cards': cards,
            'activities': {'completed': sum(card['completedActivityCount'] for card in cards),
                           'total': sum(card['activityCount'] for card in cards)},
            'moduleTotals': {'completed': sum(row['total'] > 0 and row['completed'] == row['total']
                                             for row in modules), 'total': len(modules)}}


def read_learning_progress(source, profile, *, owner=None, include_free_courses=False):
    """Read one verified learner on demand; never persist or scan for changes."""
    from .my_learning import read_catalogue

    owner = owner if owner is not None else canonical_learning.require_profile(source.pk)
    if owner['id'] != profile.pk or profile.enrolment_id != source.pk:
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    # Caller caches and Coach's independent hours perspective must survive this
    # Student catalogue read. No persistent or cross-request cache is added.
    catalogue_source = copy(source)
    plan = getattr(catalogue_source, '_canonical_training_plan', None)
    if plan and any('weeks' not in module for module in plan):
        # Home/Upcoming may have resolved module identities only. Content counts
        # need the owned week/component tree; otherwise every native activity is
        # filtered out as unassigned. Reload on our copy, preserving the caller.
        del catalogue_source._canonical_training_plan
    with learner_journal_reads():
        result = read_catalogue(catalogue_source, getattr(source, 'learner_type', None), owner, progress_only=True)
    snapshot = catalogue_progress(result['modules'])
    snapshot['assignedModuleIds'] = result.get('assignedModuleIds', [])
    if include_free_courses:
        from .free_course_summary import read_free_course_summary
        try:
            snapshot['freeCourses'] = read_free_course_summary(profile)
        except (DatabaseError, ServiceError):
            log.warning('Free course summary unavailable for the verified learner.')
            snapshot['freeCourses'] = None
    return snapshot


def programme_subjects(snapshot, subjects):
    """Keep existing schedule facts while aligning the visible module population."""
    facts = {subject['id']: subject for subject in subjects}
    cards = {card['id']: card for card in snapshot['cards']}
    return [{**facts.get(row['id'], {'activities': []}),
             'id': row['id'], 'title': row['title'],
             'moduleId': cards[row['id']].get('moduleId') or (
                 row['id'][8:] if row['id'].startswith('current:') else facts.get(row['id'], {}).get('moduleId')),
             '_programmeProgress': row}
            for row in snapshot['modules']]
