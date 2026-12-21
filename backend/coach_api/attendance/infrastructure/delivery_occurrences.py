"""Delivery occurrences a coach group can record attendance against."""
from django.db.models import Q

from curriculum_api.models import LiveSession, LiveSessionOccurrence, ModuleAuthoringModule
from coach_api.attendance.infrastructure.bulk_register import saved_module_ids as assigned_module_ids

INVALID = {'cancelled', 'canceled', 'deleted', 'failed', 'superseded'}


def delivery_occurrences(programme, group, occurrence_id=None, lock=False, *, profiles=None, assigned_modules=None):
    # Use the same physical source as the canonical schedule, never default's
    # possibly separate database. Holding its locks until correction commit
    # serializes bulk writers and prevents cancellation during validation.
    scope = {'group_id': group} if profiles is None else {}
    modules = ModuleAuthoringModule.objects.using('enrolment').filter(
        programme_id=programme, **scope).exclude(status__iexact='inactive')
    if profiles is not None:
        modules = modules.filter(Q(group_id=group) | Q(module_catalogue_id__in=(
            assigned_module_ids(profiles) if assigned_modules is None else assigned_modules)))
    sessions = LiveSession.objects.using('enrolment').filter(module_catalogue_id__in=modules.values('module_catalogue_id'))
    occurrences = LiveSessionOccurrence.objects.using('enrolment').filter(live_session_id__in=sessions.values('id'))
    if occurrence_id:
        occurrences = occurrences.filter(id=occurrence_id)
    if lock:
        modules = modules.select_for_update()
        sessions = sessions.select_for_update()
        occurrences = occurrences.select_for_update()
    modules = {row.module_catalogue_id: row for row in modules}
    sessions = {row.id: row for row in sessions}
    result = []
    for occurrence in occurrences.order_by('scheduled_start', 'id'):
        session = sessions.get(occurrence.live_session_id)
        if not session or str(session.status).strip().lower() in INVALID or str(occurrence.status).strip().lower() in INVALID:
            continue
        module = modules.get(session.module_catalogue_id)
        if module:
            result.append((occurrence, module))
    return result
