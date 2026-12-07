"""Cohort and module learner assignment using the existing learner plan."""
import json
import logging

from django.db import DatabaseError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie

from login.permissions import staff_only
from learner_api import learning_plan as plans

from learner_api.placement_links import with_placements, placement_ids, placement_profile, RELATIONS, CACHE
from learner_api.models import EnrolmentUser, LearnerProfile
from learner_api.training_plan_writes import (
    TrainingPlanAuthorization,
    TrainingPlanConflict,
    TrainingPlanWriteError,
    training_plan_snapshot,
)

logger = logging.getLogger(__name__)


def _target(scope, identifier):
    from . import views

    if scope == 'cohort':
        row = views.resolve_cohort_row(identifier)
        if not row or views.curriculum_row_effectively_deleted(row):
            return None
        cohort_id = views.clean_str(row.get('cohort_id'))
        groups = views.authoring_fetch_all(views.GROUPS_TABLE, 'cohort_id = %s', [cohort_id])
        group_ids = {views.clean_str(group.get('group_id')) for group in groups
                     if not views.curriculum_row_effectively_deleted(group)
                     and views.clean_str(group.get('programme_id')) == views.clean_str(row.get('programme_id'))}
        modules = [
            module for module in views.authoring_fetch_all(views.AUTHORING_MODULES_TABLE)
            if not views.curriculum_row_effectively_deleted(module)
            and views.clean_str(module.get('programme_id')) == views.clean_str(row.get('programme_id'))
            and (views.clean_str(module.get('cohort_id')) == cohort_id
                 or (views.clean_str(module.get('group_id')) in group_ids
                     and views.clean_str(module.get('group_id'))))
        ]
        return {
            'id': cohort_id, 'name': views.clean_str(row.get('cohort_name')), 'scope': scope,
            'programmeName': views.clean_str(row.get('programme_name')),
            'programmeId': views.clean_str(row.get('programme_id')),
            'moduleIds': list(dict.fromkeys(views.clean_str(m.get('module_catalogue_id')) for m in modules)),
            'groupIds': group_ids,
        }
    # Assignment requests normally carry the stored MOD-* id. Resolve that
    # form with the indexed existence check first; legacy aliases still fall
    # through to the broad resolver.
    module_id = views.resolve_stored_module_catalogue_id(identifier) or identifier
    rows = views.authoring_fetch_all(views.AUTHORING_MODULES_TABLE, 'module_catalogue_id = %s', [module_id])
    if not rows or views.curriculum_row_effectively_deleted(rows[0]):
        return None
    row = rows[0]
    return {
        'id': module_id, 'name': views.clean_str(row.get('title')), 'scope': scope,
        'programmeName': views.clean_str(row.get('programme_name')),
        'programmeId': views.clean_str(row.get('programme_id')), 'moduleIds': [module_id],
    }


def _same_cohort(learner, target):
    ids = placement_ids(learner)
    return ids['cohort_id'] == target['id'] and ids['programme_id'] == target['programmeId']


def _cohort_members(target, cache):
    """{module id: member enrolment ids} for the cohort's modules, read once per request.

    Membership by the card's rule over `"Learner".learners` and
    `learner_training_plan_modules`, never the legacy JSON plan.
    """
    if '_cohortMembers' not in cache:
        from .learner_status_counts import module_member_enrolment_ids_by_module
        cache['_cohortMembers'] = module_member_enrolment_ids_by_module(target['moduleIds'])
    return cache['_cohortMembers']


def _assigned(learner, target, cache):
    """Cohort assignment: placed in the cohort and a member of every one of its modules."""
    members = _cohort_members(target, cache)
    learner_id = str(learner.pk)
    return (all(learner_id in members.get(module_id, ()) for module_id in target['moduleIds'])
            and _same_cohort(learner, target))


def _plan_row_counts():
    from curriculum_api.directory.infrastructure.assignment_reads import _plan_row_counts as implementation
    from . import views
    return implementation(connection=views.connection)


def _payload(target, learners):
    from curriculum_api.directory.application.assignment_queries import _payload as implementation
    return implementation(target, learners, _module_payload=_module_payload, _plan_row_counts=_plan_row_counts, _row=_row, _assigned=_assigned)


def _row(learner, assigned, module_count):
    from curriculum_api.directory.infrastructure.registration_reads import _row as implementation
    return implementation(learner, assigned, module_count, placement_profile=placement_profile, clean_str=plans._s)


def _module_payload(target, learners):
    from curriculum_api.directory.application.assignment_queries import _module_payload as implementation
    from .learner_status_counts import module_member_enrolment_ids
    return implementation(target, learners, module_member_enrolment_ids=module_member_enrolment_ids, _plan_row_counts=_plan_row_counts, _row=_row)


def _module_assigned_payload(target):
    from curriculum_api.directory.application.assignment_queries import _module_assigned_payload as implementation
    from .learner_status_counts import module_member_enrolment_ids
    from .directory.infrastructure.registration_reads import assigned_sources
    def read(members):
        return assigned_sources(members, EnrolmentUser=EnrolmentUser, with_placements=with_placements)
    return implementation(target, module_member_enrolment_ids=module_member_enrolment_ids, read_sources=read, _row=_row)


def _module_members(target, cache):
    """The drawer's assigned set, read once per save and shared by every learner in it."""
    if '_moduleMembers' not in cache:
        from .learner_status_counts import module_member_enrolment_ids
        cache['_moduleMembers'] = module_member_enrolment_ids(target['id']) or set()
    return cache['_moduleMembers']


def _canonical_plan_ids(learner):
    profile = plans._canonical_profile_for(learner)
    if profile is None:
        raise ValueError('Exactly one linked canonical learner is required.')
    snapshot = training_plan_snapshot(profile.id, using=plans.TRAINING_PLAN_DATABASE)
    return [row['moduleId'] for row in snapshot.plan]


def _write_canonical_selection(learner, module_ids, *, reason):
    _profile, result, _projection = plans.reconcile_canonical_module_selection(
        learner,
        module_ids,
        authorization=TrainingPlanAuthorization.for_staff(),
        reorder=False,
        reason=reason,
    )
    return result.changed


def _assign_module(learner, target, catalogue, cache):
    module_id = target['moduleIds'][0]
    if str(learner.pk) in _module_members(target, cache):
        return False
    current = _canonical_plan_ids(learner)
    if module_id in current:
        return False
    return _write_canonical_selection(
        learner, [*current, module_id], reason='curriculum-module-assignment'
    )


def _unassign_module(learner, target, cache):
    module_id = target['moduleIds'][0]
    if str(learner.pk) not in _module_members(target, cache):
        return False
    current = _canonical_plan_ids(learner)
    return _write_canonical_selection(
        learner,
        [value for value in current if value != module_id],
        reason='curriculum-module-removal',
    )


def _assign(learner, target, catalogue, cache):
    if target['scope'] == 'module':
        return _assign_module(learner, target, catalogue, cache)
    if _assigned(learner, target, cache):
        return False
    current = _canonical_plan_ids(learner)
    desired = [*current, *(value for value in target['moduleIds'] if value not in current)]
    keep_group = (
        _same_cohort(learner, target)
        and placement_ids(learner)['group_id'] in target['groupIds']
    )
    profile_updates = {
        'programme_id': target['programmeId'] or None,
        'cohort_id': target['id'],
    }
    if not keep_group:
        profile_updates['group_id'] = None
    updated = (
        LearnerProfile.objects.using(plans.TRAINING_PLAN_DATABASE)
        .filter(enrolment_id=learner.pk)
        .update(**profile_updates)
    )
    if updated != 1:
        raise ValueError('Exactly one linked learner is required for cohort assignment.')
    learner.__dict__.pop(CACHE, None)
    learner.__dict__.pop('_placement_names', None)
    changed = _write_canonical_selection(
        learner, desired, reason='curriculum-cohort-assignment'
    )
    return bool(changed or updated)


def _unassign(learner, target, catalogue, cache):
    if target['scope'] == 'module':
        return _unassign_module(learner, target, cache)
    if not _assigned(learner, target, cache):
        return False
    remove_ids = set(target['moduleIds'])
    current = _canonical_plan_ids(learner)
    return _write_canonical_selection(
        learner,
        [value for value in current if value not in remove_ids],
        reason='curriculum-cohort-removal',
    )


def _handle(request, scope, identifier):
    if request.method not in ('GET', 'POST', 'DELETE'):
        return JsonResponse({'error': 'Method not allowed.'}, status=405)
    try:
        target = _target(scope, identifier)
        if target is None:
            return JsonResponse({'error': f'Active {scope} not found.'}, status=404)
        if request.method == 'GET':
            if scope == 'module' and request.GET.get('assignedOnly') == '1':
                return JsonResponse(_module_assigned_payload(target))
            learners = with_placements(EnrolmentUser.all_learners.only(
                'id', 'username', 'email', 'programme_id', 'cohort_id', 'group_id',
                'employer', 'organization', 'programme_status', 'learner_type',
            ).order_by('username', 'id'))
            return JsonResponse(_payload(target, learners))
        try:
            body = json.loads(request.body)
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Request body must be valid JSON.'}, status=400)
        values = body.get('learnerIds') if isinstance(body, dict) else None
        if (not isinstance(values, list) or not values or len(values) > 5000
                or any(isinstance(value, bool) or not isinstance(value, (str, int))
                       or not str(value).isascii() or not str(value).isdecimal()
                       or len(str(value)) > 10 or not 0 < int(value) <= 2147483647 for value in values)):
            return JsonResponse({'error': 'Select between 1 and 5000 valid learners.'}, status=400)
        ids = sorted({int(value) for value in values})
        catalogue = {module['moduleId']: module for module in plans._all_modules()}
        if set(target['moduleIds']) - catalogue.keys():
            return JsonResponse({'error': 'The module list changed. Reload and try again.'}, status=409)
        alias = plans.TRAINING_PLAN_DATABASE
        sources = EnrolmentUser.all_learners.using(alias).defer(
            "learning_plan", "training_plan", "modules", "weeks", "components"
        )
        if sources.filter(pk__in=ids).count() != len(ids):
            return JsonResponse({'error': 'One or more selected learners no longer exist.'}, status=400)
        changed = 0
        failed = []
        failure_message = ''
        failures = []
        cache = {}
        # One committed transaction per learner. Holding every learner's plan
        # write open in a single transaction is what made a fifteen-learner save
        # run past the gateway timeout and come back as a 500/503 with nothing
        # saved; per learner, the ones that succeed stay saved and the caller is
        # told exactly which ones to retry.
        for learner_id in ids:
            try:
                with transaction.atomic(using=alias):
                    learner = (sources.select_for_update()
                               .filter(pk=learner_id).first())
                    if learner is None:
                        failed.append(str(learner_id))
                        failure_message = failure_message or 'One or more selected learners no longer exist.'
                        continue
                    if request.method == 'DELETE':
                        # Four arguments, matching _assign: passing three put
                        # `cache` in the catalogue slot and left `cache`
                        # unfilled, so every removal raised TypeError and the
                        # drawer showed a bare 500.
                        learner_changed = _unassign(learner, target, catalogue, cache)
                    else:
                        learner_changed = _assign(learner, target, catalogue, cache)
                changed += int(learner_changed)
            except TrainingPlanWriteError as exc:
                failed.append(str(learner_id))
                failure_message = failure_message or str(exc)
                failures.append({'learnerId': str(learner_id), **exc.as_dict()})
            except Exception:  # noqa: BLE001 - one learner must not sink the batch
                logger.exception('Curriculum learner assignment failed for learner %s', learner_id)
                failed.append(str(learner_id))
                failure_message = failure_message or 'Unable to save learner assignments. Please try again.'
        if changed:
            from .views import invalidate_curriculum_cache
            invalidate_curriculum_cache()
        if len(failed) == len(ids):
            return JsonResponse({'error': failure_message or 'Unable to save learner assignments. Please try again.',
                                 'failedIds': failed, 'failures': failures},
                                status=409 if len(failures) == len(failed) else 503)
        return JsonResponse({
            'assignedCount': len(ids) - len(failed), 'changedCount': changed,
            'moduleCount': len(target['moduleIds']),
            'failedIds': failed, 'failureMessage': failure_message, 'failures': failures,
        })
    except DatabaseError:
        logger.exception('Curriculum learner assignment failed')
        return JsonResponse({'error': 'Unable to save learner assignments. Please try again.'}, status=503)
    except Exception:  # noqa: BLE001 - a bare 500 gives the drawer nothing to show
        logger.exception('Curriculum learner assignment failed')
        return JsonResponse({'error': 'Unable to save learner assignments. Please try again.'}, status=500)


@ensure_csrf_cookie
@staff_only()
def cohort_learner_assignments(request, identifier):
    return _handle(request, 'cohort', identifier)


@ensure_csrf_cookie
@staff_only()
def module_learner_assignments(request, identifier):
    return _handle(request, 'module', identifier)


def module_assignment_roster(module_id, placement_learners, lifecycle_status=''):
    from curriculum_api.directory.application.assignment_queries import module_assignment_roster as implementation
    from .directory.infrastructure.assignment_reads import module_roster_facts
    def read(module_id, placed_ids, lifecycle_status):
        return module_roster_facts(
            module_id, placed_ids, lifecycle_status, LearnerProfile=LearnerProfile, RELATIONS=RELATIONS, Q=Q,
        )
    return implementation(module_id, placement_learners, lifecycle_status, read_facts=read)


from .learner_assignment_counts_sql import bulk_assigned_learner_counts
