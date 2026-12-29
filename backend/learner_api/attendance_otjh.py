"""Current OTJ allocations from the resolved register, without changing history.

One completed, present occurrence earns 150 minutes per learner. Saved recording
time remains authoritative when there is no presence. Signed/locked months are
excluded from recalculation. All reads are bounded across an entire caseload.
"""
from collections import defaultdict

from django.db import connections
from django.utils import timezone

from .live_session_policy import LIVE_SESSION_CREDIT_SECONDS
from .monthly_log_attendance import SOURCE, UK, instant, metadata, represented, unique_attendance_titles
from .monthly_log_sources import number, row


# Signatures can contain images and every activity in the signed month. This
# reader needs only the captured attendance rows; the month remains protected
# even when its signature is an old image string or has no attendance capture.
SIGNED_ATTENDANCE_CAPTURE_SQL = """CASE WHEN pg_input_is_valid(s.signature_data,'jsonb') THEN
    CASE WHEN jsonb_typeof(s.signature_data::jsonb->'rows')='array' THEN
        jsonb_build_object('record_refs',(SELECT coalesce(jsonb_agg(jsonb_build_object(
                'progress_id',captured->'progress_id','source_ref',captured->'source_ref')),'[]'::jsonb)
            FROM jsonb_array_elements(s.signature_data::jsonb->'rows') captured),
            'rows',(SELECT coalesce(jsonb_agg(captured),'[]'::jsonb)
            FROM jsonb_array_elements(s.signature_data::jsonb->'rows') captured
            WHERE captured->>'source_system'='live_session_learner_attendance'
              AND captured->>'reporting_month'=s.report_month))::text
    ELSE s.signature_data END
    ELSE NULL END"""


def merge_capture(months, month, value, signed_at):
    """Retain the first frozen rows and identity evidence from every signature."""
    capture = metadata(value)
    target = months.setdefault(month, dict(capture))
    refs = capture.get('record_refs', capture.get('rows'))
    complete = isinstance(refs, list) and all(isinstance(r, dict) and
        (r.get('progress_id') is not None or r.get('source_ref')) for r in refs)
    at = instant(signed_at)
    target['_capture_complete'] = target.get('_capture_complete', True) and complete and at is not None
    target['_capture_signed_at'] = max(filter(None, [instant(target.get('_capture_signed_at')), at]), default=None)
    identities = set(target.get('_capture_refs', ()))
    if complete:
        for item in refs:
            if item.get('progress_id') is not None:
                identities.add(f"canonical:{item['progress_id']}")
            if item.get('source_ref'):
                identities.add(str(item['source_ref']))
    target['_capture_refs'] = sorted(identities)


def record_is_protected(record, protected):
    """Missing/legacy capture evidence freezes conservatively.

    A later restoration absent from every complete signature is not a signed
    allocation merely because its reflection date falls in that month.
    Updated timestamps alone never override membership in a signed capture.
    """
    from .canonical_learning import allocations
    months = {record.get('reporting_month'), *(p.get('reporting_month') for p in allocations(record))}
    for month in months.intersection(protected):
        capture = protected[month]
        updated = instant(record.get('ssot_updated_at'))
        signed = instant(capture.get('_capture_signed_at'))
        refs = {f"canonical:{record.get('id')}", str(record.get('id') or '')}
        original = metadata(record.get('source_payload')).get('original_source_ref')
        if original:
            refs.add(str(original))
        if (not capture.get('_capture_complete') or updated is None or signed is None
                or updated <= signed or refs.intersection(capture.get('_capture_refs', ()))):
            return True
    return False


def attendance_capture_projection():
    """Fetch frozen attendance, not signature images or unrelated evidence.

    Legacy signatures can be plain image URLs or malformed JSON. Validate
    before casting and keep only the same rows the attendance readers consume.
    SQLite fixtures retain the portable full-column read.
    """
    if connections['enrolment'].vendor != 'postgresql':
        return 'signature_data'
    return """(SELECT jsonb_build_object('rows', coalesce((
        SELECT jsonb_agg(item ORDER BY position)
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(capture->'rows')='array'
            THEN capture->'rows' ELSE '[]'::jsonb END) WITH ORDINALITY AS items(item,position)
        WHERE item->>'source_system'='live_session_learner_attendance'
          AND item->>'reporting_month'=report_month
        ),'[]'::jsonb))
        FROM (SELECT (CASE WHEN signature_data IS JSON OBJECT THEN signature_data
            ELSE '{}' END)::jsonb AS capture) captured) AS signature_data"""


def protected_months(profile_ids, read, table=None, *, attendance_only=False):
    ids = list(dict.fromkeys(profile_ids))
    if not ids:
        return {}
    slots = ','.join(['%s'] * len(ids))
    original_read = read
    from .finalization_locks import audit_protected_months_sql
    if table is not None:
        audit_scopes = audit_protected_months_sql(table('monthly_audit_signoffs', 'Audit'))
        def read(sql, params):
            for name in ('learner_monthly_signatures', 'learner_monthly_targets', 'learners',
                         'manual_month_finalization_events', 'monthly_audit_signoffs'):
                sql = sql.replace(f'"Learner".{name}', table(name))
            return original_read(sql, params)
    else:
        audit_scopes = audit_protected_months_sql()
    capture = attendance_capture_projection() if attendance_only else 'signature_data'
    rows = read(f'''SELECT learner_id,report_month,{capture},signed_at
        FROM "Learner".learner_monthly_signatures
        WHERE learner_id IN ({slots}) AND review_confirmed IS TRUE
        ORDER BY signed_at,id''', ids)
    result = defaultdict(dict)
    for item in rows:
        merge_capture(result[int(item['learner_id'])], item['report_month'], item.get('signature_data'), item.get('signed_at'))
    locks = read(f'''SELECT learner_id,report_month FROM "Learner".learner_monthly_targets
        WHERE learner_id IN ({slots}) AND month_status IN ('partially_signed','locked')
        UNION
        SELECT l.id AS learner_id,e.report_month FROM "Learner".learners l
        JOIN "Learner".manual_month_finalization_events e ON e.learner_id=l.id
        WHERE l.id IN ({slots}) AND e.event_type='finalized'
          AND NOT EXISTS(SELECT 1 FROM "Learner".manual_month_finalization_events newer
            WHERE newer.learner_id=e.learner_id AND newer.report_month=e.report_month AND newer.id>e.id)
        UNION
        SELECT l.id AS learner_id,s.report_month FROM "Learner".learners l
        JOIN ({audit_scopes}) s ON s.learner_id=CAST(l.aptem_id AS text)
        WHERE l.id IN ({slots})''', ids * 3)
    for item in locks:
        result[int(item['learner_id'])].setdefault(item['report_month'], {})
    return dict(result)


def read_bulk(owners, read, *, now=None):
    owners = {int(o['id']): o for o in owners}
    if not owners:
        return {}
    now = now or timezone.now()
    ids = list(owners)
    slots = ','.join(['%s'] * len(ids))
    from .finalization_locks import audit_protected_months_sql
    audit_scopes = audit_protected_months_sql()
    # Signatures, other month locks and the final attendance register share the
    # same owner scope. Read them in one round trip; the row discriminator below
    # preserves the previous protected-month and lecture projections exactly.
    base_rows = read(f'''SELECT 'protected' AS row_kind,
        s.learner_id AS learner_profile_id,s.report_month,{SIGNED_ATTENDANCE_CAPTURE_SQL} AS signature_data,
        CAST(NULL AS text) AS occurrence_id,CAST(NULL AS text) AS module_catalogue_id,
        CAST(NULL AS date) AS session_date,CAST(NULL AS text) AS live_session_id,
        CAST(NULL AS integer) AS session_number,CAST(NULL AS timestamptz) AS scheduled_start,
        CAST(NULL AS timestamptz) AS scheduled_end,CAST(NULL AS text) AS module_title,
        s.signed_at AS sort_at,CAST(s.id AS text) AS sort_id,CAST(NULL AS text) AS attendance_status,
        CAST(NULL AS text) AS session_module_title
        FROM "Learner".learner_monthly_signatures s
        WHERE s.learner_id IN ({slots}) AND s.review_confirmed IS TRUE
        UNION ALL
        SELECT 'protected',locked.learner_id,locked.report_month,NULL,
        NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL
        FROM (
          SELECT learner_id,report_month FROM "Learner".learner_monthly_targets
          WHERE learner_id IN ({slots}) AND month_status IN ('partially_signed','locked')
          UNION
          SELECT l.id,e.report_month FROM "Learner".learners l
          JOIN "Learner".manual_month_finalization_events e ON e.learner_id=l.id
          WHERE l.id IN ({slots}) AND e.event_type='finalized'
            AND NOT EXISTS(SELECT 1 FROM "Learner".manual_month_finalization_events newer
              WHERE newer.learner_id=e.learner_id AND newer.report_month=e.report_month AND newer.id>e.id)
          UNION
          SELECT l.id,s.report_month FROM "Learner".learners l
          JOIN ({audit_scopes}) s ON s.learner_id=CAST(l.aptem_id AS text)
          WHERE l.id IN ({slots})
        ) locked
        UNION ALL
        SELECT 'lecture',r.learner_profile_id,NULL,NULL,
        r.occurrence_id,r.module_catalogue_id,
        (o.scheduled_start AT TIME ZONE 'Europe/London')::date AS session_date,
        o.live_session_id,o.session_number,o.scheduled_start,o.scheduled_end,m.title,
        o.scheduled_start,CAST(r.occurrence_id AS text),r.attendance_status,
        CASE WHEN s.module_catalogue_id=r.module_catalogue_id THEN s.module_title END
        FROM curriculum.live_session_learner_attendance r
        JOIN curriculum.live_session_occurrences o ON o.id=r.occurrence_id AND o.live_session_id=r.live_session_id
        JOIN curriculum.live_sessions s ON s.id=o.live_session_id
        JOIN curriculum.modules m ON m.module_catalogue_id=r.module_catalogue_id
        WHERE r.learner_profile_id IN ({slots})
          AND lower(coalesce(o.status,'')) NOT IN ('cancelled','canceled','deleted','failed','superseded')
          AND lower(coalesce(s.status,'')) NOT IN ('cancelled','canceled','deleted','failed','superseded')
        ORDER BY row_kind,sort_at NULLS LAST,sort_id''', ids * 5)
    frozen = defaultdict(dict)
    lectures = []
    for item in base_rows:
        ident = int(item['learner_profile_id'])
        if item['row_kind'] == 'protected':
            if item.get('sort_at') is not None:
                merge_capture(frozen[ident], item['report_month'], item.get('signature_data'), item.get('sort_at'))
            else:
                frozen[ident].setdefault(item['report_month'], {})
        else:
            lectures.append(item)
    frozen = dict(frozen)
    result = {ident: {'protected': frozen.get(ident, {}), 'lectures': [], 'frozen_rows': []} for ident in ids}
    for ident, months in frozen.items():
        for month, capture in months.items():
            result[ident]['frozen_rows'].extend(dict(item) for item in capture.get('rows') or []
                if isinstance(item, dict) and item.get('source_system') == SOURCE
                and item.get('reporting_month') == month)
    candidates = defaultdict(list)
    registers = defaultdict(list)
    occurrences_by_day = defaultdict(set)
    for lecture in lectures:
        ident = int(lecture['learner_profile_id'])
        start, end = instant(lecture['scheduled_start']), instant(lecture['scheduled_end'])
        if start is None or end is None or end <= start:
            continue
        day = str(lecture['session_date'] or start.astimezone(UK).date())
        registers[ident].append(lecture)
        occurrences_by_day[ident, str(lecture['module_catalogue_id']), day].add(str(lecture['occurrence_id']))
        if lecture['attendance_status'] != 'present' or end > now or day[:7] in frozen.get(ident, {}):
            continue
        candidates[ident].append({**lecture, 'session_date': day, 'start': start, 'end': end})
    if not candidates:
        return result
    ids = list(candidates)
    slots = ','.join(['%s'] * len(ids))
    records = read(f'''SELECT p.id,p.learner_id,p.source_payload,p.time_tracking_session_ref,p.module_ref,
        p.component_ref,p.curriculum_component_ref,p.actual_seconds,p.accepted,p.actual_basis,p.reporting_month,
        p.submitted_at,p.declared_completed_at,p.source_system,p.component_link_source,p.kind,p.ssot_updated_at,
        a.source_key AS kbc_attendance_key,c.settings_json,c.type AS activity_type
        FROM "Learner".learner_progress_entries p
        JOIN "Learner".learners l ON l.id=p.learner_id
        LEFT JOIN "Learner".source_lms_attendance a ON a.learner_id=l.id AND a.aptem_id=l.aptem_id
          AND substr(p.source_payload->>'original_source_ref',1,4)='att:'
          AND a.source_key=substr(p.source_payload->>'original_source_ref',5)
        LEFT JOIN curriculum.components c ON c.id=coalesce(nullif(p.curriculum_component_ref,''),p.component_ref)
        WHERE p.learner_id IN ({slots}) AND p.deleted_at IS NULL
          AND (replace(lower(coalesce(c.type,p.component_type,p.kind,'')),'-','_')
                 IN ('live_session','attendance','lecture','recording_placeholder')
            OR p.time_tracking_session_ref LIKE 'teams:%%'
            OR CAST(p.source_payload AS text) LIKE '%%attendance%%'
            OR CAST(p.source_payload AS text) LIKE '%%att:%%'
            OR CAST(p.source_payload AS text) LIKE '%%teams:%%')
        ORDER BY p.id''', ids)
    records_by_owner = defaultdict(list)
    for record in records:
        record = dict(record)
        # Each allocation is compared with several occurrences. Decode its
        # immutable identity metadata once, not again for every comparison.
        record['source_payload'] = metadata(record.get('source_payload'))
        record['settings_json'] = metadata(record.get('settings_json'))
        records_by_owner[int(record['learner_id'])].append(record)
    modules = sorted({str(item['module_catalogue_id']) for items in candidates.values() for item in items})
    slots = ','.join(['%s'] * len(modules))
    components = read(f'''SELECT id,module_catalogue_id,settings_json,status FROM curriculum.components
        WHERE module_catalogue_id IN ({slots})
          AND replace(lower(type),'-','_') IN ('live_session','attendance','lecture')''', modules)
    for component in components:
        component['settings_json'] = metadata(component.get('settings_json'))
    linked_components = {}
    # Shared/imported live cards can have an authored date without a Teams ID.
    # Resolve it only when both the card and the owner's occurrence are unique.
    # Include absent/unmarked occurrences in that check: one present row alone
    # does not establish which of two lectures on the same day a card means.
    cards_by_day = defaultdict(list)
    for component in components:
        settings = component['settings_json']
        legacy = metadata(settings.get('legacySettings'))
        day = str(settings.get('sessionDate') or legacy.get('sessionDate') or '')[:10]
        explicit = any(settings.get(key) or legacy.get(key)
                       for key in ('teamsOccurrenceId', 'teamsLiveSessionId'))
        if day and not explicit and str(component.get('status') or '').lower() != 'inactive':
            cards_by_day[str(component['module_catalogue_id']), day].append(str(component['id']))
    for ident, items in candidates.items():
        occurrences = defaultdict(list)
        titles = unique_attendance_titles(registers[ident])
        for item in items:
            occurrences[str(item['occurrence_id'])].append(item)
            item['kbc_titles'] = tuple(sorted(titles[item['session_date'], str(item['occurrence_id'])]))
        for matches in occurrences.values():
            # The same occurrence appears once for each learner in its group.
            # Curriculum component linkage is independent of learner evidence;
            # reuse only that linkage, keeping saved allocations owner-scoped.
            linkage = frozenset(tuple(str(item[field]) for field in (
                'occurrence_id', 'module_catalogue_id', 'live_session_id', 'session_number', 'session_date'))
                for item in matches)
            if linkage not in linked_components:
                linked_components[linkage] = [component for component in components if any(represented(item, [{
                    'settings_json': component['settings_json'], 'module_ref': component['module_catalogue_id']}]) for item in matches)]
            linked = linked_components[linkage]
            dated_ids = set()
            for item in matches:
                key = (str(item['module_catalogue_id']), item['session_date'])
                cards = cards_by_day[key]
                if len(cards) == 1 and len(occurrences_by_day[ident, *key]) == 1:
                    dated_ids.add(cards[0])
            # Date uniqueness belongs to this learner, so only explicit linkage
            # is cached across learners sharing an occurrence.
            explicit_ids = {str(component['id']) for component in linked}
            linked = linked + [component for component in components
                               if str(component['id']) in dated_ids - explicit_ids]
            linked_modules = {str(component['id']): str(component['module_catalogue_id']) for component in linked}
            def belongs(record):
                if any(represented(item, [record]) for item in matches):
                    return True
                component_id = str(record.get('curriculum_component_ref') or record.get('component_ref') or '')
                module = str(record.get('module_ref') or '')
                if component_id in linked_modules and (not module or linked_modules[component_id] == module):
                    return True
                settings = metadata(record.get('settings_json'))
                parent = str(settings.get('linkedLiveSessionComponentId') or '')
                return (record.get('activity_type') == 'recording_placeholder' and parent in linked_modules
                        and linked_modules[parent] == module
                        and str(settings.get('linkedLiveSessionModuleId') or module) == module)
            saved = [record for record in records_by_owner[ident] if belongs(record)]
            lecture = matches[0]
            result[ident]['lectures'].append({**lecture, 'records': saved,
                'component_ids': sorted({str(component['id']) for component in linked})})
    return result


def projection(records, facts, *, preserved_record_ids=()):
    """Replace a live allocation once; keep saved records and captures immutable."""
    # Only top-level projection fields change; evidence bodies remain shared,
    # immutable inputs rather than being copied for every dashboard request.
    result = [dict(record) for record in records]
    protected = facts.get('protected', {})
    preserved = set(map(str, preserved_record_ids))
    by_id = {str(record['id']): record for record in result}
    for lecture in facts.get('lectures', []):
        matches = [by_id[str(record['id'])] for record in lecture['records'] if str(record['id']) in by_id]
        # A captured allocation cannot be moved or replaced, even when the
        # occurrence's own date belongs to an open month.
        # Raw facts carry restoration timestamps even when a compact consumer
        # omits them. Projected values still own the hours, not these raw facts.
        raw_by_id = {str(record['id']): record for record in lecture['records']}
        protection_records = [{**record, 'ssot_updated_at': raw_by_id[str(record['id'])].get(
            'ssot_updated_at', record.get('ssot_updated_at'))} for record in matches]
        if any(record_is_protected(record, protected) for record in [*protection_records, *lecture['records']]):
            continue
        occurrence = str(lecture['occurrence_id'])
        existing_credit = by_id.get(f'attendance:{occurrence}')
        if existing_credit is not None and existing_credit not in matches:
            matches.insert(0, existing_credit)
        if preserved.intersection(str(record['id']) for record in [*matches, *lecture['records']]):
            # Transfer snapshots retain their original hours. This occurrence
            # is already represented there; only unrelated new attendance adds credit.
            continue
        start, end = lecture['start'], lecture['end']
        local_start, local_end = start.astimezone(UK), end.astimezone(UK)
        label = f'{local_start:%H:%M:%S} - {local_end:%H:%M:%S}'
        primary = matches[0] if matches else None
        if primary is None:
            component = next(iter(lecture['component_ids']), '')
            primary = {'id': f'attendance:{occurrence}', 'learner_id': lecture['learner_profile_id'],
                'kind': 'attendance', 'component_type': 'live_session', 'component_ref': component,
                'module_ref': lecture['module_catalogue_id'], 'module_title': lecture['module_title'],
                'component_title': f"{lecture['module_title'] or 'Live session'} â€” Session {lecture['session_number']}",
                'source_system': SOURCE, 'ksbs': [], 'sources': [], 'segments': [], 'hours_only': True,
                'expected_otjh': 0, 'source_payload': {'original_source_ref': f'attendance:{occurrence}'}}
            result.append(primary)
            display = row(f'attendance:{occurrence}', local_start, primary['component_title'], 'Attendance',
                hours=LIVE_SESSION_CREDIT_SECONDS / 3600, planned=(end - start).total_seconds() / 3600,
                group=lecture['module_title'],
                note='Present in the learner attendance register. Fixed live lecture credit: 2h 30m.')
            display.update(source_system=SOURCE, reporting_month=lecture['session_date'][:7],
                activity_date=lecture['session_date'], actual_hours_recorded=True,
                actual_status_label='Accepted', timestamp_label=label)
            primary['attendance_row'] = display
        for record in matches:
            record.update(actual_seconds=0, attendance_occurrence_id=occurrence)
        # Attendance supplies hours/completion, not approved KSB evidence.
        # Keep the evidence and its denominator, alongside its original verdict.
        primary.setdefault('ksb_evidence_accepted', primary.get('accepted') is True)
        primary.update(actual_seconds=LIVE_SESSION_CREDIT_SECONDS, accepted=True, completed=True,
            actual_basis='live_attendance_credit', attendance_occurrence_id=occurrence,
            attendance_module_id=lecture['module_catalogue_id'],
            reporting_month=lecture['session_date'][:7], reporting_started_at=start, reporting_ended_at=end,
            reporting_timestamp_label=label, completion_reporting_date=lecture['session_date'],
            submitted_at=end, declared_completed_at=end)
    existing = {str(record['id']) for record in result}
    existing.update(f"attendance:{record['attendance_occurrence_id']}" for record in result
                    if record.get('attendance_occurrence_id'))
    for item in facts.get('frozen_rows', []):
        if item['source_ref'] in existing:
            continue
        result.append({'id': item['source_ref'], 'kind': 'attendance', 'component_type': 'live_session',
            'actual_seconds': number(item['actual_hours']) * 3600, 'accepted': item['accepted'],
            'completed': True, 'hours_only': True, 'ksbs': [], 'sources': [], 'segments': [],
            'reporting_month': item['reporting_month'], 'attendance_row': dict(item), 'source_system': SOURCE})
        existing.add(item['source_ref'])
    return result


def apply(owner, records, read, *, preserved_record_ids=()):
    # Explicit entry-ID reads are handled by the caller. Transfer snapshots
    # protect only their own allocations, alongside signed/locked months.
    return projection(records, read_bulk([owner], read)[int(owner['id'])],
                      preserved_record_ids=preserved_record_ids)


def additional_rows(records, attendance):
    """Older display supplements must not re-add an allocation from the ledger."""
    represented = {str(item.get('source_ref') or item.get('id') or '') for item in records}
    represented.update(f"attendance:{item['attendance_occurrence_id']}" for item in records if item.get('attendance_occurrence_id'))
    return [item for item in attendance if not item.get('source_ref') or item['source_ref'] not in represented]


def aggregate_delta(facts, pending):
    """Adjust a SQL total without loading unrelated progress or counting it twice."""
    from .canonical_learning import recorded_seconds
    saved = {str(record['id']): record for lecture in facts['lectures'] for record in lecture['records']}
    for record in pending:
        if str(record['id']) in saved:
            saved[str(record['id'])] = record
    before = sum(recorded_seconds(record) for record in saved.values() if record.get('accepted') is True)
    after = sum(recorded_seconds(record) for record in projection(saved.values(), facts) if record.get('accepted') is True)
    return after - before


def monthly_deltas(facts, pending):
    from .canonical_learning import allocations, recorded_seconds
    saved = {str(record['id']): record for lecture in facts['lectures'] for record in lecture['records']}
    for record in pending:
        if str(record['id']) in saved:
            saved[str(record['id'])] = record
    result = defaultdict(lambda: {'hours': 0, 'submitted': 0, 'activities': 0})
    for sign, records in ((-1, saved.values()), (1, projection(saved.values(), facts))):
        for record in records:
            for part in allocations(record):
                month = part.get('reporting_month')
                if part.get('accepted') is True:
                    result[month]['hours'] += sign * recorded_seconds(part) / 3600
                else:
                    result[month]['submitted'] += sign * recorded_seconds(part) / 3600
                # Move an existing allocation's count with its reporting date;
                # a newly projected register allocation adds exactly one row.
                result[month]['activities'] += sign
    return dict(result)
