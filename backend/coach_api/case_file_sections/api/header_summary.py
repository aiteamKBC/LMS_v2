"""The Case File header: programme window, metrics, attendance, next session and reviews,
each part failing on its own.
"""

import logging

from learner_api import canonical_learning

log = logging.getLogger('coach_api.case_file')


def programme_window(context):
    from coach_api.selectors.otjh import learner_programme_window
    from coach_api.shared.domain.dates import format_date
    start, end = learner_programme_window(context.profile, context.source)
    return {'startDate': format_date(start) if start else None,
            'plannedEndDate': format_date(end) if end else None}


def canonical_profile_metrics(context):
    data = canonical_learning.metrics_bulk([context.profile.enrolment_id], learner_workspace=True,
                                          include_ksb_points=False).get(context.profile.enrolment_id)
    if data is None:
        raise ValueError('Learner identity is unavailable.')
    return {**{key: data[key] for key in ('programme', 'otjh')},
            'ksb': {key: value for key, value in data['ksb'].items() if key not in {'codes', 'points'}}}


def build_header_summary(context, learner_id):
    def metrics():
        return canonical_profile_metrics(context)

    def read(name, reader):
        try:
            return reader(), None
        except Exception:
            log.exception('case_file_header_part_failed learner_id=%s section=%s', learner_id, name)
            return None, f'Unable to load {name}.'

    def next_session():
        from coach_api.caseload.api.views import _case_file_next_session
        event = _case_file_next_session(context.coach, context.profile)
        if event is None:
            return None
        fields = {'id', 'eventKey', 'learnerId', 'enrolmentId', 'source', 'type', 'title', 'module',
                  'date', 'scheduledDate', 'targetDate', 'scheduledTime', 'startHour', 'endHour',
                  'durationMinutes', 'timeLabel', 'status', 'tutor', 'group'}
        return {key: value for key, value in event.items() if key in fields}

    def reviews():
        from coach_api.caseload.api.views import _case_file_review_events
        events, _issues = _case_file_review_events(context.coach, context.profile)
        fields = {'learnerId', 'enrolmentId', 'status', 'scheduledDate', 'scheduledTime', 'date',
                  'targetDate', 'source', 'reviewTypeName', 'reviewTypeCode'}
        return [{key: value for key, value in event.items() if key in fields} for event in events]

    def attendance():
        contract = context.attendance_contract()
        return dict(contract['summary']) if contract else None

    readers = {'metrics': metrics, 'attendance': attendance, 'nextSession': next_session, 'reviews': reviews}
    parts = context.parallel({name: lambda name=name, reader=reader: read(name, reader)
                              for name, reader in readers.items()})
    header = {name: value for name, (value, error) in parts.items()}
    header['errors'] = {name: error for name, (value, error) in parts.items() if error}
    if header.get('metrics'):
        header['metrics']['ksb'] = {key: value for key, value in header['metrics']['ksb'].items()
                                    if key not in {'codes', 'points'}}
    return header
