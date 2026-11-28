"""Module holiday eligibility and scoped decisions over materialized values."""
from .holiday_identity import england_calendar_rows, holiday_row_source, resolve_holiday_identity


def canonical_id(row):
    return str(row.get('calendar_holiday_id') or row.get('calendarHolidayId') or '')


def decision_pairs(rows):
    """Stable semantic material; relation IDs and timestamps are not decisions."""
    pairs = {}
    for row in rows or ():
        identity = canonical_id(row)
        decision = row.get('decision')
        if not identity or not isinstance(decision, str) or decision not in {'include', 'exclude'}:
            raise ValueError('Invalid stored holiday decision.')
        if identity in pairs and pairs[identity] != decision:
            raise ValueError('Conflicting holiday decisions.')
        pairs[identity] = decision
    return tuple(sorted(pairs.items()))


def holiday_eligibility(row, policy, *, available=True, start=''):
    if row.get('is_archived') or row.get('archived'):
        return False, 'Archived holiday'
    if not available:
        return False, 'Holiday unavailable in the current calendar'
    source = holiday_row_source(row)
    country = str(row.get('country_code') or row.get('country') or '').upper()
    if policy['country'] == 'GB':
        in_scope = bool(england_calendar_rows([row]))
    else:
        in_scope = source == 'calendarific' and country == policy['country']
    if not in_scope:
        return False, 'Outside the current country calendar'
    if source != 'authored' and not policy['observePublicHolidays']:
        return False, 'Public holidays are disabled'
    end = str(row.get('endDate') or row.get('end_date') or row.get('startDate') or row.get('start_date') or '')[:10]
    if start and end and end < str(start)[:10]:
        return False, 'Outside the applicable calendar period'
    return True, ''


def resolve_calendar(policy, candidates, cohort_decisions=(), module_decisions=(), *, start=''):
    """Eligibility gates both inheritance and overrides; hidden links survive."""
    inherited = dict(decision_pairs(cohort_decisions))
    own = dict(decision_pairs(module_decisions))
    options, effective, seen = [], [], set()
    for row in candidates:
        identity = canonical_id(row)
        key = ('canonical', identity) if identity else ('public', str(row.get('id')), holiday_row_source(row), row.get('country'))
        if key in seen:
            continue
        seen.add(key)
        eligible, reason = holiday_eligibility(row, policy, available=row.get('_available', True), start=start)
        base = inherited.get(identity) != 'exclude'
        selected = eligible and (own.get(identity) == 'include' or (base and own.get(identity) != 'exclude'))
        editable = eligible and bool(identity)
        item = {**row, 'calendarHolidayId': identity or None, 'eligible': eligible,
                'editable': editable, 'inherited': eligible and base, 'effective': selected,
                'moduleDecision': own.get(identity), 'cohortDecision': inherited.get(identity),
                'decisionUnavailableReason': reason or ('' if identity else 'No confirmed canonical identity; persistent override unavailable')}
        item.pop('_available', None)
        options.append(item)
        if selected:
            effective.append(item)
    known = {canonical_id(row) for row in candidates}
    if set(own) - known:
        raise ValueError('A saved module holiday identity is unavailable.')
    return {'holidays': options, 'effectiveHolidays': effective,
            'decisions': [{'calendarHolidayId': key, 'decision': value} for key, value in sorted(own.items())],
            'editableHolidayIds': sorted(canonical_id(row) for row in options if row['editable'])}


def scoped_decision_update(payload, current, calendar):
    """Replace only the explicitly named, currently editable canonical scope."""
    if 'holidayDecisions' not in payload and payload.get('resetHolidayDecisions', False) is False:
        return None
    scope = payload.get('holidayDecisionScope')
    decisions = payload.get('holidayDecisions', [])
    reset = payload.get('resetHolidayDecisions', False)
    if not isinstance(scope, list) or len(scope) > 2000 or not all(isinstance(x, str) and x for x in scope):
        raise ValueError('holidayDecisionScope must explicitly list the editable holiday identities.')
    if not isinstance(decisions, list) or len(decisions) > 2000 or not isinstance(reset, bool):
        raise ValueError('Invalid holiday decisions; null does not reset decisions.')
    if reset and decisions:
        raise ValueError('Reset cannot be combined with include/exclude decisions.')
    allowed = set(calendar['editableHolidayIds'])
    resolved_scope = set()
    # Reuse the shared ambiguity rule. Persistence is always keyed canonically.
    rows = [{**row, 'calendar_holiday_id': canonical_id(row)} for row in calendar['holidays']]
    for identity in scope:
        found = resolve_holiday_identity(identity, rows)
        if not found or canonical_id(found) != identity or identity not in allowed:
            raise ValueError('Holiday is not in the authorized editable calendar scope.')
        resolved_scope.add(identity)
    requested = {}
    for item in decisions:
        if not isinstance(item, dict) or set(item) != {'calendarHolidayId', 'decision'}:
            raise ValueError('Each holiday decision requires calendarHolidayId and decision.')
        identity, decision = item['calendarHolidayId'], item['decision']
        if (not isinstance(identity, str) or identity not in resolved_scope
                or not isinstance(decision, str) or decision not in {'include', 'exclude'}):
            raise ValueError('Invalid or out-of-scope holiday decision.')
        if identity in requested and requested[identity] != decision:
            raise ValueError('Conflicting holiday decisions.')
        requested[identity] = decision
    stored = dict(decision_pairs(current))
    removed = sorted((set(stored) & resolved_scope) - set(requested))
    return {'remove': removed, 'upsert': sorted(requested.items())}


def semantic_decision_rows(rows):
    return [{'calendar_holiday_id': identity, 'decision': decision}
            for identity, decision in decision_pairs(rows)]


def calendar_review_material(calendar):
    """Stable calendar meaning for a review; never link-row IDs or fetch times."""
    import json

    country = calendar['effectivePolicy']['country']
    fields = ('calendarHolidayId', 'id', 'source', 'source_kind', 'country', 'country_code',
              'startDate', 'endDate', 'is_archived', 'eligible', 'effective',
              'cohortDecision', 'moduleDecision')
    holidays = [{key: row.get(key) for key in fields} for row in calendar['holidays']
                if row.get('eligible') or row.get('cohortDecision') or row.get('moduleDecision')
                or (row.get('country_code') or row.get('country') or '') in ('', country)]
    return {'policy': calendar['effectivePolicy'], 'decisions': calendar['decisions'],
            'holidays': sorted(holidays, key=lambda row: json.dumps(row, sort_keys=True, default=str))}
