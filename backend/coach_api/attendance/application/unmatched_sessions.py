"""Saved occurrence discovery for native, shared and explicitly replaced meetings."""
from curriculum_api.session_results import read
from curriculum_api import session_results as results
from learner_api.replaced_teams_attendance import REPLACED_ATTENDANCE_LATERAL_SQL

INVALID = ('cancelled', 'canceled', 'deleted', 'failed', 'superseded')


def review_targets(*, module_ids=None, series_id=None, since=None, page=None):
    if module_ids is not None and not module_ids:
        return []
    params = []
    scope = ''
    if module_ids is not None:
        scope = ' AND m.module_catalogue_id=ANY(%s)'
        params.append(list(module_ids))
    filters = ''
    if series_id:
        filters += ' AND source_o.live_session_id=%s'
        params.append(series_id)
    if since is not None:
        filters += " AND source_o.scheduled_end>=(%s::timestamptz AT TIME ZONE 'UTC')"
        params.append(since)
    pagination = ''
    if page is not None:
        pagination = ' LIMIT 11 OFFSET %s'
        params.append((page - 1) * 10)
    return read('''WITH RECURSIVE scope AS (
        SELECT m.module_catalogue_id,m.teams_shared_source_module_id
        FROM curriculum.modules m WHERE m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)''' + scope + '''
    ), shared AS (
        SELECT module_catalogue_id AS target_id,module_catalogue_id AS source_id,
            teams_shared_source_module_id AS next_id,ARRAY[module_catalogue_id]::text[] AS path,1 AS depth FROM scope
        UNION ALL
        SELECT shared.target_id,m.module_catalogue_id,m.teams_shared_source_module_id,
            shared.path || m.module_catalogue_id,shared.depth+1
        FROM shared JOIN curriculum.modules m ON m.module_catalogue_id=shared.next_id
        WHERE shared.depth<5 AND NOT m.module_catalogue_id=ANY(shared.path)
          AND m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)
    ), mapped AS (
        SELECT shared.target_id,coalesce(replaced_attendance.occurrence_id,o.id) AS occurrence_id
        FROM shared JOIN curriculum.live_sessions s ON s.module_catalogue_id=shared.source_id
        JOIN curriculum.live_session_occurrences o ON o.live_session_id=s.id
        ''' + REPLACED_ATTENDANCE_LATERAL_SQL + '''
        WHERE lower(btrim(s.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
          AND lower(btrim(o.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
    )
        SELECT DISTINCT source_o.live_session_id AS "seriesId",source_o.session_number AS "sessionNumber",
            mapped.target_id AS "moduleId",source_o.scheduled_start
        FROM mapped JOIN curriculum.live_session_occurrences source_o ON source_o.id=mapped.occurrence_id
        JOIN curriculum.live_sessions source_s ON source_s.id=source_o.live_session_id
        WHERE source_o.attendance_report_id IS NOT NULL
          AND source_o.scheduled_end <= (now() AT TIME ZONE 'UTC')
          AND lower(btrim(source_o.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
          AND lower(btrim(source_s.status)) NOT IN ('cancelled','canceled','deleted','failed','superseded')
        ''' + filters + ''' ORDER BY source_o.scheduled_start DESC,source_o.live_session_id,source_o.session_number,mapped.target_id''' + pagination, params)


def coach_modules(owner):
    """Current caseload AND effective plan membership, for both learner types."""
    from coach_api.caseload.infrastructure.profiles import fetch_attendance_caseload_rows
    from coach_api.weekly_learning import assignment_projection
    from learner_api.models import EnrolmentUser
    from learner_api.learning_plan import _effective_plan_ids, group_module_ids_bulk
    profiles = fetch_attendance_caseload_rows(owner, include_plan=False)
    by_source = {p.enrolment_id: p.id for p in profiles if p.enrolment_id}
    if not by_source:
        return {}
    # programme/group are read through the learner profile's placement
    # relations, not columns on this row, so only the id is loaded here.
    sources = list(assignment_projection(EnrolmentUser.all_learners.only(
        'id')).filter(pk__in=by_source))
    presets = group_module_ids_bulk([(s.programme, s.group) for s in sources])
    modules = {}
    for source in sources:
        source.training_plan, source.learning_plan = source._weekly_training_plan, source._weekly_learning_plan
        for module_id in _effective_plan_ids(source, presets):
            modules.setdefault(str(module_id), set()).add(by_source[source.pk])
    return modules


def saved_session(series_id, number, module_id):
    series = results.read('SELECT * FROM curriculum.live_sessions WHERE id=%s', [series_id])
    if not series or str(series[0].get('status', '')).lower() in INVALID:
        return None
    rows = results.result_rows(series[0], session_number=number, module_catalogue_id=module_id, attendance_only=True)
    session = next(iter(rows), None)
    if not session or str(session.get('state', '')).lower() in INVALID:
        return None
    return session


def confirmed_identity_learners(person, candidates, links):
    """Ownership evidence only: exact roster email or a reviewed email/record.

    Names and suggested matches never establish coach ownership. Every source
    record in a grouped guest must have the same explicit reviewed owner.
    Conflicting evidence deliberately leaves the identity with Curriculum.
    """
    email = str(person.get('email') or '').strip().casefold()
    owners = {c['learnerProfileId'] for c in candidates
              if email and str(c.get('email') or '').strip().casefold() == email}
    source_ids = set(person.get('sourceRecordIds') or [])
    record_owners = {source_id: set() for source_id in source_ids}
    for link in links:
        if link.get('automatic') or not link.get('revision'):
            continue
        profile = link.get('learnerProfileId')
        if profile is None:
            continue
        kind = link.get('identityKind')
        if kind == 'email' and email and str(link.get('aliasEmail') or '').strip().casefold() == email:
            owners.add(profile)
        elif kind == 'record':
            for source_id in source_ids.intersection(link.get('sourceRecordIds') or []):
                record_owners[source_id].add(profile)
    if record_owners:
        reviewed = set().union(*record_owners.values())
        if reviewed and (any(not values for values in record_owners.values()) or len(reviewed) != 1):
            return set()
        owners.update(reviewed)
    return owners if len(owners) == 1 else set()


def review_payload(session, module_id, allowed):
    candidates = [c for c in session.get('attendanceCandidates', []) if c['learnerProfileId'] in allowed]
    if not candidates:
        return None
    ids = {c['learnerProfileId'] for c in candidates}
    people = []
    for person in session.get('unmatchedAttendance', []):
        confirmed = confirmed_identity_learners(person, session.get('attendanceCandidates', []),
                                                session.get('linkedIdentities', []))
        if confirmed and confirmed.issubset(ids):
            people.append({**person, 'suggestedLearnerProfileId': next(iter(confirmed))})
    # No other learners' roster, identity history or recording URLs in this API.
    return {key: session.get(key) for key in ('id', 'seriesId', 'sessionNumber', 'title', 'startsAt', 'endsAt', 'reportReady')} | {
        'moduleId': module_id, 'participants': people, 'candidates': candidates,
    }
