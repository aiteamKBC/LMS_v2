"""Compact programme/module attendance counts, without activity bundles."""
import logging
import math
import re
import unicodedata

from django.db import connections
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from curriculum_api.schema_compat import active_condition
from curriculum_api.week_visibility import visible_child_sql, visible_week_sql
from login.permissions import learner_self_or_staff
from . import journal_sources
from .attendance_lectures import (
    ATTENDANCE_SOURCE_FIELDS, _component_for, _key, lecture_register,
    read_assigned_modules, session_key,
)
from .attendance_rules import attendance_outcome
from .dashboard_metrics import as_json
from .dashboard_overview import _attendance_module_name
from .learner_detail import SOURCE_MODELS
from .live_attendance_reporting import delivery_timeline, project_live_attendance
from .training_plan_dashboard import rows as dict_rows

log = logging.getLogger(__name__)


def _learning_only(title):
    # Match attendance/moduleGroups.ts, including unicode title normalization.
    title = unicodedata.normalize('NFKC', str(title or ''))
    title = re.sub(r'[\u2010-\u2015]', '-', title)
    title = re.sub(r'\s+', ' ', title).strip()
    return bool(re.search(r'(?:^|[-:]\s*)ksbs$', title, re.I) or
                re.fullmatch(r'safeguarding(?: for (?:learners|admins|training providers))?', title, re.I))


def read_classifications(module_ids):
    """Only occurrence mappings/classification; no quizzes, KSBs or progress."""
    if not module_ids:
        return []
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(f'''SELECT c.id,c.module_catalogue_id,c.type,
            jsonb_build_object(
                'teamsOccurrenceId',c.settings_json->'teamsOccurrenceId',
                'teamsLiveSessionId',c.settings_json->'teamsLiveSessionId',
                'sessionDate',c.settings_json->'sessionDate',
                'countsTowardLectureProgress',c.settings_json->'countsTowardLectureProgress',
                'legacySettings',CASE WHEN jsonb_typeof(c.settings_json->'legacySettings')='object'
                    THEN jsonb_build_object('teamsOccurrenceId',c.settings_json #> '{{legacySettings,teamsOccurrenceId}}')
                    ELSE c.settings_json->'legacySettings' END
            ) AS settings_json
            FROM curriculum.components c
            LEFT JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
            JOIN curriculum.modules m ON m.module_catalogue_id=c.module_catalogue_id
            JOIN curriculum.programmes p ON p.programme_id=m.programme_id
            WHERE c.module_catalogue_id=ANY(%s) AND c.type='live_session'
              AND {visible_child_sql('c')} AND {active_condition('p')}
              AND (w.id IS NULL OR {visible_week_sql('w')})
            ORDER BY c.display_order,c.id''', [module_ids])
        components = dict_rows(cursor)
    for component in components:
        settings = as_json(component.pop('settings_json'), {})
        component['settings'] = settings if isinstance(settings, dict) else {}
    return components


def _progress(rows):
    # Same precedence and denominator as attendance/lectureProgress.ts.
    unique = {row['id']: row for row in rows}
    result = dict(attended=0, total=len(unique), absent=0, upcoming=0, inProgress=0, unmarked=0)
    for row in unique.values():
        status, counted = row['outcome']
        if status == 'present' and counted:
            result['attended'] += 1
        elif status == 'absent' and counted:
            result['absent'] += 1
        elif status == 'upcoming':
            result['upcoming'] += 1
        elif status == 'in_progress':
            result['inProgress'] += 1
        else:
            result['unmarked'] += 1
    # JS Math.round, including .05 ties, rather than Python's ties-to-even.
    result['percent'] = math.floor(result['attended'] / result['total'] * 1000 + 0.5) / 10 if result['total'] else None
    return result


def read_lecture_progress(source):
    register = lecture_register(source)
    assigned = read_assigned_modules(source)
    native_ids = {row['module_catalogue_id'] for row in register if row.get('source') == 'microsoft-teams'}
    components = read_classifications([row['id'] for row in assigned if row['id'] in native_ids])
    by_module = {}
    for component in components:
        by_module.setdefault(component['module_catalogue_id'], []).append(component)
    now = timezone.now()
    projected = project_live_attendance(register, delivery_timeline(source.id), now=now)
    identity = lambda row: f"{session_key(row)}-{row['session_date'].isoformat()}"
    outcomes = {identity(row): attendance_outcome(row, now) for row in projected}
    options = {(f"native:{row['id']}", row['title']) for row in assigned if row.get('id') and row.get('title')}
    facts = []
    # Match the full workspace's order before deduplicating lecture identities.
    for row in sorted(register, key=lambda row: (row['session_date'],
                      row['session_start_time'].strftime('%H:%M') if row.get('session_start_time') else '', identity(row))):
        native = row.get('source') == 'microsoft-teams'
        module_id = f"native:{row['module_catalogue_id']}" if native else f"legacy:{_key(row.get('module_title'))}"
        title = row.get('module_title') or 'Other lectures'
        options.add((module_id, title))
        if any(str(row.get(key) or '').strip().lower() in {'cancelled', 'canceled'}
               for key in ('attendance_status', 'occurrence_status', 'live_session_status')):
            continue
        component = _component_for(row, by_module.get(row.get('module_catalogue_id'), [])) if native else None
        if component and component['settings'].get('countsTowardLectureProgress') is False:
            continue
        facts.append({'id': identity(row), 'moduleId': module_id, 'title': title, 'outcome': outcomes[identity(row)]})
    excluded = {key for key, title in options if _learning_only(title)}
    facts = [row for row in facts if row['moduleId'] not in excluded and not _learning_only(row['title'])]
    options = sorted(options, key=lambda item: item[1].casefold())
    aliases = {_attendance_module_name(title)[0] for _, title in options if _attendance_module_name(title)[1]}
    groups = {}
    for module_id, title in options:
        if _learning_only(title):
            continue
        name, _ = _attendance_module_name(title)
        key = f'alias:{name}' if name and name in aliases else f'module:{module_id}'
        ids = groups.setdefault(key, [])
        if module_id not in ids:
            ids.append(module_id)
    return {'programme': _progress(facts), 'modules': [
        {'moduleIds': ids, 'progress': _progress(row for row in facts if row['moduleId'] in ids)}
        for ids in groups.values()
    ]}


@require_GET
@learner_self_or_staff(kwarg='learner_id')
@journal_sources.learner_journal_view
def lecture_progress(request, kind, learner_id):
    model = SOURCE_MODELS.get(kind)
    if model is None:
        return JsonResponse({'error': 'Unknown learner kind.'}, status=404)
    try:
        source = model.all_learners.filter(pk=learner_id).only(*ATTENDANCE_SOURCE_FIELDS).first()
        if source is None:
            return JsonResponse({'error': 'Learner not found.'}, status=404)
        if getattr(source, 'email', ''):
            # Preserve the existing workspace's scoped catch-up settlement.
            from .catchup_outcomes import sync_catchup_outcomes
            sync_catchup_outcomes(learner_email=source.email)
        payload = read_lecture_progress(source)
    except Exception:
        log.exception('Could not read lecture progress for learner %s', learner_id)
        return JsonResponse({'error': 'Could not refresh attendance. Please try again.'}, status=502)
    response = JsonResponse(payload)
    response['Cache-Control'] = 'private, no-store'
    return response
