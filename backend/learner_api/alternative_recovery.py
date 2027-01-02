"""Cohort-linked alternative delivery recovery.

Curriculum owns the delivery facts.  A cohort may have parallel groups with
one active Teams series per group; matching occurrence numbers in that
unambiguous layout are the same cohort delivery slot.  If a group has more
than one active series, this module deliberately returns no alternative: the
repository has no stronger authored-component relationship to choose safely.
"""
from collections import defaultdict
import re
from datetime import timezone as datetime_timezone
from types import SimpleNamespace

from django.db import connections
from django.db.models import Q
from django.db.models.expressions import RawSQL
from django.utils import timezone

from coach_api.models import CoachAbsenceReport
from curriculum_api.models import (
    LiveSession,
    LiveSessionOccurrence,
    ModuleAuthoringModule,
)

from .models import LearnerProfile


ALTERNATIVE_METHOD = "alternative"
ALTERNATIVE_KEY_PREFIX = "alternative:"
INACTIVE_STATUSES = {"cancelled", "canceled", "deleted", "failed", "superseded"}


def alternative_event_key(occurrence_id: str) -> str:
    return f"{ALTERNATIVE_KEY_PREFIX}{str(occurrence_id or '').strip()}"


def alternative_occurrence_id(event_key: str | None) -> str:
    value = str(event_key or "").strip()
    return value[len(ALTERNATIVE_KEY_PREFIX):] if value.startswith(ALTERNATIVE_KEY_PREFIX) else ""


def _active(value) -> bool:
    return str(value or "").strip().casefold() not in INACTIVE_STATUSES


def _module_key(value) -> str:
    """Compare copied deliveries without depending on their generated IDs.

    The curriculum UI appends ``copy`` when it creates the delivery for a
    second group, but the module and its session numbers still represent the
    same authored course.  The database does not retain a module-level source
    identifier for that copy, so ignore that generated suffix only at the end
    of the title.  Groups that meet on different days also name their copy by
    the weekday ("Martech - Thur" / "Martech - Fri"), so a trailing weekday is
    ignored as well; matching stays limited to one programme and cohort.
    """
    key = " ".join(str(value or "").split()).casefold()
    key = key[:-5].rstrip() if key.endswith(" copy") else key
    return _WEEKDAY_SUFFIX.sub("", key).rstrip()


# " - Thur", " (Fri)", " Monday" ... at the end of a module title.
_WEEKDAY_SUFFIX = re.compile(
    r"(?:\s*[-–—]\s*|\s+\(?)(mon(day)?|tue(s(day)?)?|wed(nesday)?|thu(r(s(day)?)?)?|fri(day)?|sat(urday)?|sun(day)?)\)?$"
)


def _matching_alternative_series(original_session, original_module, modules, sessions):
    """Resolve one unambiguous active series per other group for this module.

    A cohort can contain many modules and every module can have its own Teams
    series. Grouping every series only by group made an unrelated module with
    the same occurrence number look like a recovery session. Module copies have
    independent catalogue IDs, so their normalized authored title is the shared
    identity available across group deliveries.
    """
    original_module_id = str(original_module.module_catalogue_id)
    original_group_id = str(original_module.group_id)
    module_key = _module_key(original_module.title or original_session.module_title)
    if not module_key:
        return {}

    original_active = [
        session for session in sessions
        if str(session.module_catalogue_id or "") == original_module_id and _active(session.status)
    ]
    if len(original_active) != 1 or original_active[0].id != original_session.id:
        return {}

    candidate_modules = {
        str(module.module_catalogue_id): module
        for module in modules
        if str(module.group_id or "") != original_group_id
        and _module_key(module.title) == module_key
    }
    active_by_group = defaultdict(list)
    for session in sessions:
        module = candidate_modules.get(str(session.module_catalogue_id or ""))
        if module is not None and _active(session.status):
            active_by_group[str(module.group_id)].append((module, session))

    return {
        group_id: pairs[0]
        for group_id, pairs in active_by_group.items()
        if len(pairs) == 1
    }


def _local(value):
    if value is None:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value, datetime_timezone.utc)
    return timezone.localtime(value)


def _future_instant(value, now=None) -> bool:
    """Compare native UTC timestamps with Django's aware clock safely."""
    if not value:
        return False
    instant = (
        timezone.make_aware(value, datetime_timezone.utc)
        if timezone.is_naive(value)
        else value
    )
    reference = now or timezone.now()
    reference = (
        timezone.make_aware(reference, datetime_timezone.utc)
        if timezone.is_naive(reference)
        else reference
    )
    return instant > reference


def _usable_module(module) -> bool:
    return module is not None and all((module.programme_id, module.cohort_id, module.group_id))


def _recovery_modules(database):
    """Read delivery identity and labels through the canonical placement FKs."""
    return ModuleAuthoringModule.objects.using(database).only(
        'module_catalogue_id', 'title', 'programme_id', 'cohort_id', 'group_id',
    ).annotate(
        _group_display_name=RawSQL(
            '(SELECT g.group_name FROM curriculum.groups g WHERE g.group_id=modules.group_id)', [],
        ),
        _cohort_display_name=RawSQL(
            '(SELECT c.cohort_name FROM curriculum.cohorts c WHERE c.cohort_id=modules.cohort_id)', [],
        ),
    )


def eligible_alternative_occurrences(
    original_occurrence_id: str,
    *,
    at=None,
    database: str = "enrolment",
) -> list[dict]:
    """Return future parallel-group occurrences for one exact occurrence.

    `at` is the apology time.  This intentionally allows an alternative before
    or after the original lecture, provided the alternative has not started.
    """
    return eligible_alternatives_by_occurrence(
        [original_occurrence_id], at=at, database=database,
    ).get(str(original_occurrence_id), [])


def eligible_alternatives_by_occurrence(
    original_occurrence_ids,
    *,
    at=None,
    database: str = "enrolment",
) -> dict[str, list[dict]]:
    return _alternatives_by_occurrence(original_occurrence_ids, at=at, database=database)


def completed_alternatives_by_occurrence(original_occurrence_ids, *, at=None, database="enrolment"):
    """Equivalent completed deliveries; scheduling alone grants no attendance."""
    return _alternatives_by_occurrence(
        original_occurrence_ids, at=at, database=database, completed=True,
    )


def equivalent_alternatives_by_occurrence(original_occurrence_ids, *, at=None, database="enrolment"):
    """Find equivalent deliveries on any date; scheduling alone is not evidence."""
    return _alternatives_by_occurrence(original_occurrence_ids, at=at, database=database, all_occurrences=True)


def _alternatives_by_occurrence(original_occurrence_ids, *, at=None, database="enrolment", completed=False, all_occurrences=False):
    """``eligible_alternative_occurrences`` for many occurrences in a few queries.

    A learner's absence form lists every missed lecture with its alternatives;
    asking per lecture cost several round trips each (minutes for a long plan).
    The same rules are applied to rows read once.
    """
    ids = [str(value) for value in dict.fromkeys(original_occurrence_ids) if value]
    result = {occurrence_id: [] for occurrence_id in ids}
    if not ids:
        return result
    now = at or timezone.now()

    # Resolve original occurrence, series and delivery identity in one scoped
    # read. The previous ORM sequence paid three network round trips before it
    # could decide whether any original was usable.
    with connections[database].cursor() as cursor:
        cursor.execute('''SELECT o.id AS occurrence_id,o.live_session_id,o.session_number,
                o.scheduled_start,o.scheduled_end,o.status AS occurrence_status,
                s.module_catalogue_id,s.module_title,s.status AS session_status,
                m.title,m.programme_id,m.cohort_id,m.group_id,
                g.group_name,c.cohort_name
            FROM curriculum.live_session_occurrences o
            JOIN curriculum.live_sessions s ON s.id=o.live_session_id
            JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
            LEFT JOIN curriculum.groups g ON g.group_id=m.group_id
            LEFT JOIN curriculum.cohorts c ON c.cohort_id=m.cohort_id
            WHERE o.id=ANY(%s) ORDER BY o.id''', [ids])
        columns = [column[0] for column in cursor.description]
        original_rows = [dict(zip(columns, row)) for row in cursor.fetchall()]

    occurrences, sessions, first_module = {}, {}, {}
    for row in original_rows:
        occurrence = SimpleNamespace(
            id=row['occurrence_id'], live_session_id=row['live_session_id'],
            session_number=row['session_number'], scheduled_start=row['scheduled_start'],
            scheduled_end=row['scheduled_end'], status=row['occurrence_status'],
        )
        session = SimpleNamespace(
            id=row['live_session_id'], module_catalogue_id=row['module_catalogue_id'],
            module_title=row['module_title'], status=row['session_status'],
        )
        module = SimpleNamespace(
            module_catalogue_id=row['module_catalogue_id'], title=row['title'],
            programme_id=row['programme_id'], cohort_id=row['cohort_id'],
            group_id=row['group_id'], _group_display_name=row['group_name'],
            _cohort_display_name=row['cohort_name'],
        )
        if _active(occurrence.status):
            occurrences[occurrence.id] = occurrence
        if _active(session.status):
            sessions[session.id] = session
        first_module.setdefault(str(module.module_catalogue_id), module)

    contexts = {}
    for occurrence_id in ids:
        occurrence = occurrences.get(occurrence_id)
        session = sessions.get(occurrence.live_session_id) if occurrence else None
        module = first_module.get(str(session.module_catalogue_id)) if session else None
        if _usable_module(module) and occurrence.session_number is not None:
            contexts[occurrence_id] = (occurrence, session, module)
    if not contexts:
        return result

    # Every cohort's modules and series in two queries, however many cohorts
    # the lectures span; one query pair per cohort cost a round trip each.
    cohorts = {(module.programme_id, module.cohort_id) for _o, _s, module in contexts.values()}
    # All delivery modules, series and candidate occurrences for the relevant
    # cohorts are one joined read. LEFT joins retain modules/series with no
    # candidate occurrence because their presence is part of the ambiguity rule.
    pair_sql = ' OR '.join('(m.programme_id=%s AND m.cohort_id=%s)' for _ in cohorts)
    numbers = sorted({context[0].session_number for context in contexts.values()})
    instant_sql = '' if all_occurrences else (
        'AND o.scheduled_end<=%s' if completed else 'AND o.scheduled_start>%s'
    )
    params = [numbers]
    if not all_occurrences:
        params.append(now)
    for programme_id, cohort_id in sorted(cohorts):
        params.extend([programme_id, cohort_id])
    with connections[database].cursor() as cursor:
        cursor.execute(f'''SELECT m.module_catalogue_id,m.title,m.programme_id,m.cohort_id,m.group_id,
                g.group_name,c.cohort_name,
                s.id AS live_session_id,s.module_title,s.status AS session_status,
                o.id AS occurrence_id,o.session_number,o.scheduled_start,o.scheduled_end,
                o.status AS occurrence_status
            FROM curriculum.modules m
            LEFT JOIN curriculum.groups g ON g.group_id=m.group_id
            LEFT JOIN curriculum.cohorts c ON c.cohort_id=m.cohort_id
            LEFT JOIN curriculum.live_sessions s ON s.module_catalogue_id=m.module_catalogue_id
            LEFT JOIN curriculum.live_session_occurrences o
              ON o.live_session_id=s.id AND o.session_number=ANY(%s) {instant_sql}
            WHERE m.group_id IS NOT NULL AND m.group_id<>'' AND ({pair_sql})
            ORDER BY m.module_catalogue_id,s.id,o.scheduled_start,o.id''', params)
        columns = [column[0] for column in cursor.description]
        cohort_facts = [dict(zip(columns, row)) for row in cursor.fetchall()]

    modules_by_cohort, sessions_by_module = defaultdict(list), defaultdict(list)
    module_seen, session_seen, candidate_occurrences = set(), set(), {}
    for row in cohort_facts:
        module_id = str(row['module_catalogue_id'])
        if module_id not in module_seen:
            module_seen.add(module_id)
            modules_by_cohort[(row['programme_id'], row['cohort_id'])].append(SimpleNamespace(
                module_catalogue_id=row['module_catalogue_id'], title=row['title'],
                programme_id=row['programme_id'], cohort_id=row['cohort_id'],
                group_id=row['group_id'], _group_display_name=row['group_name'],
                _cohort_display_name=row['cohort_name'],
            ))
        if row['live_session_id'] and row['live_session_id'] not in session_seen:
            session_seen.add(row['live_session_id'])
            sessions_by_module[module_id].append(SimpleNamespace(
                id=row['live_session_id'], module_catalogue_id=row['module_catalogue_id'],
                module_title=row['module_title'], status=row['session_status'],
            ))
        if row['occurrence_id']:
            candidate_occurrences.setdefault(row['occurrence_id'], SimpleNamespace(
                id=row['occurrence_id'], live_session_id=row['live_session_id'],
                session_number=row['session_number'], scheduled_start=row['scheduled_start'],
                scheduled_end=row['scheduled_end'], status=row['occurrence_status'],
            ))
    cohort_rows = {}
    for cohort in cohorts:
        modules = modules_by_cohort.get(cohort, [])
        cohort_rows[cohort] = (modules, [
            series
            for catalogue_id in dict.fromkeys(str(module.module_catalogue_id) for module in modules)
            for series in sessions_by_module[catalogue_id]
        ])

    matched = {}
    for occurrence_id, (occurrence, session, module) in contexts.items():
        modules, cohort_sessions = cohort_rows[(module.programme_id, module.cohort_id)]
        series = _matching_alternative_series(session, module, modules, cohort_sessions)
        if series:
            matched[occurrence_id] = series
    if not matched:
        return result

    series_ids = {pair[1].id for series in matched.values() for pair in series.values()}
    numbers = {contexts[occurrence_id][0].session_number for occurrence_id in matched}
    candidates = sorted(
        (occurrence for occurrence in candidate_occurrences.values()
         if occurrence.live_session_id in series_ids and occurrence.session_number in numbers),
        key=lambda occurrence: (occurrence.scheduled_start, occurrence.id),
    )
    for occurrence_id, series in matched.items():
        original = contexts[occurrence_id][0]
        session_context = {pair[1].id: (group_id, pair[0]) for group_id, pair in series.items()}
        for occurrence in candidates:
            if occurrence.session_number != original.session_number or not _active(occurrence.status):
                continue
            group_id, module = session_context.get(occurrence.live_session_id, (None, None))
            session = series[group_id][1] if group_id in series else None
            if module is None or session is None:
                continue
            start, end = _local(occurrence.scheduled_start), _local(occurrence.scheduled_end)
            result[occurrence_id].append({
                **({"moduleCatalogueId": str(module.module_catalogue_id)} if completed or all_occurrences else {}),
                "id": occurrence.id,
                "sessionId": f"teams:{occurrence.id}",
                "title": f"{session.module_title or module.title or 'Live session'} — Session {occurrence.session_number}",
                "dateIso": start.date().isoformat(),
                "startTime": start.strftime("%H:%M"),
                "endTime": end.strftime("%H:%M") if end else "",
                "groupId": str(module.group_id),
                "group": module._group_display_name or "",
                "cohortId": str(module.cohort_id),
                "cohort": module._cohort_display_name or "",
                "module": session.module_title or module.title or "",
            })
    return result


def validate_alternative_occurrence(
    original_occurrence_id: str,
    target_occurrence_id: str,
    *,
    at=None,
    database: str = "enrolment",
) -> dict | None:
    return next(
        (
            item
            for item in eligible_alternative_occurrences(
                original_occurrence_id, at=at, database=database,
            )
            if item["id"] == str(target_occurrence_id or "").strip()
        ),
        None,
    )


def alternative_target_details(
    event_key: str | None,
    *,
    include_join_url: bool = False,
    database: str = "enrolment",
) -> dict | None:
    occurrence_id = alternative_occurrence_id(event_key)
    if not occurrence_id:
        return None
    occurrence = LiveSessionOccurrence.objects.using(database).filter(pk=occurrence_id).first()
    if occurrence is None:
        return None
    session = LiveSession.objects.using(database).filter(pk=occurrence.live_session_id).first()
    if session is None:
        return None
    module = _recovery_modules(database).filter(
        module_catalogue_id=session.module_catalogue_id,
    ).first()
    if module is None:
        return None
    start, end = _local(occurrence.scheduled_start), _local(occurrence.scheduled_end)
    data = {
        "id": occurrence.id,
        "title": f"{session.module_title or module.title or 'Live session'} — Session {occurrence.session_number}",
        "dateIso": start.date().isoformat(),
        "startTime": start.strftime("%H:%M"),
        "endTime": end.strftime("%H:%M") if end else "",
        "groupId": str(module.group_id or ""),
        "group": module._group_display_name or "",
        "cohortId": str(module.cohort_id or ""),
        "cohort": module._cohort_display_name or "",
        "status": occurrence.status,
    }
    if include_join_url and _active(occurrence.status) and _future_instant(occurrence.scheduled_end):
        data["joinUrl"] = occurrence.join_url or session.join_url or ""
    return data


def alternative_target_details_bulk(
    event_keys,
    *,
    include_join_url: bool = False,
    database: str = "enrolment",
) -> dict[str, dict | None]:
    """Resolve recovery targets with one query per canonical delivery table."""
    occurrence_by_key = {
        str(event_key): alternative_occurrence_id(event_key)
        for event_key in event_keys
        if event_key and alternative_occurrence_id(event_key)
    }
    if not occurrence_by_key:
        return {}

    occurrences = {
        str(row.id): row
        for row in LiveSessionOccurrence.objects.using(database).filter(
            pk__in=set(occurrence_by_key.values())
        ).only(
            "id", "live_session_id", "session_number", "scheduled_start",
            "scheduled_end", "status", "join_url",
        )
    }
    sessions = {
        str(row.id): row
        for row in LiveSession.objects.using(database).filter(
            pk__in={row.live_session_id for row in occurrences.values()}
        ).only("id", "module_catalogue_id", "module_title", "join_url")
    }
    modules = {}
    for module in _recovery_modules(database).filter(
        module_catalogue_id__in={row.module_catalogue_id for row in sessions.values()}
    ):
        modules.setdefault(str(module.module_catalogue_id), module)

    result = {}
    for event_key, occurrence_id in occurrence_by_key.items():
        occurrence = occurrences.get(str(occurrence_id))
        session = sessions.get(str(occurrence.live_session_id)) if occurrence else None
        module = modules.get(str(session.module_catalogue_id)) if session else None
        if occurrence is None or session is None or module is None:
            result[event_key] = None
            continue
        start, end = _local(occurrence.scheduled_start), _local(occurrence.scheduled_end)
        data = {
            "id": occurrence.id,
            "title": f"{session.module_title or module.title or 'Live session'} â€” Session {occurrence.session_number}",
            "dateIso": start.date().isoformat(),
            "startTime": start.strftime("%H:%M"),
            "endTime": end.strftime("%H:%M") if end else "",
            "groupId": str(module.group_id or ""),
            "group": module._group_display_name or "",
            "cohortId": str(module.cohort_id or ""),
            "cohort": module._cohort_display_name or "",
            "status": occurrence.status,
        }
        if include_join_url and _active(occurrence.status) and _future_instant(occurrence.scheduled_end):
            data["joinUrl"] = occurrence.join_url or session.join_url or ""
        result[event_key] = data
    return result


def approved_alternative_guests(
    database: str = "enrolment", current_emails_by_enrolment: dict[int, str] | None = None,
    *, occurrence_ids=None,
) -> dict[str, set[str]]:
    """Current learner emails expected only for their approved target occurrence."""
    reports_query = CoachAbsenceReport.objects.filter(
        status=CoachAbsenceReport.STATUS_APPROVED,
        recovery_method=ALTERNATIVE_METHOD,
        catchup_event_key__startswith=ALTERNATIVE_KEY_PREFIX,
    )
    if occurrence_ids is not None:
        reports_query = reports_query.filter(catchup_event_key__in=[alternative_event_key(value) for value in occurrence_ids])
    if current_emails_by_enrolment is not None:
        if not current_emails_by_enrolment:
            return defaultdict(set)
        profile_ids = LearnerProfile.objects.using(database).filter(
            enrolment_id__in=current_emails_by_enrolment
        ).values_list('id', flat=True)
        reports_query = reports_query.filter(learner_profile_id__in=profile_ids)
    # learner_email was a denormalized display alias and is not part of the
    # current absence ledger.  Resolve the current canonical profile email for
    # every approved learner instead of reading a stale snapshot column.
    reports = list(reports_query.order_by().values("learner_profile_id", "catchup_event_key"))
    if not reports:
        return defaultdict(set)
    profiles = LearnerProfile.objects.using(database).filter(
        id__in=[report["learner_profile_id"] for report in reports]
    ).only('id', 'enrolment_id', 'email')
    current_emails = {
        profile.id: (
            current_emails_by_enrolment.get(profile.enrolment_id, '')
            if current_emails_by_enrolment is not None
            else str(profile.email or '').strip().casefold()
        )
        for profile in profiles
    }
    guests = defaultdict(set)
    for report in reports:
        occurrence_id = alternative_occurrence_id(report["catchup_event_key"])
        email = current_emails.get(report["learner_profile_id"])
        if occurrence_id and email:
            guests[occurrence_id].add(email)
    return guests
