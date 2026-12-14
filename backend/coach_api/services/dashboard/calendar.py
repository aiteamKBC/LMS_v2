"""Current review, booking and curriculum occurrence reads for selected coaches."""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone as utc_timezone

from django.db import DatabaseError, connections
from django.db.models import Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone


def live_events(owner_emails, start, end):
    from coach_api import views as domain

    lower = timezone.make_aware(datetime.combine(start, time.min))
    upper = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))
    # Canonical group assignments include groups with no learners yet. A name
    # match or an unrelated learner allocation cannot grant calendar ownership.
    sql = '''SELECT lower(btrim(c.email)),c.name,m.module_catalogue_id,m.title,
        p.name,h.cohort_name,g.group_name,o.id,o.live_session_id,o.session_number,
        o.scheduled_start,o.scheduled_end,o.status,o.join_url,o.graph_event_id,
        s.provider,s.join_url,s.web_link
        FROM curriculum.coaches c
        JOIN curriculum.group_coaches gc ON gc.coach_id=c.id
        JOIN curriculum.groups g ON g.group_id=gc.group_id
        JOIN curriculum.modules m ON m.group_id=g.group_id
        LEFT JOIN curriculum.programmes p ON p.programme_id=m.programme_id
        LEFT JOIN curriculum.cohorts h ON h.cohort_id=m.cohort_id
        JOIN curriculum.live_sessions s ON s.module_catalogue_id=m.module_catalogue_id
        JOIN curriculum.live_session_occurrences o ON o.live_session_id=s.id
        WHERE lower(btrim(c.email))=ANY(%s) AND s.status='active'
          AND o.scheduled_start >= %s AND o.scheduled_start < %s
          AND c.coach_access_enabled AND c.directory_visible AND c.staff_user_id IS NOT NULL
        ORDER BY o.scheduled_start,o.id'''
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(sql, [sorted(owner_emails), lower, upper])
        records = cursor.fetchall()
    result = defaultdict(list)
    for (email, name, module_id, title, programme, cohort, group, occurrence_id, series_id,
         number, begins, ends, status, join_url, graph_id, provider, series_join, web_link) in records:
        # Tracked occurrence columns use UTC, including legacy naive values.
        begins = timezone.localtime(begins.replace(tzinfo=begins.tzinfo or utc_timezone.utc))
        ends = timezone.localtime(ends.replace(tzinfo=ends.tzinfo or utc_timezone.utc)) if ends else None
        event = domain.build_live_session_calendar_event(
            {'id': module_id, 'module_name': title, 'session_start_time': begins.time(),
             'session_end_time': ends.time() if ends else None},
            {'date': begins.date().isoformat(), 'sessionNumber': number},
            programme=programme or '--', cohort=cohort or '--', group=group or '--',
            owner_email=email, owner_name=name,
            tracked_occurrence={'id': occurrence_id, 'live_session_id': series_id,
                'scheduled_start': begins, 'scheduled_end': ends, 'status': status,
                'join_url': join_url, 'graph_event_id': graph_id},
            tracked_series={'id': series_id, 'provider': provider, 'join_url': series_join, 'web_link': web_link})
        result[email].append(event)
    return result


def calendars(owner_names, rows, *, start, end, bounded_imports=False):
    from coach_api import views as domain
    from coach_api.models import CoachCalendarEvent
    from coach_api.review_sources import enrich_imported_events, standalone_review_records
    from coach_api.local_mcm_bookings import legacy_mcm_calendar_records

    result = {email: {'events': [], 'summary': {}, 'reviewGenerationIssues': []} for email in owner_names}
    if not result:
        return result
    by_id = {str(row.id): row for row in rows}
    commercial, enrolment = {}, {}
    for row in rows:
        if row._caseload_source is not None:
            target = commercial if domain.clean_text(row.learner_type).casefold() == 'commercial' else enrolment
            target[int(row.id)] = row._caseload_source
    resolved = domain.resolve_coach_review_events('', 'Coach', rows, start_date=start, end_date=end,
        source_schedule_rows=(commercial, enrolment),
        **({'imported_window': (start, end)} if bounded_imports else {}))
    events = []
    for event in resolved.get('events', []):
        profile = by_id.get(str(event.get('learnerId')))
        if profile is not None and profile.owner_key in result:
            events.append({**event, 'ownerEmail': profile.owner_key, 'ownerName': owner_names[profile.owner_key]})
    keys = [event['eventKey'] for event in events if event.get('eventKey')]
    native = [event for event in events if event.get('reviewSource') == 'curriculum']
    legacy_keys = [domain.build_timetable_event_key(int(event['learnerId']), event['source'],
        event['sequence'], domain.parse_schedule_date(event['targetDate'])) for event in native]
    records = list(CoachCalendarEvent.objects.annotate(owner_key=Lower(Trim('owner_email')))
        .filter(owner_key__in=sorted(result)).filter(
            Q(event_key__in=keys + legacy_keys) | Q(scheduled_date__range=(start, end))
            | Q(scheduled_date__isnull=True, target_date__range=(start, end))))
    # Reuse the timetable's identity rule so a changed template/date never
    # produces a second copy of an existing booking. Matching stays per owner.
    for email in result:
        domain.review_domain_occurrence_identity.reconcile_review_event_keys(
            [event for event in native if event['ownerEmail'] == email],
            [record for record in records if record.owner_key == email])
    keys = [event['eventKey'] for event in events if event.get('eventKey')]
    stored = {(record.owner_key, record.event_key): record for record in records}
    missing = [event['eventKey'] for event in events
               if (event['ownerEmail'], event['eventKey']) not in stored
               and event['eventKey'].startswith('imported-review:')]
    if missing:
        legacy_scope = {'review_ids': [event['reviewId'] for event in events
                        if event['eventKey'] in missing]} if bounded_imports else {}
        for key, matches in legacy_mcm_calendar_records(None, missing, owner_emails=set(result), **legacy_scope).items():
            if len(matches) != 1:
                raise DatabaseError('Multiple bookings are linked to one Review.')
            stored[(domain.normalize_email(matches[0].owner_email), key)] = matches[0]
    events = [domain.overlay_calendar_record(event, stored.get((event['ownerEmail'], event['eventKey'])))
              for event in events]
    imported = enrich_imported_events([event for event in events if event.get('reviewSource') == 'aptem'],
        **({'bounded': True} if bounded_imports else {}))
    imported_by_key = {event['eventKey']: event for event in imported}
    events = [imported_by_key.get(event.get('eventKey'), event) for event in events]
    standalone = standalone_review_records(records, rows, resolved.get('aptemProfileIds', set()),
        linked_keys=set(keys) | {event.get('calendarEventKey') for event in imported})
    types = domain.review_type_fields_by_template(record.review_template_id for record in standalone)
    for record in standalone:
        events.append(domain.build_catchup_calendar_event(record,
            owner_name=owner_names[record.owner_key], learner=by_id.get(str(record.learner_profile_id)),
            review_type_fields=types))
    for event in events:
        email = domain.normalize_email(event.get('ownerEmail'))
        day = domain.parse_schedule_date(event.get('scheduledDate') or event.get('date') or event.get('targetDate'))
        if email in result and day and start <= day <= end:
            result[email]['events'].append(event)
    for email, live in live_events(result, start, end).items():
        result[email]['events'].extend(live)
    for issue in resolved.get('reviewGenerationIssues', []):
        profile = by_id.get(str(issue.get('learnerId')))
        if profile is not None and profile.owner_key in result:
            result[profile.owner_key]['reviewGenerationIssues'].append(issue)
    for item in result.values():
        item['events'].sort(key=lambda event: (event.get('date') or '', event.get('startHour') or 0))
    if len(result) == 1:
        next(iter(result.values()))['summary'] = resolved.get('sourceCounts', {})
    return result
