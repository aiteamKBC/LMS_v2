"""Read-only My Learning catalogue and owned, module-scoped material projection.

Initial reads aggregate narrow identity facts, never build learner-detail,
student-activity or dashboard responses. Global identity/lineage reconciliation
is deliberately separate from selected-module content loading.
"""
from collections import Counter, defaultdict
import logging
import re
from copy import copy
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import quote

from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.errors import safe_sqlstate
from login.permissions import learner_self_or_staff
from old_otjh.service import ServiceError
from old_otjh.repository import request_read_scope
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from curriculum_api.canonical_read_sql import module_expected_otjh_sql
from curriculum_api.catalogue.infrastructure.course_storage_reads import read_sql
from curriculum_api.catalogue.infrastructure.canonical_read_sql import current_status_sql

from .response_cache import cached_learner_read
from .weekly_read_cache import weekly_read_scope
from .subject_dates import schedule_read_scope
from . import canonical_learning as canonical
from .journal_sources import learner_journal_view, enabled as journal_enabled
from .learner_detail import SOURCE_MODELS
from .learning_plan import (
    effective_training_plan,
    install_canonical_training_plan_modules,
    request_preset_cache,
)
from .progress_rules import progress_counts_as_achieved
from .activity_requirements import has_required_hours, required_counts
from .legacy_planned_hours import is_imported_module, planned_hours
from .planned_module_metadata import with_legacy_targets
from .projection_performance import projection_stage, local_catalogue_trace
from .module_placement_sql import current_module_sql

# Created_users stores placement ids only. The programme/cohort/group names are
# EnrolmentUser properties resolved from the pk (_learner_placement_names), so
# they cannot be listed in .only(); load the concrete ids that placement_ids reads.
SOURCE_FIELDS = ('id', 'aptem_id', 'email', 'programme_id', 'cohort_id', 'group_id',
                 'learner_type', 'username')
UK = ZoneInfo('Europe/London')
logger = logging.getLogger(__name__)

# Verified Old LMS course and imported module identities for the historical Free
# courses in KBC-001336. The Marketing course uses its owned legacy identity
# when the standalone catalogue does not have an entry for it.
HISTORICAL_FREE_COURSE_DISPLAY_IDS = {
    ('legacy:89537', 'MOD-202608220A19E33C5552'): 'FREECOURSE-MM-MOD-202608220A19E33C5552',
    ('legacy:102420', 'MOD-20260822DE3E29E1444E'): 'legacy:102420',
}


def percent(done, total):
    from math import floor
    return floor(done / total * 10000 + .5) / 100 if total else 0


def free_course_representation_ids(cur, candidate_ids):
    """Return unambiguous canonical Free Course identities from ``candidate_ids``.

    My Courses receives ids from several generations of the learning-plan
    payload. A Free Course can therefore be represented by its course id or its
    canonical Free Course week id. The optional source-week provenance is not
    an operational identity, and titles are deliberately not considered.

    If an id also names a real ``curriculum.modules`` row, keep it in My
    Courses.  That fail-open-on-ambiguity rule prevents a legitimate programme
    module from disappearing just because a historical Free Course happens to
    share its identifier.
    """
    requested = list(dict.fromkeys(str(value) for value in candidate_ids if value))
    if not requested:
        return set()
    cur.execute('''WITH requested(id) AS (SELECT unnest(%s::text[])),
        free_identities(id) AS (
            SELECT course.id FROM curriculum.free_courses course
            JOIN requested ON requested.id=course.id
            UNION
            SELECT free_week.id FROM curriculum.free_course_weeks free_week
            JOIN curriculum.free_courses course ON course.id=free_week.course_id
            JOIN requested ON requested.id=free_week.id
        )
        SELECT free_identities.id FROM free_identities
        LEFT JOIN curriculum.modules module
          ON module.module_catalogue_id=free_identities.id
        WHERE module.module_catalogue_id IS NULL
        ORDER BY free_identities.id''', [requested])
    return {str(row[0]) for row in cur.fetchall()}


def legacy_free_course_source_refs(cur, candidate_refs):
    """Return Old LMS course refs with verified Free Course import lineage.

    The MBA import owns the stable ``course_id -> module_id`` relationship.
    Legacy Free Courses created from that import retain one of the two exact
    canonical ids ``FREECOURSE-MM-<module_id>`` or
    ``FREECOURSE-MBA-<module_id>``. Both links must exist and the source-course
    mapping must have been explicitly retired. A still-live programme module
    on the recorded, imported or canonical identity makes the relationship
    ambiguous, so it remains visible in My Courses for review. Multiple module
    or Free Course matches also fail open instead of hiding history.

    Titles are intentionally absent: equal names never establish lineage.
    """
    requested = list(dict.fromkeys(str(value) for value in candidate_refs if value))
    if not requested:
        return set()
    cur.execute('''WITH requested(source_course_ref) AS (SELECT unnest(%s::text[])),
        verified_lineage AS (
        SELECT requested.source_course_ref,legacy.module_id,course.id AS free_course_id
        FROM requested
        JOIN curriculum.source_courses source_course
          ON source_course.source_course_ref=requested.source_course_ref
         AND source_course.source_system='old_lms'
         AND source_course.deleted_at IS NULL
        JOIN "MBA".course_curriculum legacy
          ON legacy.course_id::text=requested.source_course_ref
        JOIN curriculum.free_courses course
          ON course.id IN (
            'FREECOURSE-MM-' || legacy.module_id,
            'FREECOURSE-MBA-' || legacy.module_id
          )
        LEFT JOIN curriculum.modules recorded_module
          ON recorded_module.module_catalogue_id=source_course.curriculum_module_ref
        LEFT JOIN curriculum.modules imported_module
          ON imported_module.module_catalogue_id=legacy.module_id
        LEFT JOIN curriculum.modules canonical_module
          ON canonical_module.module_catalogue_id=course.id
        WHERE source_course.mapping_status='retired'
          AND source_course.mapping_method IN
            ('mapped_activity_consensus','exact_legacy_module_source_id')
          AND recorded_module.module_catalogue_id IS NULL
          AND imported_module.module_catalogue_id IS NULL
          AND canonical_module.module_catalogue_id IS NULL
        )
        SELECT source_course_ref
        FROM verified_lineage
        GROUP BY source_course_ref
        HAVING count(DISTINCT module_id)=1
           AND count(DISTINCT free_course_id)=1
        ORDER BY source_course_ref''', [requested])
    return {str(row[0]) for row in cur.fetchall()}


def free_course_exclusions(cur, learner_id, identity_candidates, legacy_source_candidates):
    """Resolve every Free Course representation in one canonical read.

    The initial catalogue previously made three separate database round trips:
    one for plan identities, then two more after loading historical courses.
    Keep the same fail-open identity and stable MBA-lineage rules, but evaluate
    both candidate populations in one set-based statement. A migrated Old LMS
    row is excluded only when its verified module lineage reaches an active Free
    Course that is actually assigned to this canonical learner.
    """
    identities = list(dict.fromkeys(
        str(value) for value in identity_candidates if value
    ))
    source_refs = list(dict.fromkeys(
        str(value) for value in legacy_source_candidates if value
    ))
    if not identities and not source_refs:
        return set(), set()
    cur.execute('''WITH requested_identity(id) AS (SELECT unnest(%s::text[])),
        free_identities(id) AS (
            SELECT course.id FROM curriculum.free_courses course
            JOIN requested_identity requested ON requested.id=course.id
            UNION
            SELECT free_week.id FROM curriculum.free_course_weeks free_week
            JOIN curriculum.free_courses course ON course.id=free_week.course_id
            JOIN requested_identity requested ON requested.id=free_week.id
        ),
        safe_identities AS (
            SELECT free_identities.id
            FROM free_identities
            LEFT JOIN curriculum.modules module
              ON module.module_catalogue_id=free_identities.id
            WHERE module.module_catalogue_id IS NULL
        ),
        requested_source(source_course_ref) AS (SELECT unnest(%s::text[])),
        requested_learner(learner_id) AS (SELECT %s::bigint),
        source_lineage AS (
            SELECT requested_source.source_course_ref,
                source_course.id AS source_course_id,
                source_course.mapping_status,
                legacy.module_id,
                coalesce(
                    nullif(source_course.curriculum_module_ref,''),
                    nullif(source_course.source_payload #>>
                        '{curriculum_removal_snapshot,curriculum_module_ref}','')
                ) AS verified_module_id
            FROM requested_source
            JOIN curriculum.source_courses source_course
              ON source_course.source_course_ref=requested_source.source_course_ref
             AND source_course.source_system='old_lms'
             AND source_course.deleted_at IS NULL
            JOIN "MBA".course_curriculum legacy
              ON legacy.course_id::text=requested_source.source_course_ref
            WHERE source_course.mapping_method IN
                ('mapped_activity_consensus','exact_legacy_module_source_id')
        ),
        unambiguous_source_lineage AS (
            SELECT source_course_ref,
                min(source_course_id) AS source_course_id,
                min(mapping_status) AS mapping_status,
                min(module_id) AS module_id,
                min(verified_module_id) AS verified_module_id
            FROM source_lineage
            GROUP BY source_course_ref
            HAVING count(DISTINCT source_course_id)=1
               AND count(DISTINCT module_id)=1
               AND count(DISTINCT coalesce(verified_module_id,''))=1
        ),
        verified_retired_lineage AS (
            SELECT lineage.source_course_ref,lineage.module_id,
                course.id AS free_course_id
            FROM unambiguous_source_lineage lineage
            JOIN curriculum.free_courses course
              ON course.id IN (
                'FREECOURSE-MM-' || lineage.module_id,
                'FREECOURSE-MBA-' || lineage.module_id
              )
            JOIN "Learner".learner_free_courses assignment
              ON assignment.free_course_ref=course.id
            JOIN requested_learner
              ON requested_learner.learner_id=assignment.learner_id
            LEFT JOIN curriculum.modules recorded_module
              ON recorded_module.module_catalogue_id=lineage.verified_module_id
            LEFT JOIN curriculum.modules imported_module
              ON imported_module.module_catalogue_id=lineage.module_id
            LEFT JOIN curriculum.modules canonical_module
              ON canonical_module.module_catalogue_id=course.id
            WHERE lineage.mapping_status='retired'
              AND lower(coalesce(course.status,'')) NOT IN ('inactive','archived')
              AND recorded_module.module_catalogue_id IS NULL
              AND imported_module.module_catalogue_id IS NULL
              AND canonical_module.module_catalogue_id IS NULL
        ),
        safe_retired_refs AS (
            SELECT source_course_ref
            FROM verified_retired_lineage
            GROUP BY source_course_ref
            HAVING count(DISTINCT module_id)=1
               AND count(DISTINCT free_course_id)=1
        ),
        verified_assigned_migrations AS (
            SELECT lineage.source_course_ref,lineage.module_id,
                course.id AS free_course_id
            FROM unambiguous_source_lineage lineage
            JOIN requested_learner ON TRUE
            JOIN "Learner".learner_free_courses assignment
              ON requested_learner.learner_id=assignment.learner_id
            JOIN curriculum.free_courses course
              ON course.id=assignment.free_course_ref
            LEFT JOIN curriculum.modules recorded_module
              ON recorded_module.module_catalogue_id=lineage.verified_module_id
            LEFT JOIN curriculum.modules imported_module
              ON imported_module.module_catalogue_id=lineage.module_id
            LEFT JOIN curriculum.modules canonical_module
              ON canonical_module.module_catalogue_id=course.id
            WHERE lineage.verified_module_id=lineage.module_id
              AND lineage.mapping_status IN ('matched','retired')
              AND lower(coalesce(course.status,'')) NOT IN ('inactive','archived')
              AND recorded_module.module_catalogue_id IS NULL
              AND imported_module.module_catalogue_id IS NULL
              AND canonical_module.module_catalogue_id IS NULL
              AND (
                EXISTS (
                    SELECT 1
                    FROM curriculum.free_course_weeks free_week
                    JOIN curriculum.free_programme_components free_component
                      ON free_component.free_module_id=free_week.id
                     AND free_component.deleted_at IS NULL
                    WHERE free_week.course_id=course.id
                      AND free_week.deleted_at IS NULL
                      AND free_component.settings_json #>>
                        '{lmsMigrationLineage,kind}'='module_to_free_course'
                      AND free_component.settings_json #>>
                        '{lmsMigrationLineage,moduleCatalogueId}'=lineage.module_id
                )
                OR (
                    right(course.id,length(lineage.module_id))=lineage.module_id
                    AND EXISTS (
                        SELECT 1
                        FROM curriculum.source_activities source_activity
                        JOIN curriculum.free_course_weeks free_week
                          ON free_week.course_id=course.id
                         AND free_week.deleted_at IS NULL
                        JOIN curriculum.free_programme_components free_component
                          ON free_component.free_module_id=free_week.id
                         AND free_component.deleted_at IS NULL
                         AND right(free_component.id,length(
                            source_activity.source_payload #>>
                              '{curriculum_removal_snapshot,curriculum_component_ref}'
                         ))=source_activity.source_payload #>>
                              '{curriculum_removal_snapshot,curriculum_component_ref}'
                        WHERE source_activity.source_course_id=lineage.source_course_id
                          AND source_activity.deleted_at IS NULL
                          AND nullif(source_activity.source_payload #>>
                            '{curriculum_removal_snapshot,curriculum_component_ref}','') IS NOT NULL
                    )
                    AND NOT EXISTS (
                        SELECT 1
                        FROM curriculum.source_activities source_activity
                        WHERE source_activity.source_course_id=lineage.source_course_id
                          AND source_activity.deleted_at IS NULL
                          AND nullif(source_activity.source_payload #>>
                            '{curriculum_removal_snapshot,curriculum_component_ref}','') IS NOT NULL
                          AND NOT EXISTS (
                            SELECT 1
                            FROM curriculum.free_course_weeks free_week
                            JOIN curriculum.free_programme_components free_component
                              ON free_component.free_module_id=free_week.id
                             AND free_component.deleted_at IS NULL
                            WHERE free_week.course_id=course.id
                              AND free_week.deleted_at IS NULL
                              AND right(free_component.id,length(
                                source_activity.source_payload #>>
                                  '{curriculum_removal_snapshot,curriculum_component_ref}'
                              ))=source_activity.source_payload #>>
                                  '{curriculum_removal_snapshot,curriculum_component_ref}'
                          )
                    )
                )
              )
        ),
        safe_assigned_migration_refs AS (
            SELECT source_course_ref
            FROM verified_assigned_migrations
            GROUP BY source_course_ref
            HAVING count(DISTINCT module_id)=1
               AND count(DISTINCT free_course_id)=1
        ),
        safe_source_refs AS (
            SELECT source_course_ref FROM safe_retired_refs
            UNION
            SELECT source_course_ref FROM safe_assigned_migration_refs
        )
        SELECT 'identity',id FROM safe_identities
        UNION ALL
        SELECT 'source',source_course_ref FROM safe_source_refs
        ORDER BY 1,2''', [identities, source_refs, learner_id])
    excluded_identities, excluded_sources = set(), set()
    for kind, value in cur.fetchall():
        target = excluded_identities if kind == 'identity' else excluded_sources
        target.add(str(value))
    return excluded_identities, excluded_sources


def without_free_course_plan_entries(plan, free_course_ids):
    """Exclude only id-bearing Free Course representations from a plan."""
    return [entry for entry in plan if not (
        isinstance(entry, dict)
        and entry.get('moduleId')
        and str(entry['moduleId']) in free_course_ids
    )]


def without_free_course_legacy_courses(courses, free_course_ids, legacy_source_refs=()):
    """Exclude only Old LMS rows with stable canonical Free Course lineage."""
    return [course for course in courses
            if str(course.get('curriculum_module_ref') or '') not in free_course_ids
            and str(course.get('source_course_ref') or '') not in legacy_source_refs]


def catalogue_module_rows(cur, ids, *, identity_metadata):
    """Card metadata and native identities, without constructing a timetable.

    Keep the same stored dates, visibility and educational-session rule as
    dashboard_training.module_rows. Holiday slots/outcomes are not card inputs.
    """
    from .training_plan_dashboard import rows, plan_module
    from .student_activity import _builder_cover_url
    from .subject_origins import imported_course_links
    from .builder_activity_dates import STUDY_WEEK_SCHEDULE_SQL
    # curriculum.modules no longer stores placement names or a deletion
    # marker: names come through the ids, and every requested module resolves.
    cur.execute(f'''WITH requested AS (
        SELECT * FROM curriculum.modules WHERE module_catalogue_id=ANY(%s)
    ), programme_names AS (
        SELECT placement.programme_id,
            CASE WHEN count(*)=1 THEN min(placement.name) END AS name
        FROM curriculum.programmes placement
        WHERE EXISTS (SELECT 1 FROM requested
            WHERE requested.programme_id=placement.programme_id
              AND btrim(coalesce(requested.programme_id,''))<>'')
        GROUP BY placement.programme_id
    ), cohort_names AS (
        SELECT placement.cohort_id,
            CASE WHEN count(*)=1 THEN min(placement.cohort_name) END AS name
        FROM curriculum.cohorts placement
        WHERE EXISTS (SELECT 1 FROM requested
            WHERE requested.cohort_id=placement.cohort_id
              AND btrim(coalesce(requested.cohort_id,''))<>'')
        GROUP BY placement.cohort_id
    ), group_names AS (
        SELECT placement.group_id,
            CASE WHEN count(*)=1 THEN min(placement.group_name) END AS name
        FROM curriculum.groups placement
        WHERE EXISTS (SELECT 1 FROM requested
            WHERE requested.group_id=placement.group_id
              AND btrim(coalesce(requested.group_id,''))<>'')
        GROUP BY placement.group_id
    ), tutor_names AS (
        SELECT tutor.id,min(tutor.name) AS name
        FROM curriculum.tutors tutor
        WHERE EXISTS (SELECT 1 FROM requested
            WHERE requested.tutor_id=tutor.id
              AND btrim(coalesce(requested.tutor_id,''))<>'')
        GROUP BY tutor.id
    )
        SELECT m.module_catalogue_id AS id,m.title,m.cover_image_url,
        m.start_date,m.end_date,coalesce(tutor_names.name,'') AS tutor_name,
        m.programme_id,coalesce(programme_names.name,'') AS programme_name,
        coalesce(cohort_names.name,'') AS cohort_name,
        coalesce(group_names.name,'') AS group_name,
        {module_expected_otjh_sql('m')} AS total_otjh,
        {module_expected_otjh_sql('m')} AS authored_total_otjh,m.sessions_number,m.source_type,m.source_id,
        (SELECT COUNT(*) FROM curriculum.weeks w WHERE w.module_catalogue_id=m.module_catalogue_id AND {visible_week_sql('w')}) AS weeks_number,
        m.session_week_day,m.session_start_time,m.session_end_time,m.cohort_id,
        to_jsonb(m)->'session_overrides' AS session_overrides,
        {STUDY_WEEK_SCHEDULE_SQL} AS study_schedule
        FROM requested m
        LEFT JOIN programme_names ON programme_names.programme_id=m.programme_id
        LEFT JOIN cohort_names ON cohort_names.cohort_id=m.cohort_id
        LEFT JOIN group_names ON group_names.group_id=m.group_id
        LEFT JOIN tutor_names ON tutor_names.id=m.tutor_id
        ORDER BY m.title''',[ids])
    found = rows(cur)
    modules = {r['id']:plan_module(r) for r in found}
    cur.execute(f'''SELECT w.id,w.module_catalogue_id,w.week_number,w.title,w.display_order
        FROM curriculum.weeks w
        WHERE w.module_catalogue_id=ANY(%s)
          AND {visible_week_sql('w')}
        ORDER BY w.display_order,w.week_number,w.id''',[ids])
    weeks = rows(cur)
    identity_metadata.update(module_titles={r['id']:r['title'] for r in found},
        free_course_module_ids=[r['id'] for r in found if r.get('source_type') == 'free_course'],
        weeks=[(r['id'],r['module_catalogue_id'],r['title'],r['week_number'],r['display_order']) for r in weeks],
        covers={f"current:{r['id']}":_builder_cover_url(r.get('cover_image_url')) for r in found},
        quiz_modules={r['id']:{'module':r['title'],'programmeId':r.get('programme_id') or '',
                              'programme':r.get('programme_name') or ''} for r in found},
        schedule_modules={r['id']: {**r, 'module_catalogue_id': r['id']} for r in found},
        schedule_components=[],
        live_credit_components=[],
        imported_courses=imported_course_links([(r['id'],r.get('source_id')) for r in found
            if r.get('source_type')=='mba-legacy' and re.fullmatch(r'[0-9]+',str(r.get('source_id') or ''))],
            [{'id':r['id']} for r in found]))
    return modules


def apply_catalogue_session_counts(modules, components, weeks):
    """Count authored educational sessions from the canonical component read.

    ``catalogue_module_rows`` already resolves the visible week FK set and the
    native projection reads the visible components in those weeks. Reusing
    that result avoids a second scan/group of ``curriculum.components`` while
    preserving the exact week-title rule used by the former SQL count.
    """
    from .training_plan_dashboard import is_educational_live_session_week

    educational = {
        (str(module_id), str(week_id))
        for week_id, module_id, title, _number, _order in weeks
        if is_educational_live_session_week(title)
    }
    for module in modules.values():
        module['educational_session_count'] = 0
    for component in components:
        if str(component.get('type') or '').strip().lower().replace('-', '_') != 'live_session':
            continue
        module_id = str(component.get('moduleId') or '')
        if (module_id, str(component.get('weekId') or '')) in educational and module_id in modules:
            modules[module_id]['educational_session_count'] += 1


def session_instant(value):
    """Compare authored instants without using the host's local time zone."""
    try:
        at = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return None
    return (at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at).astimezone(timezone.utc)


def last_activity_at(record):
    """Saved learner work only; authored/upload dates never anchor a resume."""
    if not record.get('startedAt') and record.get('timeTrackingSource') in {'verified_teams_attendance', 'manual_attendance'}:
        return None
    instants = [at for key in ('startedAt', 'submittedAt', 'started_at', 'submitted_at',
                              'reporting_started_at', 'reporting_ended_at')
                if (at := session_instant(record.get(key))) is not None]
    return max(instants).isoformat() if instants else None


def native_activity_times(native):
    times = {}
    for bucket in ('quizAttempts', 'videoProgress', 'componentProgress'):
        for record in native.get(bucket, []):
            key = ('component', str(record['componentId'])) if record.get('componentId') else (
                ('quiz', str(record['quizId'])) if record.get('quizId') is not None else None)
            at = last_activity_at(record)
            if key and at:
                times[key] = max(times.get(key, ''), at)
    return times


def course_facts(owner, records, courses):
    """Minimal catalogue identities for exact denominator/lineage and card search.

    No materials, attempts, reporting ledgers or activity response dictionaries.
    The shared canonical allocator retains source/journal precedence and verified
    membership exclusions. One canonical row contributes hours once per course.
    """
    from .course_catalogue_display import retain_learner_schedule
    from .my_learning_completion import course_completion
    from .catalogue_fact_encoding import COURSE_FIELDS, fact_sql, restore_fact
    course_refs = {str(course['id']): str(course['source_course_ref']) for course in courses}
    rows = canonical.query(f'''SELECT a.source_course_id,a.source_activity_id,
        a.source_activity_title,a.source_activity_type,a.source_section_ref,
        a.source_section_title,a.source_position AS position,
        {fact_sql(COURSE_FIELDS, compact=True)} AS source_payload
        FROM curriculum.source_activities a
        WHERE a.source_course_id=ANY(%s) AND a.deleted_at IS NULL
          AND a.source_system='old_lms'
        ORDER BY a.source_course_id,a.source_position NULLS LAST,a.id''',
        [list(course_refs)]) if courses else []
    definitions = []
    for raw in rows:
        definition = dict(raw)
        source_course_id = str(definition.pop('source_course_id'))
        payload = restore_fact(definition.pop('source_payload'), [name for name, _ in COURSE_FIELDS])
        definition.update(source_course_ref=course_refs[source_course_id], source_payload=payload)
        definitions.append(definition)
    from .progress_demo import catalogue as demo_catalogue
    definitions = demo_catalogue(courses, [dict(d) for d in canonical.learner_course_catalogue(courses, definitions)])
    by_key = {(str(d['source_course_ref']), d['source_activity_id']): d for d in definitions}
    done, started, hours, record_ids = set(), set(), defaultdict(float), defaultdict(set)
    for record, placements in canonical.course_record_placements(by_key, records, include_catalogue=True):
        if not placements:
            continue
        is_started = str(record.get('activity_status') or '').strip().lower().replace('-', '_') in {'started','in_progress','submitted','failed','completed','passed'}
        is_done = not record.get('hours_only') and canonical.counts_as_completed(record, include_source_evidence='completed' in record)
        is_actual = (not canonical.is_free_course_record(record)
                     and canonical.counts_as_actual(record))
        actual_hours = canonical.recorded_seconds(record) / 3600 if is_actual else 0
        record_id = str(record['id'])
        counted = set()
        for definition in placements:
            course = str(definition['source_course_ref'])
            key = (course, definition['source_activity_id'])
            placement_done = not record.get('hours_only') and course_completion(record, definition, is_done)
            retain_learner_schedule(definition, record, completed=placement_done)
            at = last_activity_at(record) if is_started or is_done else None
            if at:
                definition['_last_activity_at'] = max(definition.get('_last_activity_at', ''), at)
            if is_started:
                started.add(key)
            record_ids[key].add(record_id)
            if placement_done:
                done.add(key)
            if course not in counted and is_actual:
                hours[course] += actual_hours
            # Same primary placement and sum as recorded_course_items: a linked
            # quiz must not inherit its material's planned time/Required badge.
            if course not in counted and record.get('journal_planned_hours') is not None:
                definition['_planned_hours'] = definition.get('_planned_hours', 0) + float(record['journal_planned_hours'])
            counted.add(course)
    return definitions, done, started, hours, record_ids


def native_done(component, native):
    previous = component.get('previousLearning') or {}
    if component.get('sourceCompleted') is True or previous.get('completed') is True or (str(component.get('type') or '').replace('-', '_') == 'live_session' and component.get('attendanceCompleted') is True):
        return True
    facts = native.get('_completion')
    if facts is None:
        facts = {'components': {p.get('componentId') for bucket in ('videoProgress', 'componentProgress')
                  for p in native.get(bucket, []) if p.get('componentId') and progress_counts_as_achieved(p.get('kind'), p.get('passed'))},
                 'passed_components': {a['componentId'] for a in native.get('quizAttempts', []) if a.get('componentId') and a.get('passed') is True},
                 'passed_quizzes': {str(a.get('quizId')) for a in native.get('quizAttempts', []) if not a.get('componentId') and a.get('passed') is True}}
        native['_completion'] = facts
    if component.get('isQuiz'):
        return component.get('componentId') in facts['passed_components'] or str((component.get('quizMeta') or {}).get('quizId')) in facts['passed_quizzes']
    return bool(component.get('componentId')) and component['componentId'] in facts['components']


def next_title(items, today):
    """The catalogue's nextLearningWeek rule, using only card-preview facts."""
    groups = {}
    for item in items:
        placement = item.get('schedule') or {}
        start, end = placement.get('week_start'), placement.get('week_end')
        delivery = placement.get('delivery_week')
        if delivery:
            start, end = delivery.get('start'), delivery.get('end')
        raw = placement.get('date')
        if not start and raw:
            at = date.fromisoformat(raw[:10])
            start = (at - timedelta(days=at.weekday())).isoformat()
        if start and not end:
            end = (date.fromisoformat(start) + timedelta(days=6)).isoformat()
        source, label = placement.get('date_source'), item.get('week') or item.get('section_title') or ''
        month = delivery.get('month') if delivery else placement.get('month')
        month = month if month and len(month) == 7 else None
        special = 'introduction' if source == 'introduction' else 'extra' if source == 'extra_activity' else ''
        key = 'introduction' if special == 'introduction' else 'extra:' + label if special else (
            (f"week:{delivery['module_id']}:{delivery['id']}" if delivery else '')
            or start or item.get('weekId') or (f'{month}:{label or "activities"}' if month else label or 'undated'))
        rank = -1 if special == 'introduction' else 2 if special else 0 if start or month else 1
        group = groups.setdefault(key, {'rank': rank, 'start': None if special else start,
            'end': None if special else end, 'sort': start or month or key, 'items': []})
        group['items'].append(item)
    def natural(value):
        return tuple((0,int(part)) if part.isdigit() else (1,part.casefold()) for part in re.split(r'(\d+)',value))
    ordered = sorted(groups.values(), key=lambda g: (g['rank'], natural(g['sort'])))
    pending = [g for g in ordered if any(not i['completed'] for i in g['items'])]
    chosen = next((g for g in pending if g['start'] and g['start'] <= today <= (g['end'] or g['start'])),
                  pending[0] if pending else ordered[0] if ordered else None)
    if not chosen:
        return None
    entries = sorted(chosen['items'], key=lambda i: ((i.get('schedule') or {}).get('date') or '', i.get('position', 0)))
    return next((i['title'] for i in entries if not i['completed']), None)


def assemble_cards(native, current, courses, definitions, done, started, hours, metadata, records, modules, credits,
                   *, search=None, include_activity_items=False, show_current_replacements=False,
                   ksb_mappings=None, mark_replacement_history=False):
    """Programme-wide counts with the same explicit import/replacement identities as My Learning."""
    from .progress_transfer_policy import merged_percent
    from .progress_demo import credit as demo_credit
    from .training_plan_dashboard import _canonical_module_progress, module_record_index
    from .live_session_progress import supplement_module_hours
    from .course_catalogue_display import catalogue_display_context, read_export_placements, display_schedule
    from .subject_content import clean_text

    def title_key(title):
        return clean_text(title).casefold()
    # Required only for the visible next-activity preview. SQL expands narrow
    # placement metadata; no course curriculum JSON is transferred to Python.
    if search is None:
        with projection_stage('historical_placements'):
            definitions = catalogue_display_context(
                definitions, read_export_placements(canonical.query, courses),
                preserve_undated_sections=True,
            )
    legacy = defaultdict(list)
    for d in definitions:
        course, ref = str(d['source_course_ref']), d['source_activity_id']
        kind, _, ident = ref.partition(':')
        legacy[course].append({'activity_id': f'catalogue:{course}:{ref}', 'group_id': int(course),
            'source_activity_id': int(ident) if ident.isdigit() else 0, 'catalogue_kind': kind,
            'completed': (course, ref) in done, 'started': (course, ref) in started,
            'required': has_required_hours(d.get('_planned_hours')),
            '_course_ref': course, 'title': d['source_activity_title'], 'section_title': d.get('source_section_title'),
            'schedule': display_schedule(d) or {}, 'position': d.get('position') or 0,
            'lastActivityAt': d.get('_last_activity_at')})
    native_component_count = len(native.get('components', []))
    activity_times = native_activity_times(native) if search is None else {}
    components = [*native.get('components', []), *native.get('retiredQuizComponents', [])]
    from .replacement_learning import project_approved_learning, approved_retained_components
    components = project_approved_learning(components, metadata['replacement_settings'], metadata.get('progress_transfers', []))
    native['components'] = components[:native_component_count]
    current_module_ids = {c.get('moduleId') for c in native['components'] if c.get('moduleId')}
    # Explicitly retained (unmatched) old components have no destination here;
    # they bypass project_approved_learning, which only revalidates matches
    # against real target components, and would otherwise strip them.
    retained_transfer = approved_retained_components(metadata.get('progress_transfers', []), current_module_ids)
    native['retiredQuizComponents'] = [*components[native_component_count:], *retained_transfer]
    components = [*components, *retained_transfer]
    ksb_completion = {}
    if native.get('_ksb_completion_only'):
        ksb_native = {**native, 'componentProgress': native['_ksb_component_progress']}
        ksb_native.pop('_completion', None)
        ksb_completion = {c['componentId']: native_done(c, ksb_native) for c in components
                          if c.get('componentId') in native['_ksb_completion_only']}
    by_id = {}
    for course in courses:
        ref = str(course['source_course_ref'])
        by_id[f'legacy:{int(ref)}'] = dict(id=f'legacy:{int(ref)}', title=course['source_course_title'],
            source='legacy', moduleId=course.get('curriculum_module_ref'), _hours=round(hours[ref], 6), _items=legacy[ref])
    transfers = metadata.get('progress_transfers', [])
    approved = {f"current:{item['moduleId']}": item for item in transfers if item['status'] == 'approved'}
    links = {**metadata['imported_courses'], **metadata['replacement_courses']}
    uses = Counter(links.values())
    # My Learning exposes authored successors with their own native progress.
    # Exact imports still use the original catalogue; transfer/directory callers
    # retain their existing population unless they opt into this display choice.
    replaced = {ref for ref, old in links.items() if old in by_id and uses[old] == 1 and ref not in approved
                and (not show_current_replacements or ref in metadata['imported_courses'])}
    replacement_groups = {old: ref for ref, old in metadata['replacement_courses'].items()
                          if show_current_replacements and uses[old] == 1 and ref not in replaced}
    from .imported_course_continuation import continuation_components
    continuations = continuation_components(metadata,
        {ref: subject['_items'] for ref, subject in by_id.items()}, components, metadata['activity_dates'])
    skipped_titles = set()
    for module in current:
        ref = f"current:{module['id']}"
        if ref in replaced:
            skipped_titles.add(title_key(module['title']))
            continue
        by_id.setdefault(ref, dict(id=ref, title=module['title'], source='current', moduleId=module['id'], _items=[]))
    activity_ids = defaultdict(set)
    attempted_components = {a['componentId'] for a in native.get('quizAttempts', []) if a.get('componentId')}
    attempted_quizzes = {str(a.get('quizId')) for a in native.get('quizAttempts', []) if not a.get('componentId')}
    for index, c in enumerate(components):
        ref = f"current:{c['moduleId']}" if c.get('moduleId') else f"unlinked:{c.get('module')}"
        if ref in replaced:
            skipped_titles.add(title_key(c.get('module')))
            extension = continuations.get(ref)
            if not extension or c.get('componentId') not in extension['componentIds']:
                continue
            ref = extension['courseRef']
        subject = by_id.setdefault(ref, dict(id=ref, title=c.get('module') or 'Unnamed subject', source='current', _items=[]))
        ident = c.get('componentId') or f"quiz:{(c.get('quizMeta') or {}).get('quizId') or str(c.get('week')) + ':' + str(index)}"
        if ident in activity_ids[ref]:
            continue
        activity_ids[ref].add(ident)
        if search is not None:
            subject['_items'].append(dict(id=ident,title=c.get('component') or '',component=c))
            continue
        placement = metadata['activity_dates'].get(ident) or {}
        if not placement or placement.get('date_source') in ('original_created_at', 'source_date', 'undated'):
            delivery = placement.get('delivery_week')
            raw = c.get('sessionDate')
            placement = {'date': raw[:10] if raw else None}
            if raw:
                try:
                    at = date.fromisoformat(raw[:10])
                except ValueError:
                    placement = {'date':None,'month':'undated'}
                else:
                    monday = at-timedelta(days=at.weekday())
                    placement.update(month=raw[:7],week_start=monday.isoformat(),week_end=(monday+timedelta(days=6)).isoformat())
            if delivery:
                placement['delivery_week'] = delivery
        saved_at = max(activity_times.get(('component', str(c.get('componentId'))), ''),
                       activity_times.get(('quiz', str((c.get('quizMeta') or {}).get('quizId'))), '')) or None
        subject['_items'].append(dict(id=ident, title=c.get('component') or '', completed=native_done(c, native) if search is None else False,
            lastActivityAt=saved_at,
            position=index, week=c.get('week'), weekId=c.get('weekId'), schedule=placement, component=c,
            started=(c.get('componentId') in attempted_components or str((c.get('quizMeta') or {}).get('quizId')) in attempted_quizzes) if c.get('isQuiz') else False))
    titles = {title_key(s['title']) for s in by_id.values()} | skipped_titles
    for title in native.get('modules', []):
        key = title_key(title)
        if key not in titles:
            by_id[f'unlinked:{title}'] = dict(id=f'unlinked:{title}', title=title, source='current', _items=[])
            titles.add(key)
    module_list = list(modules.values())
    progress_index = module_record_index(records,module_list) if search is None else None
    for ref, transfer in approved.items():
        if ref in by_id:
            by_id.pop(transfer['courseRef'], None)
    with projection_stage('module_hours'):
        progress = supplement_module_hours(_canonical_module_progress(records,module_list,record_index=progress_index), records, credits) if search is None else {}
    today = datetime.now(UK).date().isoformat()
    seen = set()
    cards = []
    for subject in sorted(by_id.values(), key=lambda s: (s['title'].casefold(), s['id'])):
        items = []
        for item in subject.pop('_items'):
            c = item.get('component') or {}
            key = f"legacy:{item['group_id']}:{item['catalogue_kind']}:{item['activity_id']}" if 'group_id' in item else (
                f"component:{c['componentId']}" if c.get('componentId') else f"quiz:{c['quizMeta']['quizId']}" if (c.get('quizMeta') or {}).get('quizId') else None)
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            items.append(item)
        if search is not None:
            cards.append({'id':subject['id'], '_matches':any(search in i['title'].lower() for i in items)})
            continue
        count, complete = len(items), sum(i['completed'] for i in items)
        required_total, required_done = required_counts(items)
        module = modules.get(subject.get('moduleId'))
        imported = subject['source'] == 'legacy' and subject['id'] in metadata['imported_courses'].values()
        if imported:
            module = None
        group = metadata['previous_learning_groups'].get(subject['id']) or replacement_groups.get(subject['id'])
        if subject['source'] == 'legacy' and group in by_id and by_id[group]['source'] == 'current':
            subject['previousLearningFor'] = group
            if mark_replacement_history and replacement_groups.get(subject['id']) == group:
                subject['replacementHistory'] = True
        if metadata['imported_courses'].get(subject['id']):
            subject['importedCourseRef'] = metadata['imported_courses'][subject['id']]
        historical_ref = (approved.get(subject['id']) or {}).get('courseRef') or links.get(subject['id']) or subject['id']
        historical = next((course.get('legacyProgressReference') for course in courses
                           if f"legacy:{course['source_course_ref']}" == historical_ref), None)
        if historical is not None:
            subject['legacyProgressReference'] = historical
        subject.update(activityCount=count, completedActivityCount=complete, progress=percent(complete, count),
            requiredActivityCount=required_total,
            completedRequiredActivityCount=required_done,
            status='Completed' if count and complete == count else 'In progress' if any(i['completed'] or i.get('started') for i in items) else 'Upcoming',
            nextTitle=next_title(items, today),
            finalTestPassed=any(i.get('component', {}).get('isQuiz') and 'final' in i['title'].lower() and native_done({k:v for k,v in i['component'].items() if k not in ('previousLearning','attendanceCompleted','sourceCompleted')}, native) for i in items),
            planModule={k: module.get(k) for k in ('start_date','end_date','tutor_name','total_otjh','educational_session_count','programme_name','cohort_name','group_name')} if module else None,
            actualHours=subject.pop('_hours',None) if subject['source'] == 'legacy' or subject.get('replacementCourseRef') else progress.get(subject.get('moduleId'), {}).get('hours', {}).get('actual'))
        actual_learning_hours = subject['actualHours']
        saved_at = max((i.get('lastActivityAt') or '' for i in items), default='')
        if saved_at:
            subject['lastActivityAt'] = saved_at
        demo = demo_credit(next((course for course in courses if subject['id'] == f"legacy:{course['source_course_ref']}"), None))
        if demo:
            subject.update(demo, status='In progress' if demo['progress'] else 'Upcoming')
        pending = next((item for item in transfers if item['courseRef'] == subject['id'] and item['status'] == 'pending'), None)
        if pending:
            subject.update(progress=pending['percent'], actualHours=hours.get(pending['courseRef'][7:], 0),
                activityCount=pending['activityCount'], completedActivityCount=pending['completedActivityCount'], transferPending=True)
            if pending.get('demoProgress'):
                subject['demoProgress'] = True
        transfer = approved.get(subject['id'])
        if transfer:
            completed_ids = [item['id'] for item in items if item['completed']]
            subject['progress'] = merged_percent(completed_ids, count)
            subject['transferredProgress'] = transfer['percent']
            if transfer.get('demoProgress'):
                subject['demoProgress'] = True
            subject.pop('importedCourseRef', None)
            from .progress_transfer_policy import transfer_hour_records
            allocated = transfer_hour_records(records, transfer)
            reconciled = supplement_module_hours(_canonical_module_progress(allocated, module_list), allocated, credits)
            subject['actualHours'] = reconciled.get(subject.get('moduleId'), {}).get('hours', {}).get('actual') or 0
            actual_learning_hours = subject['actualHours']
            # Keep the component-derived status, including a started native
            # attempt with no completed components yet (0% is not "Upcoming").
        if ksb_mappings is not None:
            from .my_learning_ksbs import card_ksb_progress
            subject['ksbProgress'] = card_ksb_progress(items, ksb_mappings, completion_overrides=ksb_completion)
        if include_activity_items:
            # Recorded course hours, excluding pending transfer and demo summaries.
            # Keep the ordinary card's presentation unchanged.
            subject['_actualLearningHours'] = None if subject.get('demoProgress') else actual_learning_hours
            # Internal curriculum-directory projection of this exact population.
            # Bodies, evidence and resource URLs never leave the reader.
            subject['_activityItems'] = [dict(
                completed=bool(item['completed']), schedule=item.get('schedule') or {},
            ) for item in items]
        cards.append(subject)
    return cards, {} if search is not None else card_totals(cards)


def card_totals(cards):
    def totals(source):
        rows = [c for c in cards if c['source'] == source]
        total, complete = sum(c['activityCount'] for c in rows), sum(c['completedActivityCount'] for c in rows)
        weighted = sum(c['progress'] * c['activityCount'] for c in rows)
        return {'subjects': len(rows), 'total': total, 'completed': complete, 'percent': round(weighted/total, 2) if total else 0}
    return {'current': totals('current'), 'previous': totals('legacy'),
            'subjectCount': sum(not c.get('previousLearningFor') for c in cards)}


def catalogue_live_credits(source, components):
    """Card credits follow the learner's saved delivery mode, as the module page does.

    Live delivery keeps the set-based catalogue read. Recorded (lazy) delivery
    uses the same recorded-session rules as the module page and learner detail.
    """
    from .live_session_progress import read_catalogue_live_credits, read_live_credits
    if components:
        from .recorded_attendance import saved_delivery_mode
        if saved_delivery_mode(getattr(source, 'pk', None) or source.id) == 'lazy':
            return read_live_credits(source, components=components)
    return read_catalogue_live_credits(source, components)


def load_context(source, owner, subject_id=None, *, purpose='catalogue', records_override=None, include_personal_replacements=False, approved_replacements_only=False):
    """One request-local owner/assignment/ledger snapshot; no write-on-read path."""
    from .weekly_learning import build_learning_content_summary
    from .dashboard_tabs import install_request_caches
    from .student_activity import _builder_subject_metadata
    from .subject_origins import read_imported_courses, read_replacement_courses
    from .previous_learning_groups import read_previous_learning_groups
    from .builder_activity_dates import read_builder_activity_dates
    from .models import LearnerProfile
    from .live_session_progress import supplement_component_progress
    install_request_caches(source)
    source._canonical_profile = owner
    with projection_stage('profile'):
        profile = (LearnerProfile.objects.only('id', 'enrolment_id', 'email')
                   .filter(pk=owner['id'], enrolment_id=source.pk).first())
    if profile is None:
        raise ServiceError('The consolidated learner identity needs review.', 'identity_review_required', 409)
    source._case_file_profile = profile
    install_canonical_training_plan_modules(source, profile)
    with projection_stage('assignments'):
        assigned = list(source._canonical_training_plan or [])
        if getattr(source, '_learner_plan_only', False):
            from .learner_plan_scope import read_scope, scoped_plan
            with connections['enrolment'].cursor() as cur:
                assigned = scoped_plan(assigned, read_scope(cur, owner['id'],
                    active_only=subject_id is not None and getattr(source, '_learner_plan_active', True)))
            source._canonical_training_plan = assigned
    with projection_stage('memberships'):
        # Canonical membership ownership is sufficient. Legacy account access
        # flags and demo catalogues must never create or hide enrollments here.
        courses = [] if getattr(source, '_learner_plan_only', False) else canonical.owned_source_courses(owner)
    candidate_ids = [entry.get('moduleId') for entry in assigned
                     if isinstance(entry, dict)]
    legacy_candidates = [course.get('curriculum_module_ref') for course in courses]
    legacy_source_candidates = [course.get('source_course_ref') for course in courses]
    with projection_stage('free_course_separation'):
        with connections['enrolment'].cursor() as cur:
            if getattr(source, '_learner_plan_only', False):
                free_course_ids = free_course_representation_ids(cur, candidate_ids)
                legacy_free_course_refs = set()
            else:
                free_course_ids, legacy_free_course_refs = free_course_exclusions(
                    cur,
                    owner['id'],
                    [*candidate_ids, *legacy_candidates],
                    legacy_source_candidates,
                )
    assigned = without_free_course_plan_entries(assigned, free_course_ids)
    courses = without_free_course_legacy_courses(
        courses, free_course_ids, legacy_free_course_refs,
    )
    ids = list(dict.fromkeys(str(m['moduleId']) for m in assigned if m.get('moduleId')))
    record_options = dict(lineage_only=True,monthly_summary=True)
    if subject_id is None:
        record_options['catalogue_summary'] = True
    else:
        record_options['dashboard_metadata'] = True
    with projection_stage('ledger'):
        records = (records_override if records_override is not None else canonical.entries_for(owner, **record_options)) if purpose == 'catalogue' else []
    resolved, modules = None, None
    if subject_id is None and purpose == 'catalogue':
        # ``catalogue_module_rows`` normally owns this metadata shape.  An
        # explicitly empty canonical plan skips that query, but downstream
        # readers still consume the same empty collections.
        resolved = dict(
            module_titles={}, free_course_module_ids=[], weeks=[], covers={},
            quiz_modules={}, schedule_modules={}, schedule_components=[],
            live_credit_components=[], imported_courses={},
        )
        with projection_stage('module_metadata'):
            with connections['enrolment'].cursor() as cur:
                modules = catalogue_module_rows(cur, ids, identity_metadata=resolved) if ids else {}
    content_source, content_plan = source, assigned
    if subject_id is not None and not subject_id.startswith('activity:'):
        # A module link already identifies the content scope. Keep the full
        # assignment/mapping lists below for ownership and ambiguous successor
        # checks, but do not rebuild every other course just to open this one.
        # Activity-only links still need global identities to resolve their owner.
        selected_id = subject_id[8:] if subject_id.startswith('current:') else subject_id
        content_plan = [entry for entry in assigned if
            str(entry.get('moduleId') or '') == selected_id
            or (subject_id.startswith('unlinked:') and not entry.get('moduleId')
                and entry.get('moduleTitle') == subject_id[9:])]
        content_source = copy(source)
        content_source._canonical_training_plan = content_plan
        content_source.training_plan = content_plan
        content_source.learning_plan = content_plan
    with projection_stage('native_learning'):
        native = build_learning_content_summary(content_source, source.pk, learning_summary=True, assigned_modules=content_plan,
            identities_only=True, preserve_legacy=True, strict=True, resolved_metadata=resolved,
            **({'include_presentation': False} if subject_id is None and purpose == 'catalogue' else {}))
    if resolved is not None:
        apply_catalogue_session_counts(modules, native['components'], resolved['weeks'])
    with projection_stage('live_credits'):
        credits = catalogue_live_credits(
            source, sorted(resolved['live_credit_components'], key=lambda c:c['componentId']),
        ) if subject_id is None and purpose == 'catalogue' else []
    completion_only = {credit['componentId'] for credit in credits if credit.get('_catalogueCompletionOnly')}
    if completion_only:
        # Restoring a saved parallel attendance badge must not grant new KSB
        # points. Retain the existing completion evidence for that calculation,
        # including independent submissions and manual/provider credits.
        native['_ksb_completion_only'] = completion_only
        native['_ksb_component_progress'] = supplement_component_progress(
            native['componentProgress'], [credit for credit in credits if not credit.get('_catalogueCompletionOnly')])
    native['componentProgress'] = supplement_component_progress(native['componentProgress'], credits)
    from .progress_transfer_store import read_state
    transfers = read_state(source.pk)['items'] if owner.get('progress_transfer_active') else []
    # Percentage-only approvals have no component lineage to revalidate. Keep
    # every identity for modules with matches so duplicate provenance still
    # prevents ambiguous completion, and retain pending/unapproved reads.
    approved_modules = {item['moduleId'] for item in transfers if item.get('status') == 'approved'}
    matched_modules = {item['moduleId'] for item in transfers
        if item.get('status') == 'approved' and item.get('matchedComponents')}
    with connections['enrolment'].cursor() as cur:
        if resolved is not None:
            covers = resolved['covers']
            builder = {f'current:{mid}': {'id':mid, 'title':modules[mid]['title']} for mid in resolved['module_titles']}
        elif purpose == 'search':
            cur.execute('''SELECT m.module_catalogue_id,m.title FROM curriculum.modules m
                WHERE m.module_catalogue_id=ANY(%s)''',[ids])
            from .subject_content import clean_text
            covers, builder = {}, {f'current:{mid}':{'id':mid,'title':clean_text(title)} for mid,title in cur.fetchall()}
        else:
            covers, builder = _builder_subject_metadata(cur, [f'current:{mid}' for mid in ids])
        current = [builder[f'current:{mid}'] for mid in ids if f'current:{mid}' in builder]
        with projection_stage('subject_metadata'):
            imports = {} if getattr(source, '_learner_plan_only', False) else (resolved['imported_courses'] if resolved is not None and 'imported_courses' in resolved else read_imported_courses(cur, current))
            # A personal transfer link must not hide the native module or merge
            # its hours before approval. Only transfer review opts into it.
            replacements = {} if getattr(source, '_learner_plan_only', False) else read_replacement_courses(cur, current, source.pk,
                **({'include_personal': True} if include_personal_replacements else {}))
            groups = read_previous_learning_groups(cur, source.pk, current) if purpose != 'search' and not getattr(source, '_learner_plan_only', False) else {}
        settings = {}
        # Both imported modules and verified successors can receive a transfer.
        # Approved lineage belongs to its saved destination even if the current
        # source-course mapping is later removed; keep checking that component's
        # identity against the same settings used by the activity reader.
        # The ordinary catalogue never uses mutable import provenance unless a
        # transfer exists.  Loading it for every imported component can pull
        # thousands of legacy settings documents even when the learner has no
        # pending/approved transfer.  Transfer review opts in explicitly so a
        # new request can still calculate candidate matches.
        settings_modules = sorted((
            ({key[8:] for key in {**imports, **replacements} if key[8:] not in approved_modules}
             | matched_modules) & set(ids)
        )) if transfers or include_personal_replacements else []
        if approved_replacements_only and not include_personal_replacements:
            # Catalogue cards revalidate saved approved matches; transfer review
            # retains candidate provenance, including personal replacements.
            settings_modules = sorted(matched_modules & set(ids))
        settings_ids = list(dict.fromkeys(c['componentId']
            for c in [*native['components'], *native.get('retiredQuizComponents', [])]
            if c.get('componentId') and c.get('moduleId') in settings_modules))
        if settings_ids and purpose != 'search':
            with projection_stage('replacement_settings'):
                cur.execute(read_sql('''SELECT id,jsonb_build_object('legacySettings',
                    CASE WHEN jsonb_typeof(settings_json->'legacySettings')='object' THEN
                        jsonb_build_object('sourceLessonId',settings_json->'legacySettings'->'sourceLessonId',
                                           'sourceMaterialKey',settings_json->'legacySettings'->'sourceMaterialKey')
                    ELSE settings_json->'legacySettings' END)
                    FROM curriculum.components WHERE module_catalogue_id=ANY(%s) AND id=ANY(%s)''', connections['enrolment']),
                    [settings_modules, settings_ids])
                settings = dict(cur.fetchall())
        with projection_stage('activity_dates'):
            dates = read_builder_activity_dates(cur, ids, **({'resolved_metadata': resolved} if resolved is not None else {})) if subject_id is None and purpose != 'search' else {}
    selected_courses = courses if subject_id is None and purpose == 'catalogue' else []
    with projection_stage('historical_facts'):
        definitions, done, started, hours, record_ids = course_facts(owner, records, selected_courses)
    metadata = dict(covers=covers, builder_subjects=builder, current_subjects=current, activity_dates=dates,
        imported_courses=imports, replacement_courses=replacements, previous_learning_groups=groups,
        replacement_settings=settings, record_ids=record_ids, modules=modules,
        free_course_module_ids=resolved.get('free_course_module_ids', []) if resolved is not None else [])
    metadata['progress_transfers'] = transfers
    if getattr(source, '_learner_plan_only', False) and purpose == 'catalogue':
        from .training_plan_completion import annotate_source_completion
        # Transfers retain their existing approval/frozen-lineage policy. An
        # import crosswalk must not add credit around a reviewed transfer.
        native['components'] = annotate_source_completion(owner, native['components'], records,
            excluded_modules={item['moduleId'] for item in transfers})
    return assigned, ids, records, native, courses, definitions, done, started, hours, metadata, credits


def historical_free_course_ids(cards):
    """Resolve Free Course copies of owned Old LMS cards using import IDs."""
    legacy_cards = [card for card in cards if card['source'] == 'legacy' and not card.get('previousLearningFor')]
    refs = [card['id'].removeprefix('legacy:') for card in legacy_cards]
    if not refs:
        return {}
    placeholders = ', '.join(['%s'] * len(refs))
    # The MBA import retained its original module ID in the Free Course ID.
    # A live programme module or an ambiguous match keeps the legacy card in My courses.
    matches = canonical.query(f'''WITH lineage AS (
        SELECT sc.source_course_ref, min(sc.curriculum_module_ref) AS curriculum_module_ref,
               min(legacy.module_id) AS module_id
        FROM curriculum.source_courses sc
        JOIN "MBA".course_curriculum legacy ON cast(legacy.course_id AS text)=sc.source_course_ref
        WHERE sc.source_course_ref IN ({placeholders})
          AND sc.source_system='old_lms' AND sc.deleted_at IS NULL
        GROUP BY sc.source_course_ref
        HAVING count(DISTINCT sc.id)=1 AND count(DISTINCT legacy.module_id)=1
    ), matches AS (
        SELECT lineage.source_course_ref, min(f.id) AS free_course_id
        FROM lineage JOIN curriculum.free_courses f
          ON f.id IN ('FREECOURSE-MM-' || lineage.module_id, 'FREECOURSE-MBA-' || lineage.module_id)
        WHERE {current_status_sql('f')}
          AND NOT EXISTS (
              SELECT 1 FROM curriculum.modules m
              WHERE m.module_catalogue_id IN (lineage.curriculum_module_ref, lineage.module_id, f.id)
                AND m.source_type IS DISTINCT FROM 'free_course'
                AND {current_module_sql('m')}
          )
        GROUP BY lineage.source_course_ref
        HAVING count(DISTINCT f.id)=1
    )
    SELECT source_course_ref, free_course_id FROM matches
    WHERE free_course_id IN (
        SELECT free_course_id FROM matches GROUP BY free_course_id HAVING count(*)=1
    )''', refs)
    free_ids = {f"legacy:{row['source_course_ref']}": row['free_course_id'] for row in matches}
    for card in legacy_cards:
        display_id = HISTORICAL_FREE_COURSE_DISPLAY_IDS.get((card['id'], card.get('moduleId')))
        if display_id:
            free_ids.setdefault(card['id'], display_id)
    return free_ids


@weekly_read_scope()
@request_read_scope()
@schedule_read_scope()
def read_catalogue(source, kind, owner, *, upcoming_only=False, card_metrics_only=False, progress_only=False):
    assigned, ids, records, native, courses, definitions, done, started, hours, metadata, credits = load_context(
        source, owner, approved_replacements_only=True)
    modules = metadata['modules']
    ksb_mappings = None
    if not upcoming_only and not progress_only:
        from .my_learning_ksbs import read_card_ksb_mappings
        # Hidden Free courses still participate in global identity/lineage
        # reconciliation above, but their card percentages are never returned.
        # Keep every placement of a visible component ID in the mapping read.
        free_ids = set(metadata.get('free_course_module_ids', []))
        mapping_native = native
        if free_ids:
            # A hidden native import can contribute continuation activities to
            # a visible historical card, so retain its mappings too.
            hidden_only_ids = free_ids - {ref[8:] for ref in metadata['imported_courses']
                if ref.startswith('current:')}
            visible_ids = {str(c['componentId']) for bucket in ('components', 'retiredQuizComponents')
                for c in native.get(bucket, []) if c.get('componentId') and c.get('moduleId') not in hidden_only_ids}
            mapping_native = {**native, **{bucket: [c for c in native.get(bucket, [])
                if str(c.get('componentId')) in visible_ids] for bucket in ('components', 'retiredQuizComponents')}}
        with projection_stage('card_ksbs'):
            ksb_mappings = read_card_ksb_mappings(owner, mapping_native, metadata['record_ids'])
            if card_metrics_only:
                from .my_learning_ksbs import read_catalogue_ksb_mappings
                # Employer percentages include unstarted imported assignments.
                # Preserve recorded mappings (including explicitly empty ones)
                # and the ordinary learner catalogue's existing contract.
                ksb_mappings = {**read_catalogue_ksb_mappings(owner, definitions), **ksb_mappings}
    with projection_stage('card_aggregation'):
        cards, summary = assemble_cards(native, metadata['current_subjects'], courses, definitions, done, started, hours, metadata, records, modules, credits,
                                       show_current_replacements=True, ksb_mappings=ksb_mappings,
                                       mark_replacement_history=progress_only)
        if not progress_only:
            planned_modules = with_legacy_targets(cards, modules)
            for card in cards:
                module = planned_modules.get(card.get('moduleId') or card['id'].removeprefix('current:')) or {}
                if is_imported_module(card['id'], module):
                    card['plannedHours'] = planned_hours(card['id'], module, owner)
                    if card.get('planModule') is not None:
                        card['planModule'] = {**card['planModule'], 'total_otjh': card['plannedHours']}
        # Standalone assignments open from Free courses. Keep their ownership,
        # content and actual-hours records intact; this is only the My courses list.
        free_ids = set(metadata.get('free_course_module_ids', []))
        free_cards = []
        if free_ids:
            free_cards = [card for card in cards if (card.get('moduleId') or (
                card['id'][8:] if card['id'].startswith('current:') else None)) in free_ids]
            cards = [card for card in cards if (card.get('moduleId') or (
                card['id'][8:] if card['id'].startswith('current:') else None)) not in free_ids]
            summary = card_totals(cards)
    if progress_only:
        # Match My Learning's main catalogue, including its historical Free
        # Course routing. Counts include undated work and use the very same
        # import/transfer/completion calculation above, without covers, KSBs,
        # upcoming links or a second programme-hours response.
        historical_ids = historical_free_course_ids(cards)
        def compact(card):
            return {key: card[key] for key in (
                'id', 'moduleId', 'title', 'source', 'previousLearningFor', 'importedCourseRef',
                'freeCourseId', 'activityCount', 'completedActivityCount', 'progress') if key in card}
        free_cards.extend({**card, 'freeCourseId': historical_ids[card['id']]}
                          for card in cards if card['id'] in historical_ids)
        return {'modules': [compact(card) for card in cards if card['id'] not in historical_ids],
                'freeCourseCards': [compact(card) for card in free_cards], 'assignedModuleIds': ids}
    if card_metrics_only:
        # Employer observers need the exact learner card activities, points and hours,
        # without covers, upcoming navigation or programme-wide hour reads.
        return {'modules': [{key: card.get(key) for key in ('id', 'moduleId', 'activityCount', 'completedActivityCount', 'progress',
                                                         'ksbProgress', 'actualHours', 'plannedHours', 'planModule')
                             if key != 'plannedHours' or key in card}
                            for card in cards]}
    if upcoming_only:
        # Reuse native completion before selecting deadlines, just as the
        # initial catalogue does. No cover or programme metric reads on expansion.
        return dict(upcoming=upcoming_links(source,kind,ids,native,metadata,{c['id'] for c in cards}))
    historical_ids = historical_free_course_ids(cards)
    from .my_learning_activity import card_teaching_activity
    with projection_stage('teaching_activity'):
        module_activity = card_teaching_activity(cards)
    covers = metadata['covers']
    for card in cards:
        # Historical courses reuse artwork only when their canonical source
        # membership records an exact module identity. Never infer by title.
        cover_ref = (f"current:{card['moduleId']}" if card['source'] == 'legacy'
                     and card.get('moduleId') else card['id'])
        card['cover'] = covers.get(cover_ref) or None
        if card['id'] in historical_ids:
            card['freeCourseId'] = historical_ids[card['id']]
        # Native module identity is encoded by its stable navigation ID.
        if card['source'] == 'current':
            card.pop('moduleId', None)
    with projection_stage('programme_hours'):
        planned = canonical.programme_planned_hours(source.pk, owner=owner) if journal_enabled() else None
        if not journal_enabled():
            targets = canonical.targets_for(owner)
            planned = sum(targets.values()) if targets else None
        actual = round(sum(canonical.recorded_seconds(r) for r in canonical.main_programme_records(records)
                           if canonical.counts_as_actual(r))/3600, 4)
    with projection_stage('upcoming'):
        upcoming = upcoming_links(source, kind, ids, native, metadata, {c['id'] for c in cards}, limit=4)
    return dict(learner=dict(id=str(source.pk),kind=kind,name=owner['name'],programme=owner.get('programme') or '',cohort=str(source.cohort or ''),group=str(source.group or '')),
        summary=summary, modules=cards, moduleActivity=module_activity, otjh=dict(actual=actual,planned=planned),
        upcoming=upcoming[:3], hasMoreUpcoming=len(upcoming)>3)


def upcoming_links(source, kind, ids, native, metadata, visible, *, limit=None):
    """Navigation facts only: no attendance, join URLs or full session projection."""
    from .subject_content import clean_text
    from heapq import nsmallest
    from itertools import chain
    now = datetime.now(timezone.utc)
    today = now.astimezone(UK).date().isoformat()
    visible_current = {ref for ref in visible if ref.startswith('current:')}
    def assignment_links():
        for c in native['components']:
            if f"current:{c.get('moduleId')}" not in visible_current or c.get('type') not in ('assignment','checkpoint'):
                continue
            p = metadata['activity_dates'].get(c.get('componentId')) or {}
            if not native_done(c,native) and (p.get('due_timing') or '').lower()=='end of week' and (p.get('week_end') or '')>=today:
                yield dict(id=f"deadline:native:{c['componentId']}", title=c['component'], type=c['type'], date=p['week_end'],
                    href=f"/learner/component/{kind}/{source.pk}/{quote(c['componentId'],safe='')}", online=False)
    # Resolve shared delivery owners exactly as the canonical schedule reader.
    # Bound future rows in SQL and omit attendance/evidence and unused columns.
    sessions = canonical.query('''WITH RECURSIVE owners(module_id,owner_id,depth) AS (
        SELECT m.module_catalogue_id,coalesce(nullif(btrim(m.teams_shared_source_module_id),''),m.module_catalogue_id),0
        FROM curriculum.modules m WHERE m.module_catalogue_id=ANY(%s)
        UNION ALL SELECT owners.module_id,btrim(m.teams_shared_source_module_id),owners.depth+1
        FROM owners JOIN curriculum.modules m ON m.module_catalogue_id=owners.owner_id
        WHERE coalesce(btrim(m.teams_shared_source_module_id),'')<>'' AND owners.depth<5
    ), delivery AS (SELECT DISTINCT ON (module_id) module_id,owner_id FROM owners ORDER BY module_id,depth DESC)
    SELECT coalesce(o.id,s.id)::text AS id, s.id::text AS series_id,delivery.module_id,
        target.title,coalesce(o.scheduled_start,s.start_datetime) AS start,
        coalesce(nullif(o.join_url,''),nullif(s.join_url,'')) IS NOT NULL AS online
    FROM delivery JOIN curriculum.live_sessions s ON s.module_catalogue_id=delivery.owner_id
    JOIN curriculum.modules target ON target.module_catalogue_id=delivery.module_id
    LEFT JOIN curriculum.live_session_occurrences o ON o.live_session_id=s.id
    WHERE lower(s.status) NOT IN ('cancelled','deleted','failed','superseded')
      AND (o.id IS NULL OR lower(o.status) NOT IN ('cancelled','deleted','failed','superseded'))
      AND lower(coalesce(nullif(o.status,''),nullif(s.status,''),'scheduled')) NOT IN ('canceled','completed')
      AND (o.id IS NOT NULL OR s.repeat_pattern IS NULL OR s.repeat_pattern IN ('none',''))
      AND coalesce(o.scheduled_start,s.start_datetime)>=%s
    ORDER BY coalesce(o.scheduled_start,s.start_datetime),delivery.module_id,coalesce(o.id,s.id)
    LIMIT %s''', [ids,now.replace(tzinfo=None),limit]) if ids else []
    # Sessions need their existing action links, not activity or week catalogues.
    component_ids = defaultdict(list)
    for c in native['components']:
        if c.get('type') == 'live_session' and f"current:{c.get('moduleId')}" in visible_current:
            component_ids[c['moduleId']].append(c)
    session_links = []
    for session in sessions:
        start = session['start'].isoformat() if isinstance(session['start'], datetime) else str(session['start'])
        candidates = component_ids.get(session['module_id'],[])
        linked = [c for c in candidates if c.get('teamsLiveSessionId') in (session['id'],session['series_id'])]
        exact = [c for c in candidates if c.get('sessionDateTimeUtc') and session_instant(c['sessionDateTimeUtc'])==session_instant(start)]
        dated = [c for c in candidates if (metadata['activity_dates'].get(c['componentId']) or {}).get('date')==start[:10] or c.get('sessionDate')==start[:10]]
        matches = linked if len(linked)==1 else exact if len(exact)==1 else dated if len(dated)==1 else []
        href = f"/learner/my-learning/{kind}/{source.pk}?subject={quote('current:'+session['module_id'],safe='')}"
        if len(matches)==1:
            href=f"/learner/component/{kind}/{source.pk}/{quote(matches[0]['componentId'],safe='')}?week={quote(matches[0].get('week') or '',safe='')}"
        session_links.append(dict(id=f"session:{session['module_id']}:{session['id']}",title=clean_text(session['title']) or 'Live session',type='session',
            date=session_instant(start).isoformat(),href=href,online=session['online']))
    candidates = chain(assignment_links(),session_links)
    order = lambda item: (item['date'],item['id'])
    return nsmallest(limit,candidates,key=order) if limit else sorted(candidates,key=order)


def read_search(source, owner, term, offset):
    context = load_context(source, owner, purpose='search')
    _, _, records, native, courses, definitions, done, started, hours, metadata, credits = context
    # Validate the authoritative membership exclusions before applying them in
    # SQL. Return course identities, never a matching activity-title catalogue.
    canonical.learner_course_catalogue(courses,[])
    excluded = [str(c['source_course_ref'])+':'+ref for c in courses
        for ref in (canonical.decoded(c.get('verified_catalogue_scope')) or {}).get('excluded_activity_refs',[])]
    excluded.extend(str(c['source_course_ref'])+':'+ref for c in courses
        for ref in (c.get('demo_progress') or {}).get('excluded_activity_refs',[]))
    found = canonical.query('''SELECT DISTINCT c.source_course_ref
        FROM curriculum.source_activities a JOIN curriculum.source_courses c ON c.id=a.source_course_id
        WHERE a.source_course_id=ANY(%s) AND a.deleted_at IS NULL AND c.deleted_at IS NULL
          AND a.source_system='old_lms' AND position(lower(%s) in lower(a.source_activity_title))>0
          AND NOT ((c.source_course_ref::text || ':' || a.source_activity_id)=ANY(%s))
        ORDER BY c.source_course_ref''', [[c['id'] for c in courses],term,excluded]) if courses else []
    legacy_matches = {f"legacy:{int(row['source_course_ref'])}" for row in found}
    cards, _ = assemble_cards(native,metadata['current_subjects'],courses,definitions,done,started,hours,
        metadata,records,metadata['modules'] or {},credits,search=term.lower(),show_current_replacements=True)
    matches = [dict(id=c['id']) for c in cards if c['_matches'] or c['id'] in legacy_matches]
    return dict(matches=matches[offset:offset+50], nextOffset=offset+50 if len(matches)>offset+50 else None)


def read_module(source, kind, owner, subject_id):
    from .weekly_learning import build_learning_content_summary
    from .student_activity_data import summarize_activities
    from .training_plan_dashboard import plan_sessions
    from .dashboard_training import module_rows
    from .mappers import stored_training_plan
    from .subject_content import clean_text

    if subject_id.startswith('unlinked:'):
        title = clean_text(subject_id[9:]).casefold()
        if title:
            saved = stored_training_plan(source) or []
            matches = {str(entry['moduleId']) for entry in saved
                       if entry.get('moduleId') and clean_text(entry.get('moduleTitle')).casefold() == title}
            has_idless = any(not entry.get('moduleId') and clean_text(entry.get('moduleTitle')).casefold() == title
                             for entry in saved)
            if not has_idless and len(matches) == 1:
                subject_id = f'current:{next(iter(matches))}'

    assigned, ids, records, native, courses, definitions, done, started, hours, metadata, credits = load_context(source, owner, subject_id)
    owned = {f"legacy:{int(c['source_course_ref'])}":c for c in courses}
    valid = {f'current:{mid}' for mid in ids} | set(owned) | {f"unlinked:{entry['moduleTitle']}" for entry in assigned if not entry.get('moduleId') and entry.get('moduleTitle')}
    if subject_id and not subject_id.startswith(('current:', 'legacy:', 'unlinked:', 'activity:')) and subject_id in ids:
        subject_id = 'current:' + subject_id
    if subject_id.startswith('activity:'):
        target = subject_id[9:]
        native_matches = {f"current:{c['moduleId']}" if c.get('moduleId') else f"unlinked:{c.get('module')}"
            for c in [*native['components'], *native.get('retiredQuizComponents', [])] if c.get('componentId') == target}
        old_matches = set()
        if target.startswith(('catalogue:', 'la:')):
            bits = target.split(':')
            if len(bits) >= 3 and f'legacy:{bits[1]}' in owned:
                old_matches.add(f'legacy:{bits[1]}')
        elif target.startswith('record:'):
            for record in records:
                if str(record['id']) == target[7:]:
                    old_matches.update(f"legacy:{source['source_course_ref']}" for source in record.get('sources', [])
                        if source.get('source_system') == 'old_lms' and f"legacy:{source.get('source_course_ref')}" in owned)
        elif target.isdigit():
            matches = canonical.query('''SELECT DISTINCT c.source_course_ref FROM curriculum.source_activities a
                JOIN curriculum.source_courses c ON c.id=a.source_course_id
                WHERE a.source_course_id=ANY(%s) AND a.deleted_at IS NULL AND a.source_system='old_lms'
                  AND a.source_activity_id IN (%s,%s)''', [[c['id'] for c in courses], 'material:'+target, 'quiz:'+target])
            old_matches.update('legacy:'+str(row['source_course_ref']) for row in matches)
        matches = native_matches | old_matches
        if len(matches) != 1:
            raise ServiceError('This evidence activity is unavailable or ambiguous.', 'activity_not_found', 404)
        subject_id = next(iter(matches))
    if subject_id not in valid:
        raise ServiceError("Module not found in this learner's plan.", 'module_not_found', 404)
    links = {**metadata['imported_courses'], **metadata['replacement_courses']}
    transfers = metadata.get('progress_transfers', [])
    approved = {f"current:{item['moduleId']}": item for item in transfers if item['status'] == 'approved'}
    old = links.get(subject_id)
    if subject_id in metadata['imported_courses'] and old in owned and Counter(links.values())[old] == 1 and subject_id not in approved:
        subject_id = old
    mid = subject_id[8:] if subject_id.startswith('current:') else owned.get(subject_id,{}).get('curriculum_module_ref')
    scope_ids = [mid] if mid in ids else []
    course_refs = [str(owned[subject_id]['source_course_ref'])] if subject_id.startswith('legacy:') else []
    from .my_learning_completion import course_completion
    activity = canonical.source_subjects(source.pk,summarize_activities,owner=owner,records=records,
        include_totals=False,course_ids=course_refs,module_ids=[],completion=course_completion,
        preserve_undated_sections=True) if course_refs else None
    if activity:
        record_times = {str(record['id']): last_activity_at(record) for record in records}
        for item in activity['activities']:
            saved_at = max((record_times.get(str(ref)) or '' for ref in item.get('record_ids', [])), default='')
            if saved_at:
                item['last_activity_at'] = saved_at
    demo_course = owned.get(subject_id)
    if activity and (demo_course or {}).get('demo_progress'):
        excluded = set(demo_course['demo_progress']['excluded_activity_refs'])
        activity.update(summarize_activities([row for row in activity['activities']
            if f"{row.get('catalogue_kind')}:{row.get('source_activity_id')}" not in excluded]))
    from .imported_course_continuation import continuation_cutoffs, continuation_components, teaching_date
    continuation_dates, continuation_weeks = {}, []
    if activity and scope_ids:
        cutoff = continuation_cutoffs(metadata, {subject_id: activity.get('activities', [])}).get('current:' + mid)
        if cutoff:
            from .builder_activity_dates import read_builder_activity_dates
            with connections['enrolment'].cursor() as cur:
                continuation_dates = read_builder_activity_dates(cur, scope_ids)
                candidate_ids = [ident for ident, placement in continuation_dates.items()
                                 if teaching_date(placement) > cutoff['afterDate']]
                if candidate_ids:
                    cur.execute(read_sql(f'''SELECT DISTINCT c.week_id FROM curriculum.components c
                        JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
                        WHERE c.module_catalogue_id=ANY(%s) AND c.id=ANY(%s)
                          AND {visible_child_sql('c')} AND {visible_week_sql('w')}''', connections['enrolment']), [scope_ids,candidate_ids])
                    continuation_weeks = [row[0] for row in cur.fetchall()]
    selected = copy(source)
    native_scope_ids = scope_ids if subject_id.startswith('current:') or continuation_weeks else []
    chosen_plan = [entry for entry in assigned if (entry.get('moduleId') in native_scope_ids
        if mid else subject_id.startswith('unlinked:') and not entry.get('moduleId') and entry.get('moduleTitle')==subject_id[9:])]
    selected.training_plan = chosen_plan
    selected.learning_plan = chosen_plan
    selected._canonical_training_plan = chosen_plan
    progress = tuple(native.get(bucket,[]) for bucket in ('quizAttempts','videoProgress','componentProgress'))
    detail = build_learning_content_summary(selected,source.pk,learning_summary=True,assigned_modules=chosen_plan,
        progress=progress,strict=True,include_component_details=True,
        **({'week_ids':continuation_weeks} if continuation_weeks else {}))
    global_by_id = {c.get('componentId'):c for c in [*native['components'],*native.get('retiredQuizComponents',[])] if c.get('componentId')}
    detail['components'] = [{**{k:v for k,v in c.items() if k != 'previousLearning'},
                            **{k:global_by_id.get(c.get('componentId'),{}).get(k) for k in ('attendanceCompleted', 'sourceCompleted') if k in global_by_id.get(c.get('componentId'),{})}}
                            for c in detail['components'] if (c.get('moduleId') in native_scope_ids if mid else c.get('module')==subject_id[9:])]
    detail['retiredQuizComponents'] = [{k:v for k,v in c.items() if k != 'previousLearning'} for c in native.get('retiredQuizComponents',[]) if c.get('moduleId') in native_scope_ids]
    from .replacement_learning import project_approved_learning, approved_retained_components
    detail['components'] = project_approved_learning(detail['components'], metadata['replacement_settings'], transfers)
    # Explicitly retained (unmatched) old components have no destination
    # component to attach to; add them the same way assemble_cards does.
    detail['retiredQuizComponents'] = [*detail['retiredQuizComponents'], *approved_retained_components(transfers, native_scope_ids)]
    component_set = {c.get('componentId') for c in [*detail['components'],*detail['retiredQuizComponents']]}
    quiz_ids = {str((c.get('quizMeta') or {}).get('quizId')) for c in detail['components'] if c.get('isQuiz')}
    detail['quizAttempts'] = [a for a in native['quizAttempts'] if a.get('componentId') in component_set if a.get('componentId')] + [a for a in native['quizAttempts'] if not a.get('componentId') and str(a.get('quizId')) in quiz_ids]
    for bucket in ('videoProgress','componentProgress'):
        detail[bucket]=[r for r in native[bucket] if r.get('componentId') in component_set]
    from .teams_attendance import annotate_attendance_completion
    from .live_session_progress import read_live_credits, supplement_component_progress
    detail['components'] = annotate_attendance_completion(detail['components'], source._case_file_profile)
    credits = read_live_credits(source, **({'components':detail['components']} if continuation_weeks else {'module_ids':native_scope_ids}))
    detail['componentProgress'] = supplement_component_progress(detail['componentProgress'], credits)
    detail['name']=owner['name']
    detail['modules']=[subject_id[9:]] if subject_id.startswith('unlinked:') else list(dict.fromkeys(c.get('module') for c in detail['components'] if c.get('module')))
    with connections['enrolment'].cursor() as cur:
        modules=module_rows(cur,scope_ids,rich_id=mid) if scope_ids else {}
        sessions=plan_sessions(cur,str(source.email or '').strip().casefold(),scope_ids) if scope_ids else []
    if subject_id.startswith('legacy:') and mid and mid not in modules:
        targets = with_legacy_targets([{'id': subject_id, 'moduleId': mid}], modules)
        if mid in targets:
            from .training_plan_dashboard import plan_module
            modules[mid] = plan_module({**targets[mid], 'title': owned[subject_id]['source_course_title']})
    if mid in modules:
        modules[mid] = {**modules[mid], 'total_otjh': planned_hours(subject_id, modules[mid], owner)}
    visible_refs = {subject_id, *(f'current:{value}' for value in scope_ids), *(f'legacy:{value}' for value in course_refs)}
    clean_metadata={k:{ref:value for ref,value in metadata[k].items() if ref in visible_refs}
        for k in ('covers','builder_subjects','imported_courses','replacement_courses','previous_learning_groups')}
    clean_metadata['current_subjects']=[m for m in metadata['current_subjects'] if m['id'] in native_scope_ids]
    historical_ref = (approved.get(subject_id) or {}).get('courseRef') or links.get(subject_id) or subject_id
    historical = owned.get(historical_ref, {}).get('legacyProgressReference')
    if historical is not None:
        clean_metadata['legacy_progress_references'] = {subject_id: historical}
    if continuation_weeks:
        clean_metadata['imported_continuations'] = continuation_components(metadata,
            {subject_id:activity.get('activities', [])},detail['components'],continuation_dates)
    if transfers:
        clean_metadata['approved_transfers'] = {ref: item['courseRef'] for ref,item in approved.items() if ref in visible_refs}
        clean_metadata['module_credits'] = {}
    transfer = approved.get(subject_id)
    if transfer:
        from .progress_transfer_policy import merged_percent
        from .training_plan_dashboard import _canonical_module_progress
        from .live_session_progress import supplement_module_hours
        # Same stable identities as the catalogue; duplicate placements must not
        # inflate the denominator or count a completed component twice.
        components = {}
        for index, c in enumerate([*detail['components'], *detail['retiredQuizComponents']]):
            ident = c.get('componentId') or f"quiz:{(c.get('quizMeta') or {}).get('quizId') or str(c.get('week')) + ':' + str(index)}"
            components.setdefault(ident, c)
        component_ids = {ident for ident, c in components.items() if native_done(c, detail)}
        from .progress_transfer_policy import transfer_hour_records
        allocated = transfer_hour_records(records, transfer)
        reconciled = supplement_module_hours(_canonical_module_progress(allocated, list(modules.values())), allocated, credits)
        clean_metadata['module_credits'][subject_id] = {
            'progress': merged_percent(component_ids, len(components)), 'transferredProgress': transfer['percent'],
            'actualHours': reconciled.get(mid, {}).get('hours', {}).get('actual') or 0}
        if transfer.get('demoProgress'):
            clean_metadata['module_credits'][subject_id]['demoProgress'] = True
    from .progress_demo import credit as demo_credit
    demo = demo_credit(demo_course)
    if demo:
        clean_metadata.setdefault('module_credits', {})[subject_id] = demo
    pending = next((item for item in transfers if item['courseRef'] == subject_id), None)
    if pending:
        clean_metadata['module_credits'][subject_id] = {'progress': pending['percent'], 'actualHours': hours.get(pending['courseRef'][7:], 0), 'transferPending': pending['status'] == 'pending'}
        if pending.get('demoProgress'):
            clean_metadata['module_credits'][subject_id]['demoProgress'] = True
    from .builder_activity_dates import read_builder_activity_dates
    with connections['enrolment'].cursor() as cur:
        dates = continuation_dates or read_builder_activity_dates(cur, scope_ids)
    clean_metadata['activity_dates']={key:value for key,value in dates.items() if key in component_set}
    canonical_cover_ref = f'current:{mid}' if mid else None
    if subject_id.startswith('legacy:') and canonical_cover_ref in clean_metadata['covers']:
        clean_metadata['covers'][subject_id] = clean_metadata['covers'][canonical_cover_ref]
    if activity:
        activity['verification_status']='verified'
        activity['replacement_hours']={}
    # native_done caches sets while calculating transferred progress. They are
    # request-local lookup indexes, not part of the learner detail JSON contract.
    detail.pop('_completion', None)
    if getattr(source, '_learner_plan_only', False):
        owned_components = {str(component.get('componentId'))
            for module in chosen_plan for week in module.get('weeks', [])
            for component in week.get('components', []) if component.get('componentId')}
        for bucket in ('components', 'retiredQuizComponents'):
            detail[bucket] = [component for component in detail.get(bucket, [])
                if str(component.get('componentId')) in owned_components]
    return dict(subjectId=subject_id,detail=detail,activity=activity,metadata=clean_metadata,
        schedule=dict(modules=list(modules.values()),moduleLinks=clean_metadata['builder_subjects'],generatedAt=datetime.now(timezone.utc).isoformat()),sessions=sessions)


@require_GET
@local_catalogue_trace
@learner_self_or_staff(kwarg='pk')
@learner_journal_view
@cached_learner_read('my-learning')
def my_learning(request,kind,pk,subject_id=None,resource=None):
    model=SOURCE_MODELS.get(kind)
    if model is None:
        return JsonResponse({'error':'Learner not found.'},status=404)
    try:
        with projection_stage('source'):
            # load_context installs the normalized plan, so legacy JSON projection
            # cannot improve this read and must not become an assignment source.
            source=model.all_learners.only(*SOURCE_FIELDS).get(pk=pk)
            # Learner plan routes show normalized assignments, not historical
            # course memberships. Ordinary My Learning keeps its history view.
            source._learner_plan_only = request.GET.get('plan') == '1'
            source._learner_plan_active = request.GET.get('planStatus') != 'all'
        with projection_stage('owner'):
            owner=canonical.require_profile(pk)
        if resource == 'search':
            term = request.GET.get('q','').strip()
            try:
                offset = int(request.GET.get('offset',0))
            except ValueError:
                return JsonResponse({'error':'Invalid search offset.'},status=400)
            if len(term)>200 or offset<0:
                return JsonResponse({'error':'Invalid search.'},status=400)
            payload = read_search(source,owner,term,offset) if term else dict(matches=[],nextOffset=None)
        elif resource == 'upcoming':
            payload = read_catalogue(source,kind,owner,upcoming_only=True)
        else:
            payload=read_module(source,kind,owner,subject_id) if subject_id is not None else read_catalogue(source,kind,owner)
    except model.DoesNotExist:
        return JsonResponse({'error':'Learner not found.'},status=404)
    except ServiceError as error:
        return JsonResponse({'error':str(error)},status=error.status)
    except DatabaseError as exc:
        logger.error(
            "my_learning_query_failed kind=%s resource=%s type=%s sqlstate=%s",
            kind,
            resource or "catalogue",
            type(exc).__name__,
            safe_sqlstate(exc),
        )
        return JsonResponse({'error':'Could not load your learning. Please try again.'},status=503)
    with projection_stage('serialize'):
        response=JsonResponse(payload)
    response['Cache-Control']='private, no-store'
    return response
