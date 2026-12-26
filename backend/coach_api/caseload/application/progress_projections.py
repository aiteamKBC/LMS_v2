"""KSB fallback counts and latest learning activity for a whole caseload, read in bulk: the
achieved KSB codes, each learner's activity feed and the newest progress or feed entry.
"""

from coach_api.caseload.domain.ksb_progress import derive_ksb_status
from coach_api.caseload.domain.learner_rows import latest_learning_activity
from coach_api.shared.domain.values import list_or_empty, percentage
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from collections import defaultdict
from types import SimpleNamespace

from coach_api.caseload.application.ksb_details import ksb_target_lookup
from django.db import connections
from learner_api.ksb_codes import normalize_ksb_parent_code
from learner_api.ksb_domain import official_progress_relation
from learner_api.ksb_exclusions import and_not_excluded
from learner_api.models import LearnerProfile


def caseload_dashboard_progress_projections(rows, *, ksb_rows=None) -> dict[int, dict]:
    """Project established KSB fallback and activity metadata in bulk.

    Programme metrics belong exclusively to ``caseload_canonical_metrics``.
    KSB target-code counts remain the established Caseload fallback when the
    activity-point metric is unavailable; a ready canonical KSB metric overlays
    them later. Training-plan activity counts must never be copied here because
    they would overwrite the historical + native population with differently-
    scoped values such as 158 / 133.

    ``ksb_rows`` lets aggregate callers skip the historical KSB fallback for
    learners whose canonical KSB metric is already ready. Latest activity is
    still loaded for every row; only the redundant many-row KSB join is
    narrowed.
    """
    rows = list(rows or [])
    ksb_rows = rows if ksb_rows is None else list(ksb_rows or [])
    fallback_ids = {
        int(row.id) for row in ksb_rows if getattr(row, "id", None) is not None
    }
    completed_codes = caseload_completed_ksb_codes(ksb_rows)
    latest_activities = caseload_latest_learning_activities(rows)
    projections = {}
    for row in rows:
        target_codes = (
            set(ksb_target_lookup(row.ksbs)) if int(row.id) in fallback_ids else set()
        )
        achieved_codes = completed_codes.get(int(row.id), set()) & target_codes
        target_count = len(target_codes)
        completed_count = len(achieved_codes)
        available = target_count > 0
        latest = latest_activities.get(int(row.id)) or {}
        projections[int(row.id)] = {
            "ksbCompleted": completed_count if available else None,
            "ksbTarget": target_count if available else None,
            "ksbStatus": derive_ksb_status(completed_count, target_count) if available else "",
            "ksbProgress": percentage(completed_count, target_count) if available else 0,
            "ksbProgressAvailable": available,
            "lastActivity": latest.get("display"),
            "lastActivityDate": latest.get("date"),
            "lastActivityLabel": latest.get("label"),
        }
    return projections


def caseload_completed_ksb_codes(rows) -> dict[int, set[str]]:
    """Load achieved KSB codes for a caseload without hydrating progress rows."""
    learner_ids = [int(row.id) for row in rows or [] if getattr(row, "id", None) is not None]
    if not learner_ids:
        return {}
    result: dict[int, set[str]] = defaultdict(set)
    alias = get_learner_db_alias()
    from learner_api.progress_cache import rows_by_learner
    with connections[alias].cursor() as cursor:
        # Same statement; each learner's rows come from the shared progress
        # cache when their version is current (learner_api.progress_cache).
        # The caseload's own progress is scoped first (the relation's
        # ``canonical`` form): joining the unscoped relation planned it over
        # every learner and ran past the statement timeout for full caseloads.
        by_learner = rows_by_learner(
            cursor,
            '''WITH canonical AS MATERIALIZED (
                 SELECT p.id,p.learner_id,p.free_course_ref,p.free_component_ref
                 FROM "Learner".learner_progress_entries p
                 WHERE p.learner_id=ANY(%s) AND p.deleted_at IS NULL
                   AND p.passed IS NOT FALSE
                   AND btrim(lower(coalesce(p.kind,''))) <> 'activity_event'
                   AND (btrim(lower(coalesce(p.kind,''))) <> 'quiz' OR p.passed IS TRUE)
               )
               SELECT p.learner_id,k.ksb_code
               FROM canonical p
               JOIN ''' + official_progress_relation(progress_relation='canonical') + ''' k ON k.progress_id=p.id
               WHERE TRUE''' + and_not_excluded('k', connections[alias]),
            learner_ids, 0,
        )
        for learner_rows in by_learner.values():
            for learner_id, raw_code in learner_rows:
                code = normalize_ksb_parent_code(raw_code)
                if code:
                    result[int(learner_id)].add(code)
    return result


def learner_activity_feed_entries(row: LearnerProfile | SimpleNamespace, *, newest_first: bool = False) -> list[dict]:
    activity_reader = getattr(row, "activity_feed_entries", None)
    if callable(activity_reader):
        return [entry for entry in activity_reader(newest_first=newest_first) if isinstance(entry, dict)]
    return [entry for entry in list_or_empty(getattr(row, "activity_feed", [])) if isinstance(entry, dict)]


def caseload_latest_learning_activities(rows) -> dict[int, dict]:
    """Bulk-load at most two latest candidates per learner.

    The previous bulk query removed the HTTP N+1 but still transferred every
    historical progress row to Python. PostgreSQL now picks the newest normal
    progress row and newest feed row for each learner; Python retains the
    established cross-source date/title selection.
    """
    learner_ids = [int(row.id) for row in rows or [] if getattr(row, "id", None) is not None]
    if not learner_ids:
        return {}
    progress_by_learner: dict[int, list[dict]] = defaultdict(list)
    feed_by_learner: dict[int, list[dict]] = defaultdict(list)
    query = '''
        WITH progress_candidates AS (
            SELECT DISTINCT ON (learner_id)
                   learner_id, 'progress' AS source_kind, kind, component_title,
                   submitted_at, started_at, feed_kind, feed_title, feed_occurred_at
              FROM "Learner".learner_progress_entries
             WHERE learner_id = ANY(%s)
               AND COALESCE(kind, '') <> 'activity_event'
               AND COALESCE(submitted_at, started_at) IS NOT NULL
             ORDER BY learner_id, COALESCE(submitted_at, started_at) DESC,
                      entry_order ASC, id ASC
        ),
        feed_candidates AS (
            SELECT DISTINCT ON (learner_id)
                   learner_id, 'feed' AS source_kind, kind, component_title,
                   submitted_at, started_at, feed_kind, feed_title, feed_occurred_at
              FROM "Learner".learner_progress_entries
             WHERE learner_id = ANY(%s)
               AND NULLIF(BTRIM(feed_kind), '') IS NOT NULL
               AND COALESCE(feed_occurred_at, submitted_at) IS NOT NULL
             ORDER BY learner_id, COALESCE(feed_occurred_at, submitted_at) DESC,
                      entry_order ASC, id ASC
        )
        SELECT * FROM progress_candidates
        UNION ALL
        SELECT * FROM feed_candidates
    '''
    with connections[get_learner_db_alias()].cursor() as cursor:
        cursor.execute(query, [learner_ids, learner_ids])
        candidates = cursor.fetchall()

    for (
        learner_id, source_kind, kind, component_title, submitted_at,
        started_at, feed_kind, feed_title, feed_occurred_at,
    ) in candidates:
        profile_id = int(learner_id)
        if source_kind == "progress":
            progress_by_learner[profile_id].append({
                "kind": kind,
                "componentTitle": component_title,
                "submittedAt": submitted_at.isoformat() if submitted_at else "",
                "startedAt": started_at.isoformat() if started_at else "",
            })
        else:
            occurred_at = feed_occurred_at or submitted_at
            feed_by_learner[profile_id].append({
                "kind": feed_kind,
                "title": feed_title or component_title,
                "at": occurred_at.isoformat() if occurred_at else "",
            })

    activities = {}
    for profile_id in set(progress_by_learner) | set(feed_by_learner):
        candidate = latest_learning_activity(
            progress_by_learner.get(profile_id, []),
            feed_by_learner.get(profile_id, []),
        )
        if candidate:
            activities[profile_id] = candidate
    return activities
