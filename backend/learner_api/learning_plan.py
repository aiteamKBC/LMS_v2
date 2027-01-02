"""The learner's learning plan — the modules they will actually be taught.

The wired ``canonical_learning_plan`` view displays and saves only the
normalized learner-plan tables. A group module set is an editor suggestion,
never an implicit canonical assignment. Legacy JSON is emitted only as a
compatibility projection after a successful canonical mutation.

Cross-programme modules used to be refused here, because a module from another
programme maps to different KSBs and sits under different funding. That is still
true, and it is why every module carries its programme through to the plan and
the picker: the combination is now allowed but never hidden, so whoever assembles
the plan can see when they have crossed a programme boundary.

Hours come from active Curriculum Components (off-the-job hours), summed for
the plan total so staff can see the commitment while editing.

Each row also shows the module's delivery window (curriculum.modules
start_date/end_date), set where the module is scheduled in the curriculum tree.
Read-only here, and re-derived on every read like the hours — the plan decides
which modules are taught, not when. Empty for a module with no window yet.

The normalized
``Learner.learner_training_plan_*`` hierarchy is the sole editor authority and
the enrolment-side JSON is only a derived compatibility projection. The URL is
kept stable for existing clients.

    GET   /learner_api/learning-plan/<pk>/            -> {plan, preset, available, programmes, totals}
    PATCH /learner_api/learning-plan/<pk>/            -> save {modules:[...]}

The module builder assigns the same record from the other end -- one module,
every learner -- and that route is documented beside its view below:

    GET   /learner_api/module-learners/<module_id>/   -> {module, learners, totals}
    PATCH /learner_api/module-learners/<module_id>/   -> save {learnerIds:[...]}
"""
import json
import logging
from datetime import date, datetime

from django.db import DatabaseError, connection, connections, transaction
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie

from curriculum_api.programme_name_sql import programme_name_sql
from curriculum_api.canonical_read_sql import module_expected_otjh_sql
from curriculum_api.models import (
    ModuleAuthoringComponent,
    ModuleAuthoringModule,
    ModuleAuthoringWeek,
)

from .module_placement_sql import module_placement_names_sql

from audit_api.last_audit_ledger_views import _connection as _audit_connection
from curriculum_api.catalogue.infrastructure.course_storage_reads import read_sql
from login.permissions import learner_self_or_staff, staff_only

from .constants import DELIVERY_PROGRAMME_STATUS
from .free_course_selectors import assignment_version, assigned_course_ids, canonical_learner
from .mappers import ValidationError, _s, get_training_plan, stored_training_plan, training_plan_field
from .models import EnrolmentUser, LearnerProfile, LearnerTrainingPlanModule
from .placement_links import placement_ids, placement_payload
from .planned_learning import learner_type, planned_modules
from .legacy_planned_hours import planned_hours, total_hours
from curriculum_api.week_visibility import visible_week_sql
from .projection_performance import projection_call, projection_operation
from .training_plan_editor_contract import (
    parse_training_plan_editor_request,
    training_plan_editor_error_status,
)
from .training_plan_writes import (
    TrainingPlanAuthorization,
    TrainingPlanAuthorizationError,
    TrainingPlanConflict,
    TrainingPlanValidationError,
    TrainingPlanWriteError,
    empty_training_plan_version,
    reconcile_training_plan,
    training_plan_snapshot,
)

from .learning_plans.infrastructure.assignment_reads import (
    _rows,
    GROUP_PRESET_SOURCE,
    GROUP_PRESET_SQL,
    GROUP_PRESET_BULK_SQL,
    _group_preset_rows,
    _module_ids_from_column,
    _manual_roster_module_ids,
    group_module_ids_bulk,
    GROUP_PRESET_BY_ID_SQL,
    _group_module_ids,
    _preset_ids_for,
    request_preset_cache,
    _effective_plan_ids,
)

logger = logging.getLogger(__name__)

CANONICAL_TRAINING_PLAN_PREFETCH = "plan_modules__weeks__components"
TRAINING_PLAN_DATABASE = "enrolment"


def install_canonical_training_plan(source, profile=None, *, profile_id=None):
    """Attach the normalized learner-owned plan to an enrolment source.

    The exact ``enrolment_id`` bridge enforces ownership.  Four bounded ORM
    queries load the profile, modules, weeks and components; related Curriculum
    titles are joined by the child managers.  Missing assignments are a real
    empty plan and never fall through to Created_users JSON or group presets.
    """
    if hasattr(source, "_canonical_training_plan"):
        return source._canonical_training_plan

    source_id = getattr(source, "pk", None) or getattr(source, "id", None)
    if profile is None:
        query = LearnerProfile.objects.only("id", "enrolment_id").filter(
            enrolment_id=source_id,
        )
        if profile_id is not None:
            query = query.filter(pk=profile_id)
        profile = query.prefetch_related(CANONICAL_TRAINING_PLAN_PREFETCH).first()
    else:
        if source_id is None or profile.enrolment_id != source_id:
            raise ValueError("The learner profile does not own this enrolment source.")
        from django.db.models import prefetch_related_objects

        prefetch_related_objects([profile], CANONICAL_TRAINING_PLAN_PREFETCH)

    plan = profile.training_plan if profile is not None else []
    source._canonical_training_plan = plan
    return plan


def install_canonical_training_plan_module_ids(source, owner):
    """Attach only the normalized module identities needed by Home Upcoming.

    Upcoming obtains sessions, assignment deadlines, component links and
    reviews from their own authoritative readers.  It uses the attached plan
    solely in ``plan_module_ids``, so loading every saved week and component is
    unnecessary.  Keep the exact enrolment-to-canonical-owner check before the
    scoped module read; a coincident canonical ID must never select a learner.
    """
    if hasattr(source, "_canonical_training_plan"):
        return source._canonical_training_plan
    source_id = getattr(source, "pk", None) or getattr(source, "id", None)
    profile_id = owner.get("id") if isinstance(owner, dict) else getattr(owner, "pk", None)
    enrolment_id = (
        owner.get("enrolment_id")
        if isinstance(owner, dict)
        else getattr(owner, "enrolment_id", None)
    )
    if source_id is None or profile_id is None or enrolment_id != source_id:
        raise ValueError("The learner profile does not own this enrolment source.")
    with connections[TRAINING_PLAN_DATABASE].cursor() as cursor:
        cursor.execute('''
            SELECT plan_module.curriculum_module_id
            FROM "Learner".learner_training_plan_modules plan_module
            WHERE plan_module.learner_id=%s AND plan_module.retired_at IS NULL
            ORDER BY plan_module.position,plan_module.id
        ''', [profile_id])
        plan = [
            {"moduleId": _s(module_id)}
            for module_id, in cursor.fetchall()
            if module_id
        ]
    source._canonical_training_plan = plan
    return plan


def install_canonical_training_plan_modules(source, profile, *, module_id=None):
    """Attach a compact normalized plan tree in one read.

    Monthly Plan originally used only the module FK list and rebuilt every
    child from Curriculum.  That loses the learner-owned week/component
    boundary.  Keep the performance benefit of a single values query while
    retaining the complete canonical ownership chain and saved placement.
    """
    if module_id is not None and hasattr(source, "_canonical_training_plan"):
        raise ValueError("A scoped plan requires a fresh projection source.")
    if hasattr(source, "_canonical_training_plan"):
        return source._canonical_training_plan
    source_id = getattr(source, "pk", None) or getattr(source, "id", None)
    profile_id = profile.get("id") if isinstance(profile, dict) else profile.pk
    enrolment_id = (
        profile.get("enrolment_id") if isinstance(profile, dict)
        else profile.enrolment_id
    )
    if source_id is None or enrolment_id != source_id:
        raise ValueError("The learner profile does not own this enrolment source.")
    using = getattr(getattr(profile, "_state", None), "db", None) or "enrolment"
    with connections[using].cursor() as cursor:
        statement = '''
            SELECT plan_module.id,plan_module.curriculum_module_id,module.title,
                   plan_week.id,plan_week.curriculum_week_id,week.title,
                   plan_component.id,plan_component.curriculum_component_id
            FROM "Learner".learner_training_plan_modules plan_module
            LEFT JOIN curriculum.modules module
              ON module.module_catalogue_id=plan_module.curriculum_module_id
            LEFT JOIN "Learner".learner_training_plan_weeks plan_week
              ON plan_week.plan_module_id=plan_module.id
            LEFT JOIN curriculum.weeks week
              ON week.id=plan_week.curriculum_week_id
            LEFT JOIN "Learner".learner_training_plan_components plan_component
              ON plan_component.plan_week_id=plan_week.id
              AND plan_component.retired_at IS NULL
            WHERE plan_module.learner_id=%s AND plan_module.retired_at IS NULL
            ORDER BY plan_module.position,plan_module.id,
                     plan_week.position,plan_week.id,
                     plan_component.position,plan_component.id
        '''
        params = [profile_id]
        if getattr(source, '_learner_plan_only', False) and not getattr(source, '_learner_plan_active', True):
            statement = statement.replace('AND plan_component.retired_at IS NULL', '')
        if module_id is not None:
            statement = statement.replace('WHERE plan_module.learner_id=%s',
                'WHERE plan_module.learner_id=%s AND plan_module.curriculum_module_id=%s')
            params.append(module_id)
        cursor.execute(statement, params)
        rows = cursor.fetchall()

    modules = {}
    weeks = {}
    for module_pk, module_id, module_title, week_pk, week_id, week_title, _component_pk, component_id in rows:
        if not module_id:
            continue
        module = modules.setdefault(module_pk, {
            "moduleId": _s(module_id),
            "moduleTitle": _s(module_title),
            "weeks": [],
        })
        if week_pk is None or not week_id:
            continue
        week = weeks.get(week_pk)
        if week is None:
            week = {
                "weekId": _s(week_id),
                "weekTitle": _s(week_title),
                "components": [],
            }
            weeks[week_pk] = week
            module["weeks"].append(week)
        if component_id:
            week["components"].append({"componentId": _s(component_id)})
    plan = list(modules.values())
    source._canonical_training_plan = plan
    return plan


def install_canonical_training_plan_modules_bulk(source_profiles):
    """Attach compact normalized plan trees for many exact source/profile pairs.

    Caseload and roster readers must not trade the retired enrolment JSON read
    for one normalized query per learner.  Validate every identity before the
    single relational read, then attach an explicit empty list for profiles
    with no assignments.
    """
    pairs = []
    profile_ids = []
    using = TRAINING_PLAN_DATABASE
    for source, profile in source_profiles:
        if source is None or profile is None:
            continue
        source_id = getattr(source, "pk", None) or getattr(source, "id", None)
        profile_id = profile.get("id") if isinstance(profile, dict) else profile.pk
        enrolment_id = (
            profile.get("enrolment_id")
            if isinstance(profile, dict)
            else profile.enrolment_id
        )
        if source_id is None or profile_id is None or enrolment_id != source_id:
            raise ValueError("The learner profile does not own this enrolment source.")
        using = getattr(getattr(profile, "_state", None), "db", None) or using
        pairs.append((source, profile_id))
        profile_ids.append(profile_id)

    if not pairs:
        return {}
    with connections[using].cursor() as cursor:
        cursor.execute('''
            SELECT plan_module.learner_id,
                   plan_module.id,plan_module.curriculum_module_id,module.title,
                   plan_week.id,plan_week.curriculum_week_id,week.title,
                   plan_component.id,plan_component.curriculum_component_id,
                   week.status,component.status
            FROM "Learner".learner_training_plan_modules plan_module
            LEFT JOIN curriculum.modules module
              ON module.module_catalogue_id=plan_module.curriculum_module_id
            LEFT JOIN "Learner".learner_training_plan_weeks plan_week
              ON plan_week.plan_module_id=plan_module.id
            LEFT JOIN curriculum.weeks week
              ON week.id=plan_week.curriculum_week_id
            LEFT JOIN "Learner".learner_training_plan_components plan_component
              ON plan_component.plan_week_id=plan_week.id
              AND plan_component.retired_at IS NULL
            LEFT JOIN curriculum.components component
              ON component.id=plan_component.curriculum_component_id
            WHERE plan_module.learner_id=ANY(%s) AND plan_module.retired_at IS NULL
            ORDER BY plan_module.learner_id,
                     plan_module.position,plan_module.id,
                     plan_week.position,plan_week.id,
                     plan_component.position,plan_component.id
        ''', [profile_ids])
        rows = cursor.fetchall()

    plans = {profile_id: {} for profile_id in profile_ids}
    inactive = {profile_id: (set(), set()) for profile_id in profile_ids}
    weeks = {}
    for (profile_id, module_pk, module_id, module_title, week_pk, week_id,
         week_title, _component_pk, component_id, week_status, component_status) in rows:
        if not module_id:
            continue
        if week_id and _is_inactive_status(week_status):
            inactive[profile_id][0].add(_s(week_id))
        if component_id and _is_inactive_status(component_status):
            inactive[profile_id][1].add(_s(component_id))
        module = plans[profile_id].setdefault(module_pk, {
            "moduleId": _s(module_id),
            "moduleTitle": _s(module_title),
            "weeks": [],
        })
        if week_pk is None or not week_id:
            continue
        week_key = (profile_id, week_pk)
        week = weeks.get(week_key)
        if week is None:
            week = {
                "weekId": _s(week_id),
                "weekTitle": _s(week_title),
                "components": [],
            }
            weeks[week_key] = week
            module["weeks"].append(week)
        if component_id:
            week["components"].append({"componentId": _s(component_id)})

    installed = {}
    for source, profile_id in pairs:
        plan = list(plans[profile_id].values())
        source._canonical_training_plan = plan
        source._canonical_plan_inactive = tuple(map(frozenset, inactive[profile_id]))
        installed[profile_id] = plan
    return installed


def install_canonical_training_plan_from_prefetch(source, profile):
    """Attach the compact plan from a profile whose plan tree is prefetched.

    Builds exactly the tree ``install_canonical_training_plan_modules_bulk``
    reads (same skips, ordering and titles), so a caller that already holds
    ``plan_modules__weeks__components`` does not read the hierarchy twice.
    Returns None, attaching nothing, when any level is not prefetched.
    """
    if source is None or profile is None or isinstance(profile, dict):
        return None
    cache = getattr(profile, "_prefetched_objects_cache", None) or {}
    if "plan_modules" not in cache:
        return None
    plan_modules = list(cache["plan_modules"])
    for plan_module in plan_modules:
        module_cache = getattr(plan_module, "_prefetched_objects_cache", None) or {}
        if "weeks" not in module_cache:
            return None
        for plan_week in module_cache["weeks"]:
            week_cache = getattr(plan_week, "_prefetched_objects_cache", None) or {}
            if "components" not in week_cache:
                return None
    source_id = getattr(source, "pk", None) or getattr(source, "id", None)
    if source_id is None or profile.pk is None or profile.enrolment_id != source_id:
        raise ValueError("The learner profile does not own this enrolment source.")

    plan = []
    for plan_module in plan_modules:
        if not plan_module.curriculum_module_id:
            continue
        module = {
            "moduleId": _s(plan_module.curriculum_module_id),
            "moduleTitle": _s(plan_module.module_title),
            "weeks": [],
        }
        plan.append(module)
        for plan_week in plan_module._prefetched_objects_cache["weeks"]:
            if not plan_week.curriculum_week_id:
                continue
            week = {
                "weekId": _s(plan_week.curriculum_week_id),
                "weekTitle": _s(plan_week.week_title),
                "components": [],
            }
            module["weeks"].append(week)
            for plan_component in plan_week._prefetched_objects_cache["components"]:
                if plan_component.curriculum_component_id and getattr(plan_component, 'retired_at', None) is None:
                    week["components"].append(
                        {"componentId": _s(plan_component.curriculum_component_id)}
                    )
    source._canonical_training_plan = plan
    inactive = canonical_plan_inactive_from_prefetch(profile)
    if inactive is not None:
        source._canonical_plan_inactive = inactive
    return plan


def _is_inactive_status(status):
    """Python twin of ``current_status_sql``: only ``inactive`` is hidden."""
    return str(status or "").strip().lower() == "inactive"


def _loaded_curriculum_status(plan_row, relation):
    """The curriculum row's status when the prefetch already joined it.

    Returns ``(True, status)`` or ``(False, None)``; never reads the database.
    """
    state = getattr(plan_row, "_state", None)
    target = getattr(state, "fields_cache", {}).get(relation)
    if target is None or not hasattr(target, "get_deferred_fields") or "status" in target.get_deferred_fields():
        return False, None
    return True, target.status


def canonical_plan_inactive_from_prefetch(profile):
    """Curriculum week/component ids in a prefetched plan that are inactive.

    Learner detail resolves the plan live from Curriculum, where inactive
    weeks and components are hidden; pacing readers drop the same ids from
    the saved plan. Returns ``(week_ids, component_ids)`` as frozensets, or
    None when any level's curriculum status was not loaded with the plan.
    """
    cache = getattr(profile, "_prefetched_objects_cache", None) or {}
    if "plan_modules" not in cache:
        return None
    weeks, components = set(), set()
    for plan_module in cache["plan_modules"]:
        week_rows = (getattr(plan_module, "_prefetched_objects_cache", None) or {}).get("weeks")
        if week_rows is None:
            return None
        for plan_week in week_rows:
            component_rows = (getattr(plan_week, "_prefetched_objects_cache", None) or {}).get("components")
            if component_rows is None:
                return None
            if plan_week.curriculum_week_id:
                loaded, status = _loaded_curriculum_status(plan_week, "curriculum_week")
                if not loaded:
                    return None
                if _is_inactive_status(status):
                    weeks.add(_s(plan_week.curriculum_week_id))
            for plan_component in component_rows:
                if not plan_component.curriculum_component_id:
                    continue
                if getattr(plan_component, 'retired_at', None) is not None:
                    components.add(_s(plan_component.curriculum_component_id))
                    continue
                loaded, status = _loaded_curriculum_status(plan_component, "curriculum_component")
                if not loaded:
                    return None
                if _is_inactive_status(status):
                    components.add(_s(plan_component.curriculum_component_id))
    return frozenset(weeks), frozenset(components)


def canonical_plan_without_inactive(plan, inactive):
    """A copy of ``plan`` without the ``(week_ids, component_ids)`` in
    ``inactive``; the plan itself is never changed."""
    if not inactive:
        return list(plan or [])
    weeks_off, components_off = inactive
    if not weeks_off and not components_off:
        return list(plan or [])
    paced = []
    for module in plan or []:
        if not isinstance(module, dict):
            paced.append(module)
            continue
        weeks = []
        for week in module.get("weeks") or []:
            if not isinstance(week, dict):
                weeks.append(week)
                continue
            if str(week.get("weekId") or "") in weeks_off:
                continue
            components = [
                component for component in week.get("components") or []
                if not (isinstance(component, dict) and str(component.get("componentId") or "") in components_off)
            ]
            weeks.append({**week, "components": components})
        paced.append({**module, "weeks": weeks})
    return paced


def install_plan_removed_videos(rows):
    """Mark the removed videos in each row's pacing plan, in one read.

    Learner detail drops a video component left with nothing to open (see
    ``learner_detail.removed_video_component_ids``). Pacing readers set
    ``row._plan_removed_videos`` here and leave those ids out of their counts.
    Only plans already in memory are used: the source's installed plan, or
    the profile's prefetched plan tree. Other rows are left unmarked.
    """
    from .learner_detail import removed_video_component_ids

    marked = []
    using = TRAINING_PLAN_DATABASE
    for row in rows or ():
        source = getattr(row, "_caseload_source", None)
        if source is not None and hasattr(source, "_canonical_training_plan"):
            plan = source._canonical_training_plan
        elif "plan_modules" in (getattr(row, "_prefetched_objects_cache", None) or {}):
            plan = row.training_plan
        else:
            continue
        ids = {
            _s(component.get("componentId"))
            for module in plan or [] if isinstance(module, dict)
            for week in module.get("weeks") or [] if isinstance(week, dict)
            for component in week.get("components") or [] if isinstance(component, dict)
        }
        ids.discard("")
        using = getattr(getattr(row, "_state", None), "db", None) or using
        marked.append((row, ids))
    every_id = set().union(*(ids for _row, ids in marked))
    try:
        removed = removed_video_component_ids(every_id, using) if every_id else frozenset()
    except DatabaseError as exc:
        # Pacing is an enrichment: keep the saved plan rather than fail the
        # caseload, exactly as when the rows were never marked.
        logger.warning("Could not read removed plan videos: %s", exc)
        return
    for row, ids in marked:
        row._plan_removed_videos = frozenset(removed & ids)


def install_canonical_training_plan_progress(source, profile):
    """Attach the compact normalized ownership tree used by progress counters.

    Repeated saved rows for the same module/week/component placement collapse
    to one activity.  A component saved in two different placements remains
    ambiguous and is excluded, matching ``_plan_owned_placements`` without
    materialising the full editor hierarchy.
    """
    if hasattr(source, "_canonical_training_plan"):
        return source._canonical_training_plan
    source_id = getattr(source, "pk", None) or getattr(source, "id", None)
    profile_id = profile.get("id") if isinstance(profile, dict) else profile.pk
    enrolment_id = (
        profile.get("enrolment_id") if isinstance(profile, dict)
        else profile.enrolment_id
    )
    if source_id is None or enrolment_id != source_id:
        raise ValueError("The learner profile does not own this enrolment source.")
    using = getattr(getattr(profile, "_state", None), "db", None) or "enrolment"
    with connections[using].cursor() as cursor:
        cursor.execute('''
            WITH placements AS (
                SELECT plan_module.curriculum_module_id AS module_id,
                       plan_week.curriculum_week_id AS week_id,
                       plan_component.curriculum_component_id AS component_id,
                       min(plan_module.position) AS module_position,
                       min(plan_week.position) AS week_position,
                       min(plan_component.position) AS component_position
                FROM "Learner".learner_training_plan_modules plan_module
                JOIN "Learner".learner_training_plan_weeks plan_week
                  ON plan_week.plan_module_id=plan_module.id
                JOIN "Learner".learner_training_plan_components plan_component
                  ON plan_component.plan_week_id=plan_week.id
                WHERE plan_module.learner_id=%s
                  AND plan_module.curriculum_module_id IS NOT NULL
                  AND plan_week.curriculum_week_id IS NOT NULL
                  AND plan_component.curriculum_component_id IS NOT NULL
                GROUP BY plan_module.curriculum_module_id,
                         plan_week.curriculum_week_id,
                         plan_component.curriculum_component_id
            ), unambiguous AS (
                SELECT component_id,min(module_id) AS module_id,
                       min(week_id) AS week_id,min(module_position) AS module_position,
                       min(week_position) AS week_position,
                       min(component_position) AS component_position
                FROM placements
                GROUP BY component_id
                HAVING count(*)=1
            ), module_weeks AS (
                SELECT plan_module.curriculum_module_id AS module_id,
                       plan_week.curriculum_week_id AS week_id,
                       min(plan_module.position) AS module_position,
                       min(plan_week.position) AS week_position
                FROM "Learner".learner_training_plan_modules plan_module
                LEFT JOIN "Learner".learner_training_plan_weeks plan_week
                  ON plan_week.plan_module_id=plan_module.id
                WHERE plan_module.learner_id=%s
                  AND plan_module.curriculum_module_id IS NOT NULL
                GROUP BY plan_module.curriculum_module_id,
                         plan_week.curriculum_week_id
            )
            SELECT module_weeks.module_id,module.title,module_weeks.week_id,week.title,
                   unambiguous.component_id
            FROM module_weeks
            LEFT JOIN curriculum.modules module
              ON module.module_catalogue_id=module_weeks.module_id
            LEFT JOIN curriculum.weeks week
              ON week.id=module_weeks.week_id
            LEFT JOIN unambiguous
              ON unambiguous.module_id=module_weeks.module_id
             AND unambiguous.week_id=module_weeks.week_id
            ORDER BY module_weeks.module_position,module_weeks.module_id,
                     module_weeks.week_position,module_weeks.week_id,
                     unambiguous.component_position,unambiguous.component_id
        ''', [profile_id, profile_id])
        rows = cursor.fetchall()

    modules = {}
    weeks = {}
    for module_id, module_title, week_id, week_title, component_id in rows:
        module = modules.setdefault(module_id, {
            "moduleId": _s(module_id), "moduleTitle": _s(module_title), "weeks": [],
        })
        if not week_id:
            continue
        key = (module_id, week_id)
        week = weeks.get(key)
        if week is None:
            week = {"weekId": _s(week_id), "weekTitle": _s(week_title), "components": []}
            weeks[key] = week
            module["weeks"].append(week)
        if component_id:
            week["components"].append({"componentId": _s(component_id)})
    plan = list(modules.values())
    source._canonical_training_plan = plan
    return plan


def _error(message, status):
    return JsonResponse({"error": message}, status=status)


def _canonical_free_course_assignment_ids(learner):
    """Canonical assignment ids for one enrolment row, in official order."""
    try:
        profile = canonical_learner(
            _s(getattr(learner, "learner_type", "")).lower(),
            learner.pk,
        )
    except LearnerProfile.DoesNotExist:
        return []
    return assigned_course_ids(profile)


def _canonical_free_course_assignment_version(learner, course_ids):
    """Version token bound to the canonical learner identity."""
    try:
        profile = canonical_learner(
            _s(getattr(learner, "learner_type", "")).lower(),
            learner.pk,
        )
    except LearnerProfile.DoesNotExist:
        return ""
    return assignment_version(profile.pk, course_ids)


def _canonical_free_course_assignments(learner, course_ids=None):
    """Learning Plan read shape backed by the canonical assignment table.

    ``addedAt`` remains as an empty compatibility field because
    ``Learner.learner_free_courses`` has no assignment timestamp. Titles never
    fall back to a copied title or legacy enrolment JSON.
    """
    if course_ids is None:
        course_ids = _canonical_free_course_assignment_ids(learner)
    if not course_ids:
        return []
    from curriculum_api.catalogue.infrastructure import free_course_rows as free_course_catalogue

    rows = free_course_catalogue.courses(
        course_ids=course_ids,
        columns=["id", "course_name"],
    )
    names = {_s(row.get("id")): _s(row.get("course_name")) for row in rows}
    return [
        {
            "freeCourseId": course_id,
            "courseName": names.get(course_id, ""),
            "addedAt": "",
            **({"unavailable": True} if course_id not in names else {}),
        }
        for course_id in course_ids
    ]


def _validate_free_course_assignment_snapshot(learner, value):
    """Allow the legacy Learning Plan payload only as a canonical no-op.

    The Learning Plan UI historically posts its full ``freeCourses`` list on
    every module save. That field is no longer an assignment write contract:
    canonical writes need their own validated and authorised endpoint. An
    identical ordered snapshot remains compatible; a changed, stale or
    malformed snapshot fails before either assignment store is written.
    """
    if not isinstance(value, list):
        return _error("freeCourses must be a list.", 400)

    requested_ids = []
    seen = set()
    for item in value:
        if not isinstance(item, dict):
            return _error("Every Free Course assignment needs a freeCourseId.", 400)
        course_id = _s(item.get("freeCourseId"))
        if not course_id:
            return _error("Every Free Course assignment needs a freeCourseId.", 400)
        if course_id in seen:
            return _error("Free Course assignments must not contain duplicates.", 400)
        seen.add(course_id)
        requested_ids.append(course_id)

    try:
        canonical_ids = _canonical_free_course_assignment_ids(learner)
    except DatabaseError:
        return _error("Could not verify the learner's Free Course assignments.", 503)
    if requested_ids != canonical_ids:
        return _error(
            "Free Course assignments cannot be changed through Learning Plan.",
            409,
        )
    return None




def _hours(value):
    """total_otjh is numeric in Postgres; JSON needs a float (0.0 when unset)."""
    return float(value) if value is not None else 0.0


def _iso_day(value):
    """A date column as YYYY-MM-DD; "" when the module has no window set.

    The column is a real `date`, but psycopg hands back a datetime on some
    drivers and the older rows were written as text — so anything date-like is
    reduced to its first ten characters rather than assumed.
    """
    if value in (None, ""):
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return _s(value)[:10]


def _parse_day(value):
    """A learner date column as a real ``date``, or None.

    ``Created_users`` stores these as free text, so they arrive in whatever
    shape was written -- ISO from the newer forms, DD/MM/YYYY from the older
    ones. Anything unparseable is None rather than a guess: the caller's
    fallback (show no projected meetings) is safer than a wrong window.
    """
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _s(value).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _module_payload(row, owner=None):
    return {
        "moduleId": _s(row.get("module_catalogue_id")),
        "moduleTitle": _s(row.get("title")) or _s(row.get("module_catalogue_id")),
        "groupName": _s(row.get("group_name")),
        "programmeId": _s(row.get("programme_id")),
        "programmeName": _s(row.get("programme_name")),
        "hours": (planned_hours('', row, owner) if owner is not None
                  and row.get('source_type') == 'mba-legacy' else _hours(row.get("total_otjh"))),
        # When this module is delivered, per the curriculum tree. Not editable
        # from the plan — see the module header.
        "startDate": _iso_day(row.get("start_date")),
        "endDate": _iso_day(row.get("end_date")),
        "learnerRosterMode": _s(row.get("learner_roster_mode")) or "inherited",
        "isFreeCourse": _s(row.get("source_type")) == 'free_course',
    }


#: The canonical curriculum.modules table has no deletion marker (deleted_at
#: and is_programme_deleted were removed) and stores placement names only by
#: id, so every module row is offerable and names are read through the ids.
_LIVE_MODULE_SQL = f"""
    SELECT m.module_catalogue_id, m.title, m.programme_id, {module_placement_names_sql('m')},
           {module_expected_otjh_sql('m')} AS total_otjh,
           (SELECT COUNT(*) FROM curriculum.weeks w WHERE w.module_catalogue_id=m.module_catalogue_id AND {visible_week_sql('w')}) AS weeks_number,
           m.source_type, m.sessions_number, m.start_date, m.end_date, m.learner_roster_mode
    FROM curriculum.modules m
    WHERE TRUE
"""


def _programme_modules(programme, programme_id="", *, owner=None):
    """Every module on this programme, whichever group teaches it.

    ``programme_id``, when the learner's placement holds one, decides alone: a
    renamed programme keeps its id, and the old name may by then be another
    programme's.
    """
    programme_id = _s(programme_id)
    if programme_id:
        where, params = "AND programme_id = %s", [programme_id]
    elif programme:
        where, params = f"AND ({programme_name_sql('modules')} = %s OR programme_id = %s)", [programme, programme]
    else:
        return []
    return [
        _module_payload(r, owner)
        for r in _rows(
            _LIVE_MODULE_SQL + f"""
              {where}
            ORDER BY group_name, title
            """,
            params,
        )
    ]


def _all_modules(*, owner=None):
    """The whole catalogue, every programme.

    The picker offers all of it, so the plan is validated against all of it too
    — a module the client could choose has to be a module the server accepts.
    """
    return [
        _module_payload(r, owner)
        for r in _rows(_LIVE_MODULE_SQL + " ORDER BY programme_name, group_name, title", [])
    ]


def _modules_by_id(module_ids, *, using="default", owner=None):
    """Live catalogue rows for specific module ids, whatever programme they sit on.

    ``_programme_modules`` is scoped to the learner's own programme, so a module
    authored without a programme (or borrowed from another one) finds no match
    there and would fall back to the plan's saved snapshot -- showing whatever
    hours were stored when the plan was agreed, typically 0h, instead of the
    module's real ``total_otjh``. Looking the ids up directly keeps those rows
    live like every other row on the plan.
    """
    ids = [i for i in dict.fromkeys(_s(i) for i in module_ids) if i]
    if not ids:
        return {}
    rows = _rows(
        _LIVE_MODULE_SQL + " AND module_catalogue_id = ANY(%s)",
        [ids],
        using=using,
    )
    return {m["moduleId"]: m for m in (_module_payload(r, owner) for r in rows) if m["moduleId"]}


class CanonicalTrainingPlanIdentityError(RuntimeError):
    """The enrolment row cannot be mapped to exactly one canonical learner."""


def canonical_planned_modules(learner):
    """Return current document modules from normalized learner ownership only.

    The order is the saved normalized position.  An explicit empty plan stays
    empty, and an absent/ambiguous identity is an error rather than permission
    to refill ownership from enrolment JSON or a group preset.
    """
    learner_id = getattr(learner, "pk", None) or getattr(learner, "id", None)
    profile_ids = list(
        LearnerProfile.objects.using(TRAINING_PLAN_DATABASE)
        .filter(enrolment_id=learner_id)
        .values_list("id", flat=True)[:2]
    )
    if len(profile_ids) != 1:
        raise CanonicalTrainingPlanIdentityError(
            "The learner does not have one canonical Training Plan identity."
        )
    profile = {"id": profile_ids[0], "enrolment_id": learner_id}
    plan = install_canonical_training_plan_module_ids(learner, profile)
    module_ids = [
        _s(entry.get("moduleId"))
        for entry in plan
        if isinstance(entry, dict) and _s(entry.get("moduleId"))
    ]
    catalogue = _modules_by_id(module_ids, using=TRAINING_PLAN_DATABASE, owner=_hours_owner(learner))
    modules = [catalogue[module_id] for module_id in module_ids if module_id in catalogue]
    return planned_modules(modules, learner_type(learner, profile))


def read_aptem_subject_rows(learner):
    """Live curriculum modules for the subjects an imported learner is enrolled
    in via Aptem, keyed by module id.

    Learners imported from the Aptem snapshot (``enrolment."Created_users"`` rows
    carrying an ``aptem_id``) had their subjects injected through
    ``"Last_audit".group_learners`` and never written to the plan column, so the
    learning-plan modal showed one module -- or none -- while the learner's own
    My Learning page listed every subject they are actually taught.

    Their subjects are group memberships in the audit mirror, matched to the
    authoring catalogue on title: the two systems share no module ids, and the
    import reused the subject name verbatim. Matching is case/whitespace
    insensitive, and a title with no live module is skipped rather than guessed
    at. Programme is deliberately NOT filtered on -- these modules are routinely
    filed under a different programme name ("Marketing Manager" vs "Marketing
    Manager Level 6") than the learner sits on, which is precisely why the
    programme-scoped picker never offered them.

    The audit database is optional. An unavailable mirror leaves the stored
    plan readable.
    """
    aptem_id = _s(getattr(learner, "aptem_id", ""))
    if not aptem_id:
        return []
    try:
        with _audit_connection().cursor() as cursor:
            cursor.execute(
                'SELECT g.group_name FROM "Last_audit".group_learners gl '
                'JOIN "Last_audit".groups g ON g.group_id = gl.group_id '
                'JOIN "Last_audit".learners l ON l.learner_id = gl.learner_id '
                'WHERE l.aptem_id = %s',
                [aptem_id],
            )
            titles = [_s(row[0]) for row in cursor.fetchall() if _s(row[0])]
    except Exception:
        logger.warning("Could not read Last_audit subjects for learner %s.", getattr(learner, "pk", "?"))
        return []
    if not titles:
        return []
    return _rows(
        _LIVE_MODULE_SQL + " AND lower(btrim(title)) = ANY(%s)",
        [[t.strip().lower() for t in dict.fromkeys(titles)]],
    )


def _aptem_subject_modules(learner):
    rows = read_aptem_subject_rows(learner)
    return {m["moduleId"]: m for m in (_module_payload(r, _hours_owner(learner)) for r in rows) if m["moduleId"]}


def _programmes(modules):
    """The programmes to choose between, each with how many modules it offers.

    Derived from the catalogue rather than queried separately, so the picker can
    never list a programme whose modules it would then fail to show.
    """
    counts, names = {}, {}
    for module in modules:
        key = module["programmeId"] or module["programmeName"]
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        names.setdefault(key, module["programmeName"] or key)
    return [
        {"programmeId": key, "programmeName": names[key], "moduleCount": counts[key]}
        for key in sorted(counts, key=lambda k: names[k].lower())
    ]


def learner_programme_modules(learner):
    """`_programme_modules` for one learner, by their placement's programme id."""
    programme_id = placement_ids(learner)["programme_id"]
    return _programme_modules("", programme_id, owner=_hours_owner(learner)) if programme_id else []


def _hours_owner(learner):
    return {'start_date': _parse_day(getattr(learner, 'start_date', None)),
            'programme': _s(learner.programme)}


def _cohort_kwargs(learner, ids):
    """The cohort a name lookup narrows to; nothing when the group id decides."""
    if _s(ids.get("group_id")):
        return {}
    cohort, cohort_id = _s(getattr(learner, "cohort", "")), _s(ids.get("cohort_id"))
    kwargs = {}
    if cohort:
        kwargs["cohort"] = cohort
    if cohort_id:
        kwargs["cohort_id"] = cohort_id
    return kwargs


def learner_group_module_ids(learner):
    """`_group_module_ids` for one learner, by their placement's group id."""
    group_id = placement_ids(learner)["group_id"]
    return _group_module_ids("", "", group_id=group_id) if group_id else []


def _saved_modules(learner):
    """The plan already stored on the learner, if any."""
    return stored_training_plan(learner)


def _orphan_module(entry):
    """A saved module with no catalogue match, in the standard shape.

    Covers two cases: a module retired from the programme since the plan was
    saved, and plans written by the earlier wizard, whose entries carry
    weeks/components and no hours. Flagged so the UI can mark it.
    """
    return {
        "moduleId": _s(entry.get("moduleId")),
        "moduleTitle": _s(entry.get("moduleTitle")) or _s(entry.get("moduleId")),
        "groupName": _s(entry.get("groupName")),
        "programmeName": _s(entry.get("programmeName")),
        "hours": float(entry.get("hours") or 0),
        # The saved snapshot is the only window left for a module that is gone.
        "startDate": _iso_day(entry.get("startDate")),
        "endDate": _iso_day(entry.get("endDate")),
        "orphaned": True,
        "isFreeCourse": entry.get('isFreeCourse') is True,
    }


def _meetings(learner):
    """The learner's recurring Reviews, as plan rows with their own OTJ hours.

    A Review that Curriculum has flagged ``counts_towards_otjh`` is off-the-job
    training the same way a module is, so the plan has to show it or its total
    understates the commitment. They are a SEPARATE list rather than extra
    module rows: a module is taught content chosen per learner and editable
    here, while these are generated by the Review Engine from the programme's
    own templates and the learner's start date -- nothing on this screen can
    add or remove one. See curriculum_api.review_otjh.

    Reviews belong to the PROGRAMME, so the programme id is resolved from the
    learner's own ``programme`` and never from the modules on the plan. Those
    are two different things: a plan may hold modules borrowed from another
    programme (the picker allows it deliberately), and a group's modules may
    carry a different programme id again -- resolving from either would give a
    learner whichever programme's Reviews their module list happened to name.

    Returns ``(rows, reason)``. ``reason`` is "" when rows were produced, and
    otherwise says WHY there are none -- the table renders either way, because
    an empty table that explains itself is readable and a vanished one is
    indistinguishable from a broken feature. Configuring a Review's hours is a
    setup step someone is part-way through, so "no Review on this programme
    counts towards OTJH yet" is the single most useful thing this screen can
    say; hiding the table leaves them with nothing to act on.

    Never fatal: a plan that cannot reach Curriculum still shows its modules.
    """
    import curriculum_api.review_management.application.otjh_queries as review_application_otjh_queries

    from coach_api.review_sources import source_for_learner, review_profile_for_source
    if source_for_learner(learner, None).kind == "aptem":
        from coach_api.migrated_otjh import planned_meetings
        try:
            profile = review_profile_for_source(learner)
            if profile is None:
                return [], "unavailable"
            start, end = _parse_day(learner.start_date), _parse_day(learner.end_date)
            if not start or not end:
                return [], "no-dates"
            rows = planned_meetings(profile, start, end)
            return rows, "" if rows else "no-otjh-reviews"
        except DatabaseError:
            logger.exception("learning_plan: could not resolve migrated review hours")
            return [], "unavailable"

    try:
        programme_id = placement_ids(learner)["programme_id"]
    except Exception:
        logger.exception(
            "learning_plan: could not resolve the Curriculum programme for learner %s", learner.pk,
        )
        return [], "unavailable"
    # The learner's programme is not configured in Curriculum, so it has no
    # Review templates to project. Not an error: not every programme runs
    # Reviews, and inventing a programme id here would show another one's.
    if not programme_id:
        return [], "no-programme"

    from coach_api.timetable.application.review_events import (
        resolve_review_anchor_date, resolve_schedule_window,
    )

    # Use the same personal anchor and bounds as the learner/coach calendars.
    # The general programme dates can predate this learner's own enrolment.
    source_rows = {learner.pk: learner}
    start_date, _ = resolve_review_anchor_date(learner.pk, {}, source_rows)
    window_start, end_date = resolve_schedule_window(
        learner.pk, {}, source_rows, prefer_learner_dates=True,
    )
    if not start_date or not window_start or not end_date or end_date <= start_date:
        return [], "no-dates"

    try:
        rows = review_application_otjh_queries.planned_meetings(
            programme_id,
            learner.pk,
            _s(learner.programme_status),
            start_date,
            window_start,
            end_date,
        )
    except Exception:
        logger.exception("learning_plan: could not resolve review meetings for learner %s", learner.pk)
        return [], "unavailable"

    if rows:
        return rows, ""
    # The programme resolved and the learner has a window, so the only reasons
    # left are that no Review is flagged countsTowardsOtjh with hours on it, or
    # that none is eligible for this learner's status. Distinguishing the two
    # costs a second pass over the same templates and tells the reader which
    # thing to go and fix.
    try:
        has_otjh_template = bool(review_application_otjh_queries.otjh_template_rows(programme_id))
    except Exception:
        logger.exception(
            "learning_plan: could not inspect review templates for learner %s", learner.pk,
        )
        return [], "unavailable"
    return [], "not-eligible" if has_otjh_template else "no-otjh-reviews"


def _totals(modules, meetings=None, *, kind='commercial'):
    """Plan totals. Module hours and meeting hours are reported separately as
    well as combined, so the modal can show each table its own subtotal and
    still print one figure for the whole commitment."""
    core_modules = [module for module in modules if not module.get('isFreeCourse')]
    free_courses = [module for module in modules if module.get('isFreeCourse')]
    module_hours = total_hours(m.get('hours') for m in core_modules)
    free_hours = round(sum(float(m.get('hours') or 0) for m in free_courses), 2)
    planned_free_hours = free_hours
    meeting_hours = round(sum(float(m.get("hours") or 0) for m in (meetings or [])), 2)
    return {
        "moduleCount": len(core_modules),
        "moduleHours": module_hours,
        "freeCourseCount": len(free_courses),
        "freeCourseHours": free_hours,
        "plannedFreeCourseHours": planned_free_hours,
        "meetingCount": len(meetings or []),
        "meetingHours": meeting_hours,
        "totalHours": total_hours([module_hours, meeting_hours]),
    }


def _plan_titles(plan):
    """The legacy comma-joined title columns, rebuilt from a structured plan.

    ``Created_users`` carries Modules/Weeks/Components as free text alongside
    the structured jsonb, and ``mappers._legacy_plan_from_csv`` still reads them
    for a learner whose plan predates the structured format. They hold *titles*
    joined with ", ", with "module · week · component" hierarchy -- so they are
    rebuilt in that shape here rather than as ids, which would silently make the
    legacy reader reconstruct a plan of id-shaped module names.
    """
    modules, weeks, components = [], [], []
    for module in plan or []:
        if not isinstance(module, dict):
            continue
        module_title = _s(module.get("moduleTitle"))
        if module_title:
            modules.append(module_title)
        for week in module.get("weeks") or []:
            if not isinstance(week, dict):
                continue
            week_title = _s(week.get("weekTitle"))
            if week_title:
                weeks.append(f"{module_title} · {week_title}" if module_title else week_title)
            for component in week.get("components") or []:
                if not isinstance(component, dict):
                    continue
                component_title = _s(component.get("componentTitle"))
                if not component_title:
                    continue
                parts = [p for p in (module_title, week_title, component_title) if p]
                components.append(" · ".join(parts))
    return ", ".join(modules), ", ".join(weeks), ", ".join(components)


def sync_learning_plan_mirror(source, *, strict=False):
    """Project canonical ownership to legacy compatibility fields.

    The historical name is retained for operational callers, but the direction
    is intentionally one-way: normalized rows are read and compatibility JSON
    plus title summaries are derived from them. Legacy JSON is never accepted
    as input and can therefore never overwrite canonical ownership.
    """

    if source is None or not getattr(source, "pk", None):
        return 0

    try:
        profile = _canonical_profile_for(source)
        if profile is None:
            raise TrainingPlanConflict(
                "canonical_learner_profile_required",
                "The learner has no canonical owner to project.",
                details={"enrolmentId": source.pk},
            )
        snapshot = training_plan_snapshot(
            profile.id, using=TRAINING_PLAN_DATABASE
        )
        projection = _compatibility_projection(snapshot.plan)
        _write_compatibility_projection(source, projection)
    except (DatabaseError, TrainingPlanWriteError):
        if strict:
            raise
        logger.exception(
            "sync_learning_plan_mirror: could not project canonical plan for learner %s",
            getattr(source, "pk", None),
        )
        return 0
    return len(snapshot.plan)


def _canonical_profile_for(learner):
    """Resolve the canonical learner owner through the exact enrolment link."""
    return (
        LearnerProfile._base_manager.using(TRAINING_PLAN_DATABASE)
        .only("id", "enrolment_id")
        .filter(enrolment_id=learner.pk)
        .first()
    )


def _is_current_curriculum_row(row):
    return _s(getattr(row, "status", "")).casefold() != "inactive"


def _canonical_tree_for_modules(module_ids):
    """Expand an ordered module selection into the current Curriculum tree.

    The reconciliation service independently validates every relationship
    again after it acquires the learner lock.
    """
    module_ids = tuple(module_ids)
    modules = ModuleAuthoringModule._base_manager.using(
        TRAINING_PLAN_DATABASE
    ).in_bulk(module_ids)
    missing = [module_id for module_id in module_ids if module_id not in modules]
    if missing:
        raise TrainingPlanValidationError(
            "unknown_curriculum_assignment",
            "One or more requested Curriculum modules do not exist.",
            details={"moduleIds": missing, "weekIds": [], "componentIds": []},
        )

    weeks = list(
        ModuleAuthoringWeek._base_manager.using(TRAINING_PLAN_DATABASE)
        .filter(module_catalogue_id__in=module_ids)
        .only("id", "module_catalogue_id", "display_order", "week_number", "status")
        .order_by("module_catalogue_id", "display_order", "week_number", "id")
    )
    weeks = [row for row in weeks if _is_current_curriculum_row(row)]
    week_ids = [row.id for row in weeks]
    components = list(
        ModuleAuthoringComponent._base_manager.using(TRAINING_PLAN_DATABASE)
        .filter(week_id__in=week_ids, module_catalogue_id__in=module_ids)
        .only("id", "week_id", "module_catalogue_id", "display_order", "status")
        .order_by("module_catalogue_id", "week_id", "display_order", "id")
    ) if week_ids else []
    components = [row for row in components if _is_current_curriculum_row(row)]

    weeks_by_module = {}
    for week in weeks:
        weeks_by_module.setdefault(week.module_catalogue_id, []).append(week)
    components_by_week = {}
    for component in components:
        components_by_week.setdefault(component.week_id, []).append(component)

    return [
        {
            "moduleId": module_id,
            "weeks": [
                {
                    "weekId": week.id,
                    "components": [
                        {"componentId": component.id}
                        for component in components_by_week.get(week.id, [])
                    ],
                }
                for week in weeks_by_module.get(module_id, [])
            ],
        }
        for module_id in module_ids
    ]


def _editor_authorization(request, profile, enrolment_id):
    account = getattr(request, "login_account", None)
    role = _s(getattr(account, "role", "")).casefold()
    if role == "learner":
        try:
            owns_source = int(getattr(account, "subject_id", 0)) == int(enrolment_id)
        except (TypeError, ValueError):
            owns_source = False
        if not owns_source:
            raise TrainingPlanAuthorizationError(
                "learner_access_denied",
                "The caller is not authorized to modify this learner's Training Plan.",
            )
        return TrainingPlanAuthorization.for_learner(profile.id)
    if role in {"staff", "admin"}:
        return TrainingPlanAuthorization.for_staff()
    raise TrainingPlanAuthorizationError(
        "authorization_required",
        "An authenticated learner owner or staff member is required.",
    )


def _in_bulk_columns(model, ids, fields, chunk_size=200):
    """in_bulk over the Training Plan database, loading only ``fields``, in chunks."""
    unique_ids = list(dict.fromkeys(ids))
    rows = {}
    manager = model._base_manager.using(TRAINING_PLAN_DATABASE)
    for start in range(0, len(unique_ids), chunk_size):
        rows.update(manager.only(*fields).in_bulk(unique_ids[start:start + chunk_size]))
    return rows


def _compatibility_projection(canonical_plan):
    """Derive legacy JSON and title summaries from canonical assignments only."""
    module_ids = [row["moduleId"] for row in canonical_plan]
    week_ids = [
        week["weekId"] for module in canonical_plan for week in module.get("weeks", [])
    ]
    component_ids = [
        component["componentId"]
        for module in canonical_plan
        for week in module.get("weeks", [])
        for component in week.get("components", [])
    ]
    module_payloads = _modules_by_id(module_ids, using=TRAINING_PLAN_DATABASE)
    # Only the columns the projection reads, a page of ids at a time. Loading
    # whole component rows (their authored content included) for a large plan
    # in one statement hit the statement timeout, so that learner's legacy
    # mirror could never be refreshed.
    weeks = _in_bulk_columns(ModuleAuthoringWeek, week_ids, ("id", "title", "week_number"))
    components = _in_bulk_columns(
        ModuleAuthoringComponent, component_ids, ("id", "title", "type", "expected_otjh"),
    )
    missing = {
        "moduleIds": [value for value in module_ids if value not in module_payloads],
        "weekIds": [value for value in week_ids if value not in weeks],
        "componentIds": [value for value in component_ids if value not in components],
    }
    if any(missing.values()):
        raise TrainingPlanConflict(
            "canonical_projection_unavailable",
            "The canonical Training Plan could not be projected safely.",
            details=missing,
        )

    projection = []
    for module in canonical_plan:
        projected_weeks = []
        for week in module.get("weeks", []):
            week_row = weeks[week["weekId"]]
            projected_components = []
            for component in week.get("components", []):
                component_row = components[component["componentId"]]
                projected_components.append({
                    "componentId": component_row.id,
                    "componentTitle": _s(component_row.title) or _s(component_row.type) or "Activity",
                    "type": _s(component_row.type),
                    "expectedOtjh": float(component_row.expected_otjh or 0),
                })
            projected_weeks.append({
                "weekId": week_row.id,
                "weekTitle": _s(week_row.title) or f"Week {week_row.week_number}",
                "components": projected_components,
            })
        projection.append({
            **module_payloads[module["moduleId"]],
            "weeks": projected_weeks,
        })
    return projection


def _write_compatibility_projection(learner, projection):
    """Update only derived compatibility fields on the editor connection."""
    modules_csv, weeks_csv, components_csv = _plan_titles(projection)
    plan_field = "training_plan" if learner_type(learner) == "commercial" else "learning_plan"
    updated = (
        EnrolmentUser.all_learners.using(TRAINING_PLAN_DATABASE)
        .filter(pk=learner.pk)
        .update(**{
            plan_field: projection,
            "modules": modules_csv,
            "weeks": weeks_csv,
            "components": components_csv,
        })
    )
    if updated != 1:
        raise TrainingPlanConflict(
            "compatibility_projection_not_saved",
            "The compatibility Training Plan projection could not be saved.",
        )


def _invalidate_training_plan_caches(learner, *, reason="training-plan-editor"):
    """Invalidate plan-dependent caches only after the transaction commits."""
    try:
        from .subject_cache import bump_learners
        from .read_model import enqueue_learner_home_refresh

        bump_learners([learner.pk], using=TRAINING_PLAN_DATABASE)
        enqueue_learner_home_refresh(
            learner_type(learner), learner.pk,
            reason=reason, using=TRAINING_PLAN_DATABASE,
        )
    except Exception:
        logger.exception(
            "learning_plan: cache invalidation failed for learner %s", learner.pk
        )


def _requested_canonical_plan(current_plan, module_ids):
    """Keep retained canonical branches verbatim and hydrate only new modules."""
    current_by_id = {row["moduleId"]: row for row in current_plan}
    missing = [module_id for module_id in module_ids if module_id not in current_by_id]
    additions = {
        row["moduleId"]: row for row in _canonical_tree_for_modules(missing)
    } if missing else {}
    return [current_by_id.get(module_id) or additions[module_id] for module_id in module_ids]


def reconcile_canonical_module_selection(
    learner,
    module_ids,
    *,
    authorization,
    expected_version=None,
    reorder=False,
    reason="training-plan-mutation",
):
    """Reconcile normalized ownership without writing retired JSON columns.

    The third return value retains the adapter's tuple contract; it is the
    canonical tree, not a rehydration of historical Curriculum placements.
    """
    profile = _canonical_profile_for(learner)
    if profile is None:
        raise TrainingPlanConflict(
            "canonical_learner_profile_required",
            "The learner does not yet have a canonical profile to own the Training Plan.",
            details={"enrolmentId": learner.pk},
        )
    with transaction.atomic(using=TRAINING_PLAN_DATABASE):
        snapshot = training_plan_snapshot(profile.id, using=TRAINING_PLAN_DATABASE)
        requested_plan = _requested_canonical_plan(snapshot.plan, tuple(module_ids))
        result = reconcile_training_plan(
            profile.id,
            requested_plan,
            authorization=authorization,
            expected_version=(
                expected_version
                if expected_version is not None
                else snapshot.plan_version
            ),
            reorder=reorder,
            using=TRAINING_PLAN_DATABASE,
        )
        if result.changed:
            transaction.on_commit(
                lambda: _invalidate_training_plan_caches(learner, reason=reason),
                using=TRAINING_PLAN_DATABASE,
            )
    return profile, result, list(result.plan)


def _legacy_serialize(learner):
    from .free_course_catalogue import builder_free_courses
    programme = _s(learner.programme)
    group = _s(learner.group)

    catalogue = learner_programme_modules(learner)
    by_id = {m["moduleId"]: m for m in catalogue}

    preset_ids = learner_group_module_ids(learner)
    preset = [by_id[i] for i in preset_ids if i in by_id]

    # A saved plan wins; an unsaved learner starts from their group's preset so
    # staff are editing something real rather than an empty list.
    saved = _saved_modules(learner)
    if saved is not None:
        # Re-read hours/titles from the catalogue so an edited module shows its
        # current values. Entries with no catalogue match are kept (the module
        # may have been retired) but normalised to the same shape — plans saved
        # by the older wizard carry weeks/components and no hours at all.
        # Modules on the plan that this programme's catalogue does not list --
        # authored without a programme, or borrowed from another one. They are
        # still live modules, so their hours and title come from master rather
        # than from the plan's saved snapshot.
        off_programme = _modules_by_id(
            (_s(m.get("moduleId")) for m in saved if _s(m.get("moduleId")) not in by_id),
            owner=_hours_owner(learner),
        )
        plan = [
            {**(by_id.get(_s(m.get("moduleId")))
                or off_programme.get(_s(m.get("moduleId")))
                or _orphan_module(m)),
             **({'assignmentMode': 'explicit'} if m.get('assignmentMode') == 'explicit' else {})}
            for m in saved
        ]
        # A module added to the group after this plan was agreed is still a
        # module the learner is now taught, so it joins their plan rather than
        # waiting for someone to notice and add it by hand. Appended, so the
        # order staff chose is untouched and the new arrival is the last row.
        #
        # Additive only: a module *dropped* from the group is left on the plan.
        # The plan records what was agreed and may already carry progress, so
        # taking a module away stays the deliberate per-learner act that the
        # removal confirmation in the modal guards.
        #
        # An empty plan is left empty. Emptying one is how staff say this
        # learner is taught none of their group's modules, and that reading has
        # to survive: re-filling it from the group would overturn the decision
        # and there would be no way to express it. The two cases are
        # indistinguishable in the stored plan, so the deliberate one wins.
        # Curriculum assignments also mark an explicit set, which must stay
        # limited to those modules even if the group later acquires others.
        planned = {_s(m.get("moduleId")) for m in plan}
        inherited = (
            [i for i in preset_ids if i in by_id and i not in planned]
            if plan and not any(m.get('assignmentMode') == 'explicit' for m in saved) else []
        )
        plan = plan + [dict(by_id[i], inherited=True) for i in inherited]
        # Subjects an Aptem-imported learner is taught that never reached their
        # plan column. Same additive contract as the group preset above: shown
        # so staff can see what the learner actually studies, flagged, and only
        # persisted if someone saves. An explicit curriculum assignment still
        # wins -- that marks a deliberately limited set.
        #
        # Unlike the group preset this also applies to an EMPTY plan: for these
        # learners an empty column means "nothing was ever imported here",
        # not "staff decided this learner is taught nothing".
        if not any(m.get('assignmentMode') == 'explicit' for m in saved):
            planned = {_s(m.get("moduleId")) for m in plan}
            plan = plan + [
                dict(module, fromAptem=True)
                for module_id, module in _aptem_subject_modules(learner).items()
                if module_id not in planned
            ]
    else:
        inherited = []
        # A learner with no saved plan at all still gets their imported
        # subjects, for the same reason -- their group preset is empty because
        # the Aptem import populated the audit mirror, not the curriculum group.
        aptem = _aptem_subject_modules(learner)
        preset_ids_set = {_s(m.get("moduleId")) for m in preset}
        plan = preset + [
            dict(module, fromAptem=True)
            for module_id, module in aptem.items() if module_id not in preset_ids_set
        ]

    chosen = {_s(m.get("moduleId")) for m in plan}
    everything = _all_modules(owner=_hours_owner(learner))
    meetings, meetings_reason = _meetings(learner)
    free_course_ids = _canonical_free_course_assignment_ids(learner)
    return {
        "learner": {
            "id": str(learner.id),
            "name": _s(learner.username),
            "programme": programme,
            **placement_payload(learner),
            "cohort": _s(learner.cohort),
            "group": group,
            "programmeStatus": _s(learner.programme_status),
            "learnerType": learner_type(learner),
        },
        "plan": plan,
        # Canonical relational assignments, deliberately outside
        # `plan`/`preset`/`totals` so they never touch hours or KSBs.
        "freeCourses": _canonical_free_course_assignments(learner, free_course_ids),
        "freeCourseAssignmentVersion": _canonical_free_course_assignment_version(
            learner, free_course_ids,
        ),
        "standaloneCourses": builder_free_courses(include_content=False, include_archived_flag=True),
        "preset": preset,
        # Anything in the catalogue not already on the plan, whichever programme
        # it belongs to. The picker defaults to the learner's own programme and
        # the rest are a dropdown away.
        "available": [m for m in everything if m["moduleId"] not in chosen],
        "programmes": _programmes(everything),
        "saved": saved is not None,
        # How many of the rows above arrived from the group since this plan was
        # last agreed. Non-zero means the plan on screen is ahead of the stored
        # one, so the modal can say so and offer to save it.
        "inheritedCount": len(inherited),
        # Generated by the Review Engine, not editable here -- see _meetings.
        "meetings": meetings,
        # Why `meetings` is empty, so the table can say so rather than vanish.
        "meetingsReason": meetings_reason,
        "totals": _totals(plan, meetings, kind=learner_type(learner)),
    }


def _serialize(learner, *, canonical_plan, plan_version):
    """Return the existing editor shape from canonical assignments only."""
    from .free_course_catalogue import builder_free_courses

    catalogue = learner_programme_modules(learner)
    by_id = {module["moduleId"]: module for module in catalogue}
    preset_ids = learner_group_module_ids(learner)
    preset = [by_id[module_id] for module_id in preset_ids if module_id in by_id]

    canonical_ids = [_s(module.get("moduleId")) for module in canonical_plan]
    off_programme = _modules_by_id(
        (module_id for module_id in canonical_ids if module_id not in by_id), owner=_hours_owner(learner)
    )
    plan = [
        by_id.get(module_id) or off_programme.get(module_id) or _orphan_module(module)
        for module_id, module in zip(canonical_ids, canonical_plan)
    ]

    chosen = {module["moduleId"] for module in plan}
    everything = _all_modules(owner=_hours_owner(learner))
    meetings, meetings_reason = _meetings(learner)
    free_course_ids = _canonical_free_course_assignment_ids(learner)
    return {
        "learner": {
            "id": str(learner.id),
            "name": _s(learner.username),
            "programme": _s(learner.programme),
            **placement_payload(learner),
            "cohort": _s(learner.cohort),
            "group": _s(learner.group),
            "programmeStatus": _s(learner.programme_status),
            "learnerType": learner_type(learner),
        },
        "plan": plan,
        "planVersion": plan_version,
        "freeCourses": _canonical_free_course_assignments(learner, free_course_ids),
        "freeCourseAssignmentVersion": _canonical_free_course_assignment_version(
            learner, free_course_ids,
        ),
        "standaloneCourses": builder_free_courses(include_content=False, include_archived_flag=True),
        # The preset remains an explicit editor convenience only. It is never
        # merged into the displayed or saved canonical plan automatically.
        "preset": preset,
        "available": [module for module in everything if module["moduleId"] not in chosen],
        "programmes": _programmes(everything),
        "saved": bool(plan),
        "inheritedCount": 0,
        "meetings": meetings,
        "meetingsReason": meetings_reason,
        "totals": _totals(plan, meetings, kind=learner_type(learner)),
    }


@ensure_csrf_cookie
# Saving the plan rewrites the learner's modules and can advance their
# programme; only the learner themselves or staff may write it. Reads stay open.
@learner_self_or_staff(kwarg="pk")
def learning_plan(request, pk):
    """GET the learner's plan (with preset + pickable modules), or PATCH to save."""
    try:
        learner = EnrolmentUser.all_learners.defer(
            "learning_plan", "training_plan", "modules", "weeks", "components"
        ).get(pk=pk)
    except EnrolmentUser.DoesNotExist:
        return _error("Learner not found.", 404)
    except DatabaseError as exc:
        logger.exception("learning_plan: lookup failed")
        return _error(f"Database error: {exc}", 502)

    if request.method == "GET":
        # Keep direct imports of the old view on the same canonical read path as
        # the URL.  The legacy serializer remains only for compatibility tests.
        return canonical_learning_plan(request, pk)

    if request.method in ("PATCH", "PUT"):
        # The public route already points at the canonical view. Keep direct
        # imports of this historical adapter safe as well: no caller can use it
        # to write JSON first or reconstruct normalized ownership from JSON.
        return canonical_learning_plan(request, pk)
    return _error("Method not allowed.", 405)

@ensure_csrf_cookie
@learner_self_or_staff(kwarg="pk")
def canonical_learning_plan(request, pk):
    """Read or reconcile the canonical learner Training Plan."""
    try:
        learner = EnrolmentUser.all_learners.using(
            TRAINING_PLAN_DATABASE
        ).defer("learning_plan", "training_plan", "modules", "weeks", "components").get(pk=pk)
    except EnrolmentUser.DoesNotExist:
        return _error("Learner not found.", 404)
    except DatabaseError:
        logger.exception("learning_plan: lookup failed")
        return _error("Could not read the learner.", 503)

    try:
        profile = _canonical_profile_for(learner)
        if request.method == "GET":
            if profile is None:
                canonical_plan = ()
                plan_version = empty_training_plan_version()
            else:
                snapshot = training_plan_snapshot(
                    profile.id, using=TRAINING_PLAN_DATABASE
                )
                canonical_plan = snapshot.plan
                plan_version = snapshot.plan_version
            return JsonResponse(_serialize(
                learner,
                canonical_plan=canonical_plan,
                plan_version=plan_version,
            ))

        if request.method not in ("PATCH", "PUT"):
            return _error("Method not allowed.", 405)

        try:
            payload = json.loads(request.body or b"{}")
        except ValueError as exc:
            raise TrainingPlanValidationError(
                "invalid_json", "Request body must be valid JSON."
            ) from exc
        editor_request = parse_training_plan_editor_request(payload)

        # Older clients may still send this read snapshot. It remains a strict
        # canonical no-op and never becomes an assignment source here.
        if "freeCourses" in payload:
            assignment_error = _validate_free_course_assignment_snapshot(
                learner, payload.get("freeCourses")
            )
            if assignment_error is not None:
                return assignment_error

        if profile is None:
            raise TrainingPlanConflict(
                "canonical_learner_profile_required",
                "The learner does not yet have a canonical profile to own the Training Plan.",
                details={"enrolmentId": learner.pk},
            )
        authorization = _editor_authorization(request, profile, learner.pk)

        _profile, result, _projection = reconcile_canonical_module_selection(
            learner,
            editor_request.module_ids,
            authorization=authorization,
            expected_version=editor_request.expected_plan_version,
            reorder=False,
            reason="training-plan-editor",
        )
        response_payload = _serialize(
            learner,
            canonical_plan=result.plan,
            plan_version=result.plan_version,
        )
        return JsonResponse(response_payload)
    except TrainingPlanWriteError as exc:
        return JsonResponse(
            exc.as_dict(), status=training_plan_editor_error_status(exc)
        )
    except DatabaseError:
        logger.exception("learning_plan: canonical editor failed")
        return _error("Could not save the learning plan.", 503)


# ---------------------------------------------------------------------------
# The same assignment read from the module's side
# ---------------------------------------------------------------------------
# One module, every learner — the inverse of the plan above, and what the Module
# builder's "Assign learners" picker writes. It is deliberately the *same*
# record: a tick here appends this module to that learner's plan on
# enrolment."Created_users", and an untick removes it. There is no separate
# module-roster table to drift out of step with the plans.
#
#     GET   /learner_api/module-learners/<module_id>/   -> {module, learners, totals}
#     PATCH /learner_api/module-learners/<module_id>/   -> save {learnerIds:[...]}
# ---------------------------------------------------------------------------

#: The columns the picker reports. Only these reach the client -- see
#: _learner_picker_row -- but the rows themselves are read whole; see
#: _picker_learners for why.
_PICKER_FIELDS = (
    "id", "username", "email", "learner_type",
    "programme", "cohort", "group", "programme_status",
    "learning_plan", "training_plan",
)


def _plan_field(learner):
    """Which column holds this learner's plan.

    Apprenticeships use "Learning_plan"; commercial learners use
    "Training_plan". This is retained for compatibility readers only; active
    assignment mutations use the normalized Training Plan writer.
    """
    return training_plan_field(learner)


def _plan_entries(learner):
    """The plan stored on this learner, from whichever column holds it."""
    return stored_training_plan(learner) or []








def effective_training_plan(learner, preset_cache=None):
    """Current normalized membership, failing closed on missing identity.

    ``preset_cache`` remains in the signature for API compatibility only. An
    empty normalized plan is authoritative and is never filled from presets,
    enrolment JSON or CSV snapshots.
    """
    if hasattr(learner, "_canonical_training_plan"):
        return list(learner._canonical_training_plan or [])
    enrolment_id = getattr(learner, "pk", None) or getattr(learner, "id", None)
    profiles = list(
        LearnerProfile._base_manager.using(TRAINING_PLAN_DATABASE)
        .filter(enrolment_id=enrolment_id)
        .values("id", "enrolment_id")[:2]
    )
    if len(profiles) != 1:
        learner._canonical_training_plan = []
        return []
    return list(install_canonical_training_plan_module_ids(learner, profiles[0]))


def _canonical_picker_plans(learners):
    profiles = dict(
        LearnerProfile._base_manager.using(TRAINING_PLAN_DATABASE)
        .filter(enrolment_id__in=[learner.pk for learner in learners])
        .values_list("enrolment_id", "id")
    )
    by_profile = {}
    for profile_id, module_id in (
        LearnerTrainingPlanModule._base_manager.using(TRAINING_PLAN_DATABASE)
        .filter(learner_id__in=profiles.values())
        .order_by("learner_id", "position", "id")
        .values_list("learner_id", "curriculum_module_id")
    ):
        by_profile.setdefault(profile_id, []).append(module_id)
    return {
        enrolment_id: by_profile.get(profile_id, [])
        for enrolment_id, profile_id in profiles.items()
    }


def _learner_picker_row(learner, module_id, canonical_plans):
    plan_ids = canonical_plans.get(learner.pk, [])
    assigned = module_id in plan_ids
    return {
        "id": str(learner.id),
        "name": _s(learner.username) or _s(learner.email) or f"Learner {learner.id}",
        "email": _s(learner.email),
        "learnerType": _s(learner.learner_type) or "apprenticeship",
        "programme": _s(learner.programme),
        "cohort": _s(learner.cohort),
        "group": _s(learner.group),
        "programmeStatus": _s(learner.programme_status),
        "assigned": assigned,
        # Retained for response compatibility. Canonical ownership never
        # infers an assignment from the learner's placement preset.
        "fromPreset": False,
        "moduleCount": len(plan_ids),
    }


def _module_facts(module):
    """The module being assigned to, for the picker's own header."""
    return {
        "moduleId": module["moduleId"],
        "moduleTitle": module["moduleTitle"],
        "programmeId": module["programmeId"],
        "programmeName": module["programmeName"],
        "groupName": module["groupName"],
        "hours": module["hours"],
        "startDate": module["startDate"],
        "endDate": module["endDate"],
    }


def _module_learners_payload(module, learners, canonical_plans):
    rows = [_learner_picker_row(learner, module["moduleId"], canonical_plans) for learner in learners]
    return {
        "module": _module_facts(module),
        "learners": rows,
        "totals": {
            "learnerCount": len(rows),
            "assignedCount": sum(1 for row in rows if row["assigned"]),
        },
    }


def _picker_learners():
    """Read both learner kinds without the retired plan projection columns."""
    return list(EnrolmentUser.all_learners.using(TRAINING_PLAN_DATABASE).defer(
        "learning_plan", "training_plan", "modules", "weeks", "components"
    ).order_by("username", "id"))


@ensure_csrf_cookie
# The whole learner directory with names and email addresses, and a write that
# changes what other people are taught. Staff/admin only, reads included.
@staff_only()
def module_learners(request, module_id):
    """GET who is assigned to this module, or PATCH to set the assignment."""
    module_id = _s(module_id)
    if not module_id:
        return _error("A module id is required.", 400)

    try:
        catalogue = {m["moduleId"]: m for m in _all_modules()}
    except DatabaseError as exc:
        logger.exception("module_learners: catalogue lookup failed")
        return _error(f"Database error: {exc}", 502)

    module = catalogue.get(module_id)
    if module is None:
        return _error(f"Module {module_id} is not in the module catalogue.", 404)

    if request.method == "GET":
        try:
            learners = _picker_learners()
            return JsonResponse(_module_learners_payload(
                module, learners, _canonical_picker_plans(learners)
            ))
        except DatabaseError as exc:
            logger.exception("module_learners: read failed")
            return _error(f"Database error: {exc}", 502)

    if request.method in ("PATCH", "PUT"):
        # Preserve the historical import name without preserving its retired
        # JSON-to-normalized mutation behavior.
        return canonical_module_learners(request, module_id)
    return _error("Method not allowed.", 405)

@ensure_csrf_cookie
@staff_only()
def canonical_module_learners(request, module_id):
    """Read or replace one module's canonical learner assignment set."""
    module_id = _s(module_id)
    if not module_id:
        return _error("A module id is required.", 400)
    try:
        module = {row["moduleId"]: row for row in _all_modules()}.get(module_id)
        if module is None:
            return _error(f"Module {module_id} is not in the module catalogue.", 404)
        learners = _picker_learners()
        canonical_plans = _canonical_picker_plans(learners)
    except DatabaseError:
        logger.exception("module_learners: canonical read failed")
        return _error("Could not read module assignments.", 503)

    if request.method == "GET":
        return JsonResponse(_module_learners_payload(module, learners, canonical_plans))
    if request.method not in ("PATCH", "PUT"):
        return _error("Method not allowed.", 405)
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return _error("Request body must be valid JSON.", 400)
    learner_ids = payload.get("learnerIds") if isinstance(payload, dict) else None
    if not isinstance(learner_ids, list):
        return _error("learnerIds must be a list.", 400)
    assigned_ids = {_s(value) for value in learner_ids if _s(value)}
    known_ids = {str(learner.id) for learner in learners}
    unknown = sorted(assigned_ids - known_ids)
    if unknown:
        return _error(f"Learner {unknown[0]} is not in the learner directory.", 400)

    changed = attempted = 0
    failed = []
    failure_message = ""
    for learner in learners:
        desired = list(canonical_plans.get(learner.pk, []))
        should_have = str(learner.pk) in assigned_ids
        if should_have == (module_id in desired):
            continue
        attempted += 1
        desired = (
            [*desired, module_id]
            if should_have
            else [value for value in desired if value != module_id]
        )
        try:
            _profile, result, _projection = reconcile_canonical_module_selection(
                learner,
                desired,
                authorization=TrainingPlanAuthorization.for_staff(),
                reason="module-learner-assignment",
            )
            changed += int(result.changed)
        except (TrainingPlanWriteError, DatabaseError):
            logger.exception(
                "module_learners: canonical save failed for learner %s", learner.pk
            )
            failed.append(str(learner.pk))
            failure_message = failure_message or "Unable to save one or more learner assignments."

    if attempted and len(failed) == attempted:
        return JsonResponse(
            {"error": failure_message, "failedIds": failed}, status=503
        )
    try:
        read_back = _picker_learners()
        return JsonResponse({
            **_module_learners_payload(
                module, read_back, _canonical_picker_plans(read_back)
            ),
            "changedCount": changed,
            "failedIds": failed,
            "failureMessage": failure_message,
        })
    except DatabaseError:
        logger.exception("module_learners: canonical read-back failed")
        return _error("Assignments were saved but could not be read back.", 503)


# ---------------------------------------------------------------------------
# Onboarding completion -> Delivery
# ---------------------------------------------------------------------------
# The three onboarding reviews are the gate into delivery. Once every one of them
# is signed by each party it needs, the learner has nothing left to complete, so
# the status moves itself on rather than waiting for someone to remember.
ONBOARDING_REVIEW_TYPES = ("eligibility-review", "workspace", "training-plan", "uln-privacy")

# Statuses a learner can be promoted *out of*. Anything else (Active, Completed,
# Withdrawn, On break) is a deliberate later state, so a late signature must not
# drag the learner backwards into Delivery.
PRE_DELIVERY_STATUSES = {"Fresh user", "Onboarding", "Ready to enrol", ""}


def _fully_signed(review):
    """Whether every party this review needs has signed it."""
    from .review_form import employer_signature_required

    if not review.form_completed:
        return False
    if not _s(review.learner_signature) or not _s(review.admin_signature):
        return False
    if employer_signature_required(review) and not _s(review.employer_signature):
        return False
    return True


def onboarding_complete(learner_kind, learner_id):
    """True when all three onboarding reviews are signed off by every party."""
    from .models import EnrolmentReview

    reviews = EnrolmentReview.objects.filter(
        learner_kind=learner_kind,
        enrolment_id=learner_id,
        review_type__in=ONBOARDING_REVIEW_TYPES,
    ).exclude(status="cancelled")

    signed = {
        _s(r.review_type) for r in reviews if _fully_signed(r)
    }
    return all(t in signed for t in ONBOARDING_REVIEW_TYPES)


def promote_learner_if_ready(learner_kind, learner_id):
    """Move one learner to Delivery if their onboarding reviews are all signed.

    The signature endpoint calls promote_to_delivery_if_ready() the moment the
    last signature lands, which covers the normal path. This is the safety net
    for everything else: reviews signed before that hook existed, or completed
    through another route. Reading a learner's record re-checks them, so a
    qualifying learner cannot stay stuck at Onboarding.

    Returns the new status when it changed, else None. Never raises.
    """
    try:
        # Commercial learners deliberately have no onboarding-review gate.
        if _s(learner_kind).casefold() == "commercial":
            return None
        if not onboarding_complete(learner_kind, learner_id):
            return None

        learner = EnrolmentUser.all_learners.filter(pk=learner_id).first()
        if learner is None:
            return None
        if _s(learner.programme_status) not in PRE_DELIVERY_STATUSES:
            return None

        learner.programme_status = DELIVERY_PROGRAMME_STATUS
        learner.save(update_fields=["programme_status"])
        return DELIVERY_PROGRAMME_STATUS
    except DatabaseError:
        logger.exception("promote_learner_if_ready: failed for %s/%s", learner_kind, learner_id)
        return None


def promote_to_delivery_if_ready(review):
    """Move a learner to Delivery once their onboarding reviews are all signed.

    Called after a signature is saved. Only ever moves a learner *forward* out of
    the pre-delivery statuses — a learner already Active, Completed or Withdrawn
    is left alone, so a late signature cannot drag them backwards.

    Returns the new status when it changed, else None. Never raises: a failure
    here must not fail the signature that triggered it.
    """
    try:
        # Commercial learners deliberately have no onboarding-review gate.
        if _s(getattr(review, "learner_kind", "")).casefold() == "commercial":
            return None
        if _s(review.review_type) not in ONBOARDING_REVIEW_TYPES:
            return None
        if not onboarding_complete(review.learner_kind, review.learner_id):
            return None

        learner = EnrolmentUser.all_learners.filter(pk=review.learner_id).first()
        if learner is None:
            return None
        if _s(learner.programme_status) not in PRE_DELIVERY_STATUSES:
            return None

        learner.programme_status = DELIVERY_PROGRAMME_STATUS
        learner.save(update_fields=["programme_status"])
        return DELIVERY_PROGRAMME_STATUS
    except DatabaseError:
        logger.exception("promote_to_delivery_if_ready: failed for review %s", review.pk)
        return None
