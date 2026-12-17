"""Coach-scoped review of saved Teams evidence; no Microsoft reads on page load."""
import json
import logging

from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST

from curriculum_api import session_results as results
from learner_api.weekly_read_cache import weekly_read_scope
from coach_api.auth import coach_access_required
from coach_api.attendance.application.unmatched_sessions import review_targets

log = logging.getLogger("coach_api.unmatched_attendance")
INVALID = ('cancelled', 'canceled', 'deleted', 'failed', 'superseded')


def coach_modules(owner):
    """Current caseload AND effective plan membership, for both learner types."""
    from coach_api.views import fetch_attendance_caseload_rows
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


def link_scope(request, module_id):
    """Also guard coaches calling the original staff identity-link URL directly."""
    owner = getattr(request, 'coach_email', '')
    if not owner:
        account = getattr(request, 'login_account', None)
        if getattr(account, 'subject_type', '') != 'staff':
            return None
        from learner_api.models import StaffUser
        from login.identity import accesses_for_staff
        staff = StaffUser.objects.filter(pk=account.subject_id).first()
        if staff is None:
            return set()
        access = accesses_for_staff(staff)
        # Existing curriculum administrators retain their original authority.
        if 'coach' not in access or access & {'curriculum', 'super-admin', 'advanced-admin'}:
            return None
        owner = str(staff.email or '').strip().casefold()
    return coach_modules(owner).get(module_id, set())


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


def reviewable_identity(session, module_id, allowed, email, source_ids):
    payload = review_payload(session, module_id, allowed)
    return bool(payload and any(
        (email and str(person.get('email') or '').strip().casefold() == email)
        or (not email and not person.get('email') and source_ids
            and set(source_ids) == set(person.get('sourceRecordIds') or []))
        for person in payload['participants']))


def pending_reviews(modules):
    """Use the same canonical evidence for the card count and review list.

    Batch by series/module rather than resolving every occurrence separately.
    Pagination follows unmatched sessions, so older cases cannot be hidden
    behind pages containing only already-matched attendance.
    """
    targets = review_targets(module_ids=modules)
    if not targets:
        return []
    series = {row['id']: row for row in results.read(
        'SELECT * FROM curriculum.live_sessions WHERE id=ANY(%s)',
        [list({row['seriesId'] for row in targets})])}
    groups = {(row['seriesId'], row['moduleId']) for row in targets}
    payloads = {}
    for sid, mid in groups:
        if sid not in series or mid not in modules:
            continue
        for session in results.result_rows(series[sid], module_catalogue_id=mid, attendance_only=True):
            if not session.get('reportReady') or str(session.get('state', '')).lower() in INVALID:
                continue
            payload = review_payload(session, mid, modules[mid])
            if payload and payload['participants']:
                payloads[(sid, session['sessionNumber'], mid)] = payload
    # Preserve the date order of discovery and count each module/session once.
    ordered = dict.fromkeys((row['seriesId'], row['sessionNumber'], row['moduleId']) for row in targets)
    return [payloads[key] for key in ordered if key in payloads]


@require_GET
@coach_access_required
@weekly_read_scope()
def inbox(request):
    try:
        modules = coach_modules(request.coach_email)
        module_id = request.GET.get('moduleId', '')
        series_id = request.GET.get('seriesId', '')
        if series_id or module_id:
            if not series_id or module_id not in modules:
                return JsonResponse({'error': 'Session not available in your caseload.'}, status=404)
            number = int(request.GET.get('sessionNumber', '0'))
            session = saved_session(series_id, number, module_id)
            payload = review_payload(session, module_id, modules[module_id]) if session else None
            if payload is None:
                return JsonResponse({'error': 'Session not available in your caseload.'}, status=404)
            return JsonResponse({'session': payload, 'readOnly': request.coach_view_as}, headers={'Cache-Control': 'private, no-store'})
        page = int(request.GET.get('page', '1'))
        if page < 1 or page > 10000:
            raise ValueError()
        sessions = pending_reviews(modules)
        summary = {'participants': sum(len(session['participants']) for session in sessions), 'sessions': len(sessions)}
        data = {'summary': summary, 'readOnly': request.coach_view_as}
        if request.GET.get('summary') != '1':
            data.update(sessions=sessions[(page-1)*10:page*10], page=page, hasNext=len(sessions) > page*10)
        response = JsonResponse(data)
        response['Cache-Control'] = 'private, no-store'
        return response
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Choose a valid session or page.'}, status=400)
    except DatabaseError:
        log.warning('Unmatched attendance read unavailable', exc_info=False)
        return JsonResponse({'error': 'Attendance reviews are unavailable. Please retry.'}, status=503)


@require_POST
@coach_access_required
@csrf_protect
def link(request, series_id, session_number):
    # The common writer rechecks current caseload/plan ownership and existing
    # rule ownership while applying its normal evidence/conflict/audit rules.
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict) or payload.get('action', 'link') != 'link':
            return JsonResponse({'error': 'This page links unmatched participants only.'}, status=400)
        module_id = str(payload.get('moduleId') or '')
        allowed = coach_modules(request.coach_email).get(module_id, set())
        if int(payload.get('learnerProfileId') or 0) not in allowed:
            return JsonResponse({'error': 'Choose one of your learners assigned to this module.'}, status=403)
        session = saved_session(series_id, session_number, module_id)
        if session is None or not session.get('reportReady'):
            return JsonResponse({'error': 'A completed attendance report is required.'}, status=409)
        email = str(payload.get('aliasEmail') or '').strip().casefold()
        source_ids = payload.get('sourceRecordIds') or []
        if not isinstance(source_ids, list) or not all(isinstance(value, str) for value in source_ids):
            raise ValueError()
        unresolved = reviewable_identity(session, module_id, allowed, email, source_ids)
        if not unresolved:
            return JsonResponse({'error': 'This identity is not available for your review. Refresh the session; unconfirmed identities are reviewed in Curriculum.'}, status=409)
        return results.link_attendance_alias(request, series_id, session_number)
    except (ValueError, TypeError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid identity link.'}, status=400)
    except DatabaseError:
        return JsonResponse({'error': 'Attendance reviews are unavailable. Please retry.'}, status=503)
