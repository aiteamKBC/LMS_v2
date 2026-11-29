"""Coordinate saved KBC/live reads without importing HTTP or database code."""
from curriculum_api.attendance.domain.kbc_history import RECENT_LECTURE_LIMIT
from curriculum_api.attendance.domain.live_history import live_days_per_learner, merge_live_over_kbc


class KbcNotConfigured(Exception):
    """The existing source selection returned no connection target."""


class KbcReadUnavailable(Exception):
    """The KBC stage failed; preserve its distinct HTTP error boundary."""


def required_source(reader):
    dsn = reader.kbc_dsn()
    if not dsn:
        raise KbcNotConfigured()
    return dsn


def day_members(session_date, *, reader):
    learner_ids = reader.read_kbc_day_learner_ids(required_source(reader), session_date)
    learner_ids.update(reader._live_day_learner_ids(session_date))
    return learner_ids


def history_records(learner_id, learner_email, live_only, *, reader):
    records = []
    if not live_only:
        try:
            records = reader.read_kbc_attendance_history(required_source(reader), learner_id, learner_email)
        except reader.source_errors as exc:
            raise KbcReadUnavailable() from exc
    # This stage intentionally remains outside the KBC-specific error mapping.
    live, warning = reader._live_register(learner_id)
    merged = merge_live_over_kbc(records, live.get(learner_id, []))
    return {'records': list(reversed(merged))}, warning


def recent_records(learner_ids, live_only, *, reader):
    # Preserve the original read order and failure boundary: live is read first.
    live, warning = reader._live_register(kbc_ids=learner_ids)
    kbc = {}
    if not live_only:
        try:
            dsn = required_source(reader)
            limit = RECENT_LECTURE_LIMIT + live_days_per_learner(live)
            kbc = (
                reader.read_kbc_recent_attendance(dsn, limit) if learner_ids is None
                else reader.read_kbc_recent_attendance(dsn, limit, learner_ids)
            )
        except reader.source_errors as exc:
            raise KbcReadUnavailable() from exc
    recent = {
        learner_id: [record for record in merge_live_over_kbc(
            kbc.get(learner_id, []), live.get(learner_id, []))
            if record.get('countsAsSession') is not False][-RECENT_LECTURE_LIMIT:]
        for learner_id in set(kbc) | set(live)
    }
    return {'recent': recent}, warning


def month_records(first, following, learner_ids, *, reader):
    kbc_records = reader.read_kbc_month_attendance(required_source(reader), first, following, learner_ids)
    # Saved live rows remain visible even when their old module/session no longer
    # resolves through the current curriculum schedule payload.
    live_by_learner, warning = reader._live_register()
    selected = set(learner_ids)
    live_records = {
        learner_id: [
            record for record in rows
            if first.isoformat() <= str(record.get('sessionDate') or '')[:10] < following.isoformat()
        ]
        for learner_id, rows in live_by_learner.items()
        if not selected or learner_id in selected
    }
    learner_keys = set(selected) | {
        record['learnerId'] for record in kbc_records if record.get('learnerId')
    } | set(live_records)
    merged = []
    for learner_id in learner_keys:
        merged.extend(merge_live_over_kbc(
            [record for record in kbc_records if record.get('learnerId') == learner_id],
            live_records.get(learner_id, []),
        ))
    return {'records': merged}, warning


def enrich_records(payload, *, reader):
    if 'records' in payload:
        payload = {**payload, 'records': reader._recorded_outcomes(payload['records'])}
    elif 'recent' in payload:
        records = reader._recorded_outcomes([record for rows in payload['recent'].values() for record in rows])
        recent = {key: [] for key in payload['recent']}
        for record in records:
            recent[record['learnerId']].append(record)
        payload = {**payload, 'recent': recent}
    return payload
