"""Normalized holiday storage and cohort choices on the caller connection and transaction.

No legacy views or provider imports.
"""

from curriculum_api.catalogue.domain.holiday_identity import holiday_row_source, resolve_holiday_identity


def country_sync_identities(calendar_id, source_ids, candidate_ids, *, connection):
    """Lock owner rows plus exact source/ID conflicts on the caller transaction."""
    with connection.cursor() as cursor:
        cursor.execute('''SELECT id, source_kind, source_record_id, country_code,
            country_calendar_id, is_archived FROM curriculum.calendar_holidays
            WHERE country_calendar_id = %s
               OR (source_kind = 'country_official' AND source_record_id = ANY(%s))
               OR id = ANY(%s) ORDER BY id FOR UPDATE''', [calendar_id, source_ids, candidate_ids])
        return [dict(zip([column[0] for column in cursor.description], row)) for row in cursor.fetchall()]


def apply_country_holidays(planned, country, calendar_id, fetched_at, *, connection):
    """Apply the validated plan; keep IDs, relationships and unrelated fields."""
    with connection.cursor() as cursor:
        for item in planned:
            values = [item['label'], item['startDate'], item['endDate'], item.get('type', ''), fetched_at, fetched_at]
            if item['existing']:
                cursor.execute('''UPDATE curriculum.calendar_holidays SET label=%s, start_date=%s,
                    end_date=%s, category=%s, fetched_at=%s, updated_at=%s, is_archived=false
                    WHERE id=%s AND source_kind='country_official' AND source_record_id=%s
                      AND country_code=%s AND country_calendar_id=%s''',
                    values + [item['canonical_id'], item['id'], country, calendar_id])
                if cursor.rowcount != 1:
                    raise ValueError('The locked holiday identity changed during synchronization.')
            else:
                cursor.execute('''INSERT INTO curriculum.calendar_holidays
                    (label,start_date,end_date,category,fetched_at,updated_at,created_at,id,
                     source_kind,source_record_id,country_code,country_calendar_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'country_official',%s,%s,%s)''',
                    values + [fetched_at, item['canonical_id'], item['id'], country, calendar_id])


def in_use(*, ENGLAND_HOLIDAYS_TABLE, TABLE, authored_holiday_table_name, connection, table_exists):
    """True when the calendar lives in ``calendar_holidays``."""
    return (
        connection.vendor == 'postgresql'
        and table_exists(TABLE)
        and not table_exists(ENGLAND_HOLIDAYS_TABLE)
        and not authored_holiday_table_name()
    )


def _shape(record, *, OFFICIAL):
    (_id, kind, record_id, label, start, end, category, color, notes, archived, division,
     bunting, fetched_at, created_at, updated_at, country_code, country_calendar_id) = record
    ownership = {'calendar_holiday_id': _id, 'source_kind': kind,
                 'country_code': country_code, 'country_calendar_id': country_calendar_id}
    source = holiday_row_source(ownership)
    if kind == OFFICIAL:
        return {**ownership, 'id': record_id, 'title': label, 'holiday_date': start, 'division': division or '',
                'notes': notes or '', 'bunting': bool(bunting), 'fetched_at': fetched_at,
                'created_at': created_at, 'updated_at': updated_at}
    row = {**ownership, 'id': record_id, 'label': label, 'start_date': start, 'end_date': end,
            'type': category or '', 'color': color or '', 'notes': notes or '',
            'is_archived': bool(archived), 'created_at': created_at, 'updated_at': updated_at}
    if kind == 'country_official':
        row.update(source=source, country=country_code)
    return row


def rows(kind=None, *, OFFICIAL, TABLE, _COLUMNS, _ref, _shape, connection):
    """Every holiday, in the shape of the table it came from.

    A bank holiday GOV.UK has withdrawn while a cohort still names it is kept
    archived (see ``apply_official``) and is not part of the calendar.
    Authored closures come back archived or not; the caller filters.
    """
    where = 'where not (source_kind = %s and is_archived) and not (source_kind = %s and is_archived)'
    params = [OFFICIAL, 'country_official']
    if kind:
        where += ' and source_kind = %s'
        params.append(kind)
    with connection.cursor() as cursor:
        # Identity is global even when a withdrawn source is not visible. Carry
        # that fact internally so a saved public exclusion cannot target a
        # different visible holiday after the original one is archived.
        cursor.execute(
            f'select {_COLUMNS}, public_identity_count from '
            f'(select {_COLUMNS}, count(*) over (partition by source_record_id) as public_identity_count '
            f'from {_ref(TABLE)}) calendar_rows {where} order by start_date, label', params,
        )
        return [{**_shape(record[:-1]), **({'_ambiguous_public_id': True} if record[-1] > 1 else {})}
                for record in cursor.fetchall()]


def local_row(identifier, *, LOCAL, TABLE, _COLUMNS, _ref, _shape, connection):
    """One authored closure by its id (archived or not), or None."""
    with connection.cursor() as cursor:
        cursor.execute(
            f'select {_COLUMNS} from {_ref(TABLE)} where source_kind = %s and (source_record_id = %s or id = %s)',
            [LOCAL, str(identifier or '').strip(), str(identifier or '').strip()],
        )
        records = [_shape(record) for record in cursor.fetchall()]
    return resolve_holiday_identity(identifier, records)


def holiday_row(identifier, *, TABLE, _COLUMNS, _ref, _shape, connection):
    """Resolve across sources, including archived records, before a public write."""
    identifier = str(identifier or '').strip()
    with connection.cursor() as cursor:
        cursor.execute(f'select {_COLUMNS} from {_ref(TABLE)} where id = %s or source_record_id = %s',
                       [identifier, identifier])
        records = [_shape(record) for record in cursor.fetchall()]
    return resolve_holiday_identity(identifier, records)


def official_exists(identifier, *, OFFICIAL, TABLE, _ref, connection):
    with connection.cursor() as cursor:
        cursor.execute(
            f'select 1 from {_ref(TABLE)} where source_kind in (%s, %s) and source_record_id = %s limit 1',
            [OFFICIAL, 'country_official', str(identifier or '').strip()],
        )
        return cursor.fetchone() is not None


def create_local(fields, *, LOCAL, TABLE, _now, _ref, connection, local_row, transaction):
    """Add an authored closure; returns it in the authored shape.

    The number continues the authored sequence (the ids the Holidays page and
    the cohorts already hold are numbers). Serialised by a transaction lock so
    two saves never take the same one.
    """
    now = _now()
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('select pg_advisory_xact_lock(hashtextextended(%s, 0))', ['curriculum.calendar_holidays.local'])
            cursor.execute(
                f"select coalesce(max(source_record_id::bigint), 0) + 1 from {_ref(TABLE)} "
                f"where source_kind = %s and source_record_id ~ '^[0-9]+$'",
                [LOCAL],
            )
            number = str(cursor.fetchone()[0])
            cursor.execute(
                f'''insert into {_ref(TABLE)}
                        (id, source_kind, source_record_id, label, start_date, end_date, category, color,
                         notes, is_archived, is_system_marker, created_at, updated_at)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, false, false, %s, %s)''',
                [f'{LOCAL}:{number}', LOCAL, number, fields.get('label') or '', fields['start_date'],
                 fields['end_date'], fields.get('type') or '', fields.get('color') or '', fields.get('notes') or '',
                 now, now],
            )
        # Read in the source context that allocated this number, before commit.
        return local_row(f'{LOCAL}:{number}')


def update_local(identifier, updates, *, LOCAL, TABLE, _LOCAL_COLUMNS, _now, _ref, connection):
    """Write only the authored fields given (``label``/``type``/... as the page names them)."""
    sets, params = [], []
    for key, value in updates.items():
        column = _LOCAL_COLUMNS.get(key)
        if column:
            sets.append(f'{column} = %s')
            params.append(value)
    sets.append('updated_at = %s')
    params.append(_now())
    with connection.cursor() as cursor:
        cursor.execute(
            f'update {_ref(TABLE)} set {", ".join(sets)} where source_kind = %s '
            f'and id = (select id from {_ref(TABLE)} where source_kind = %s and (id = %s or source_record_id = %s))',
            [*params, LOCAL, LOCAL, str(identifier or '').strip(), str(identifier or '').strip()],
        )
        return cursor.rowcount


def archive_local(identifier, *, update_local):
    return update_local(identifier, {'is_archived': True})


def stored_official(*, OFFICIAL, TABLE, _ref, connection, format_date):
    """The mirror keyed by date, like the feed (archived rows included: a
    withdrawn date that comes back is restored, not added twice)."""
    with connection.cursor() as cursor:
        cursor.execute(
            f'select source_record_id, label, start_date, notes, bunting, is_archived from {_ref(TABLE)} '
            f'where source_kind = %s',
            [OFFICIAL],
        )
        found = {}
        for record_id, label, start, notes, bunting, archived in cursor.fetchall():
            if archived:
                continue
            found[format_date(start)] = {'id': record_id, 'title': label, 'holiday_date': start,
                                               'notes': notes or '', 'bunting': bool(bunting)}
        return found


def apply_official(
    incoming, added, changed, removed, division, now=None, *, CHOICES_TABLE, OFFICIAL,
    OFFICIAL_CATEGORY, TABLE, _now, _ref, connection, transaction,
):
    """``england_holidays.apply_changes`` for this table, in one transaction.

    A removed date a cohort or module still names (both relationships RESTRICT)
    cannot be deleted; it is archived instead, which takes it out of the
    calendar exactly as a delete would and keeps the cohort's choice intact.
    """
    now = now or _now()
    table, choices = _ref(TABLE), _ref(CHOICES_TABLE)
    module_choices = _ref('module_calendar_holidays')
    with transaction.atomic():
        with connection.cursor() as cursor:
            for item in added:
                cursor.execute(
                    f'''insert into {table}
                            (id, source_kind, source_record_id, label, start_date, end_date, category, notes,
                             division, bunting, fetched_at, is_archived, is_system_marker, created_at, updated_at,
                             country_code)
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, false, false, %s, %s, 'GB')
                        on conflict (source_kind, source_record_id) do update set
                            label = excluded.label, start_date = excluded.start_date, end_date = excluded.end_date,
                            notes = excluded.notes, bunting = excluded.bunting, fetched_at = excluded.fetched_at,
                            is_archived = false, updated_at = excluded.updated_at''',
                    [f'england:{item["id"]}', OFFICIAL, item['id'], item['title'], item['date'], item['date'],
                     OFFICIAL_CATEGORY, item['notes'], division, item['bunting'], now, now, now],
                )
            for item in changed:
                cursor.execute(
                    f'''update {table} set label = %s, notes = %s, bunting = %s, fetched_at = %s, updated_at = %s
                         where source_kind = %s and start_date = %s and not is_archived''',
                    [item['title'], item['notes'], item['bunting'], now, now, OFFICIAL, item['date']],
                )
            for item in removed:
                # FK inserts take a key-share lock. Lock the parent first, then
                # check relationships in a fresh statement snapshot: a committed
                # concurrent link is visible before deciding to delete or archive.
                cursor.execute(
                    f'select id from {table} where source_kind = %s and start_date = %s order by id for update',
                    [OFFICIAL, item['date']],
                )
                cursor.execute(
                    f'''delete from {table} h
                         where h.source_kind = %s and h.start_date = %s
                           and not exists (select 1 from {choices} c where c.calendar_holiday_id = h.id)
                           and not exists (select 1 from {module_choices} m where m.calendar_holiday_id = h.id)''',
                    [OFFICIAL, item['date']],
                )
                cursor.execute(
                    f'update {table} set is_archived = true, updated_at = %s '
                    f'where source_kind = %s and start_date = %s',
                    [now, OFFICIAL, item['date']],
                )
            dates = sorted(incoming)
            if dates:
                cursor.execute(
                    f'update {table} set fetched_at = %s where source_kind = %s and not is_archived '
                    f'and start_date = any(%s::date[])',
                    [now, OFFICIAL, dates],
                )


def last_fetched(*, OFFICIAL, TABLE, _ref, connection):
    """The newest ``fetched_at`` of the mirror: when GOV.UK was last read successfully."""
    with connection.cursor() as cursor:
        cursor.execute(f'select max(fetched_at) from {_ref(TABLE)} where source_kind = %s', [OFFICIAL])
        found = cursor.fetchone()
    return found[0] if found else None


def cohort_choices(cohort_ids=None, *, CHOICES_TABLE, TABLE, _ref, connection, with_identity=False):
    """``{cohort_id: {'selected': [holiday id, ...], 'excluded': [...]}}`` (the holidays' own ids)."""
    identity_column = ', ch.id' if with_identity else ''
    sql = (f'select h.cohort_id::text, ch.source_record_id::text, h.decision{identity_column} '
           f'from {_ref(CHOICES_TABLE)} h join {_ref(TABLE)} ch on ch.id = h.calendar_holiday_id')
    params = []
    if cohort_ids is not None:
        sql += ' where h.cohort_id = any(%s)'
        params.append(sorted({str(value) for value in cohort_ids if value}))
    found = {}
    with connection.cursor() as cursor:
        cursor.execute(sql + ' order by h.id', params)
        for record in cursor.fetchall():
            cohort_id, holiday_id, decision = record[:3]
            value = (holiday_id, record[3]) if with_identity else holiday_id
            entry = found.setdefault(cohort_id, {'selected': [], 'excluded': []})
            if decision == 'include':
                entry['selected'].append(value)
            if decision == 'exclude':
                entry['excluded'].append(value)
    return found


def module_decisions(module_ids, *, connection):
    """One bounded-owner read; never hide archived or currently ineligible links."""
    if not module_ids:
        return {}
    with connection.cursor() as cursor:
        cursor.execute('SELECT module_catalogue_id, calendar_holiday_id, decision '
                       'FROM curriculum.module_calendar_holidays '
                       'WHERE module_catalogue_id = ANY(%s) ORDER BY module_catalogue_id, calendar_holiday_id',
                       [sorted(set(module_ids))])
        result = {}
        for owner, identity, decision in cursor.fetchall():
            result.setdefault(str(owner), []).append({'calendar_holiday_id': identity, 'decision': decision})
        return result


def calendar_identity_rows(*, connection):
    """Canonical definitions including hidden identities, without provisioning."""
    with connection.cursor() as cursor:
        cursor.execute('SELECT id AS calendar_holiday_id, source_record_id AS id, source_kind, '
                       'country_code, is_archived, label, start_date, end_date, category AS type, '
                       'color, notes, division, bunting FROM curriculum.calendar_holidays '
                       'ORDER BY start_date, id LIMIT 10001')
        columns = [column[0] for column in cursor.description]
        rows = [dict(zip(columns, record)) for record in cursor.fetchall()]
    if len(rows) > 10000:
        raise ValueError('Calendar identity read limit exceeded; no partial calendar was applied.')
    return rows


def calendar_identity_snapshot_rows(country_years, *, connection):
    """Read both representations in one PostgreSQL statement/MVCC snapshot.

Only requested country/year snapshots are loaded. Canonical identities retain
the existing global ambiguity/hidden-link coverage and 10,000-row bound.
"""
    pairs = sorted(set(country_years))
    if not pairs or len(pairs) > 1000:
        raise ValueError('Country calendar read scope is empty or exceeds the read limit.')
    placeholders = ', '.join(['(%s, %s)'] * len(pairs))
    with connection.cursor() as cursor:
        cursor.execute('''WITH identities AS (
            SELECT id AS calendar_holiday_id, source_record_id AS id, source_kind,
                   country_code, is_archived, label, start_date, end_date, category AS type,
                   color, notes, division, bunting FROM curriculum.calendar_holidays
            ORDER BY start_date, id LIMIT 10001
        ), snapshots AS (
            select * from "curriculum"."country_holiday_calendars"
            WHERE (country, year) IN (''' + placeholders + ''')
            ORDER BY country, year LIMIT 1001
        ) SELECT COALESCE((SELECT jsonb_agg(to_jsonb(i) ORDER BY start_date, id)
                           FROM identities i), '[]'::jsonb),
                 COALESCE((SELECT jsonb_agg(to_jsonb(s) ORDER BY country, year)
                           FROM snapshots s), '[]'::jsonb)''',
            [value for pair in pairs for value in pair])
        definitions, snapshots = cursor.fetchone()
    # Django's PostgreSQL backend may return JSON strings for raw cursor reads.
    import json
    definitions = json.loads(definitions) if isinstance(definitions, str) else definitions
    snapshots = json.loads(snapshots) if isinstance(snapshots, str) else snapshots
    if len(definitions) > 10000 or len(snapshots) > 1000:
        raise ValueError('Calendar read limit exceeded; no partial calendar was applied.')
    return definitions, snapshots


def _id_list(value):
    if value is None:
        return None
    if isinstance(value, str):
        import json
        try:
            value = json.loads(value or '[]')
        except ValueError:
            return None
    if not isinstance(value, (list, tuple)):
        return None
    return [str(item).strip() for item in value if str(item).strip()]


def store_cohort_choices(
    payload, rows, *, CHOICES_TABLE, TABLE, _id_list, _ref, cohort_choices, connection, in_use,
    invalidate, transaction,
):
    """Write the holiday lists a cohort save carries (only the lists it carries).

    Runs on the caller's connection and transaction. A no-op unless the
    calendar is in ``calendar_holidays``.
    """
    if not payload or not in_use():
        return
    selected = _id_list(payload.get('holiday_ids')) if 'holiday_ids' in payload else None
    excluded = _id_list(payload.get('excluded_holiday_ids')) if 'excluded_holiday_ids' in payload else None
    if selected is None and excluded is None:
        return
    cohort_ids = {str(row.get('cohort_id')) for row in (rows or []) if row and row.get('cohort_id')}
    if payload.get('cohort_id'):
        cohort_ids.add(str(payload['cohort_id']))
    rows_by_cohort = {}
    for row in rows or []:
        if row and row.get('cohort_id'):
            rows_by_cohort.setdefault(str(row['cohort_id']), []).append(row)
    # Resolve all supplied identifiers before deleting any choice. Retain the
    # canonical identities of omitted lists, even if public ids now collide.
    with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
        # All participating writers lock owners in the same order, including
        # selection-only saves. Re-read omitted lists only AFTER the lock.
        cursor.execute(
            f'select cohort_id from {_ref("cohorts")} where cohort_id = any(%s) '
            'order by cohort_id for update', [sorted(cohort_ids)],
        )
        cursor.fetchall()
        choices = cohort_choices(cohort_ids, with_identity=True)
        supplied = list(dict.fromkeys([*(selected or []), *(excluded or [])]))
        candidates = []
        if supplied:
            cursor.execute(
                f'select source_record_id, id from {_ref(TABLE)} '
                f'where source_record_id = any(%s) or id = any(%s)', [supplied, supplied],
            )
            candidates = [{'id': public, 'calendar_holiday_id': canonical}
                          for public, canonical in cursor.fetchall()]
        resolved = {value: resolve_holiday_identity(value, candidates) for value in supplied}

        def supplied_pairs(values):
            return [(resolved[value]['id'], resolved[value]['calendar_holiday_id'])
                    for value in values if resolved[value] is not None]

        for cohort_id in sorted(cohort_ids):
            current = choices.get(cohort_id, {})
            want_selected = supplied_pairs(selected) if selected is not None else current.get('selected', [])
            want_excluded = supplied_pairs(excluded) if excluded is not None else current.get('excluded', [])
            excluded_ids = {canonical for _, canonical in want_excluded}
            decisions = dict.fromkeys((canonical for _, canonical in want_selected), 'include')
            decisions.update(dict.fromkeys((canonical for _, canonical in want_excluded), 'exclude'))
            cursor.execute(f'delete from {_ref(CHOICES_TABLE)} where cohort_id = %s', [cohort_id])
            # The rows handed back by the save show what is stored from now on.
            for row in rows_by_cohort.get(cohort_id, []):
                row['holiday_ids'] = [public for public, canonical in want_selected if canonical not in excluded_ids]
                row['excluded_holiday_ids'] = [public for public, _ in want_excluded]
            for calendar_id, decision in decisions.items():
                cursor.execute(
                    f'insert into {_ref(CHOICES_TABLE)} (cohort_id, calendar_holiday_id, decision) '
                    f'values (%s, %s, %s)',
                    [cohort_id, calendar_id, decision],
                )
        transaction.on_commit(invalidate, using=connection.alias)


def store_module_decisions(module_id, changes, *, connection):
    """Caller owns the Module lock/transaction. Never replace a partial list."""
    if not connection.in_atomic_block:
        raise RuntimeError('Module decisions require an owner-locked transaction.')
    with connection.cursor() as cursor:
        if changes['remove']:
            cursor.execute('DELETE FROM curriculum.module_calendar_holidays '
                           'WHERE module_catalogue_id = %s AND calendar_holiday_id = ANY(%s)',
                           [module_id, changes['remove']])
        for identity, decision in changes['upsert']:
            cursor.execute('INSERT INTO curriculum.module_calendar_holidays '
                           '(module_catalogue_id, calendar_holiday_id, decision) VALUES (%s, %s, %s) '
                           'ON CONFLICT (module_catalogue_id, calendar_holiday_id) DO UPDATE '
                           'SET decision = EXCLUDED.decision, updated_at = CURRENT_TIMESTAMP '
                           'WHERE module_calendar_holidays.decision IS DISTINCT FROM EXCLUDED.decision',
                           [module_id, identity, decision])


def release_cohorts(where_sql, params, *, CHOICES_TABLE, _ref, connection, in_use):
    """Before cohorts matching ``where_sql`` are deleted: their holiday choices go
    with them (they reference the cohort with RESTRICT)."""
    if not in_use():
        return
    from django.db import transaction
    with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
        cursor.execute(
            f'select cohort_id from {_ref("cohorts")} where {where_sql} '
            'order by cohort_id for update', list(params or []),
        )
        cursor.fetchall()
        cursor.execute(
            f'delete from {_ref(CHOICES_TABLE)} where cohort_id in '
            f'(select cohort_id from {_ref("cohorts")} where {where_sql})',
            list(params or []),
        )
