"""Read recording-scoped Teams evidence; never infer a tutor from LMS assignment."""
from urllib.parse import quote, unquote, urlsplit
import re
import uuid

from .bunny_stream import VideoImportError
from .meetings.domain.session_graph import collection
from .meetings.domain.session_media_policy import artifact_metadata, recording_transcript_links
from .tutor_video_policy import ELIGIBLE_ROLES, binding, instant, name_key
from .tutor_video_vision import PrivacyReview
from .canonical_read_sql import current_status_sql

CURRENT_RECORDING_SQL = f'''SELECT a.*,o.scheduled_start,o.join_url AS occurrence_join_url,
    o.online_meeting_id AS occurrence_meeting_id,s.* FROM curriculum.live_session_artifacts a
    JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
    JOIN curriculum.live_sessions s ON s.id=o.live_session_id
    JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
    WHERE a.id=%s AND a.occurrence_id=%s AND s.id=%s AND a.artifact_type='recording'
      AND s.module_catalogue_id=%s AND coalesce(m.programme_id,'')=%s
      AND coalesce(m.cohort_id,'')=%s AND coalesce(m.group_id,'')=%s
      AND {current_status_sql('m')}
      AND s.status NOT IN ('deleted','cancelled','superseded','failed')
      AND o.status NOT IN ('deleted','cancelled','superseded')'''

APPROVAL_KIND = 'tutor_guest_ok'
PART_KIND = 'tutor_part_ok'


def prelecture_review_id(asset):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'lms:tutor-prelecture-review:v1:' + str(asset.pk))


def prelecture_exclusion(asset):
    """Read a source-bound opening review; never infer exclusion from a failure."""
    value = reviewed_part_exclusion(asset)
    return value if value and value['reason'] == 'before_verified_teaching' else None


def reviewed_part_exclusion(asset):
    """One immutable review per source, with independent evidence for each reason."""
    from .models import CurriculumVideoImport
    from .meetings.infrastructure.tutor_video_rebuild import processed_source
    journal = CurriculumVideoImport.objects.filter(pk=prelecture_review_id(asset)).first()
    if (journal is None or journal.target_kind != PART_KIND or journal.status != 'reserved'
            or journal.target_id != str(asset.pk) or journal.component_id != asset.component_id):
        return None
    value = journal.scope
    if (not isinstance(value, dict) or value.get('version') != 1 or value.get('revoked_at')
            or value.get('binding') != binding(asset) or asset.source_url != asset.source_at_start
            or not asset.source_at_start or asset.target_kind != 'live_session' or asset.video_id
            or value.get('source_reviewed') is not True or instant(value.get('approved_at')) is None
            or not re.fullmatch('[a-f0-9]{64}', str(value.get('source_sha256', '')))):
        return None
    if value.get('reason') == 'cancellation_notice':
        if (value.get('cancellation_confirmed') is True and value.get('no_teaching_confirmed') is True
                and value.get('occurrence_id') and value['occurrence_id'] == asset.scope.get('occurrence_id')
                and value.get('binding') == asset.scope.get('tutor_video_binding')):
            return value
        return None
    if value.get('reason') != 'before_verified_teaching':
        return None
    try:
        following_id = uuid.UUID(str(value.get('following_import_id', '')))
    except (ValueError, TypeError, AttributeError):
        return None
    following = CurriculumVideoImport.objects.filter(pk=following_id, target_kind='live_session').first()
    if (following is None or not processed_source(following)
            or following.video_id != value.get('following_video_id')
            or binding(following) != value.get('following_binding')
            or following.target_id != asset.target_id
            or any(following.scope.get(key) != asset.scope.get(key) for key in
                   ('occurrence_id','module_id','programme_id','cohort_id','group_id'))):
        return None
    return value


def guest_approval_id(owner):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'lms:tutor-video-guest-approval:v1:' + str(owner.pk))


def confirmed_guest_ids(owner, people, staff, addresses, approval):
    """An owner's confirmation applies only to this verified recording."""
    from .meetings.infrastructure.tutor_video_rebuild import processed_source
    receipt = (owner.scope or {}).get('tutor_video_receipt') or {}
    if (not isinstance(approval, dict) or approval.get('version') != 1 or staff is None
            or type(approval.get('staff_id')) is not int or not processed_source(owner)
            or approval.get('binding') != binding(owner)
            or approval.get('source_sha256') != receipt.get('source_sha256')
            or approval.get('video_id') != owner.video_id
            or approval.get('staff_id') != staff.id
            or approval.get('staff_email') != str(staff.email or '').strip().casefold()
            or approval.get('staff_email') not in addresses
            or instant(approval.get('approved_at')) is None):
        return set()
    matches = [person for person in people if person.get('id') == approval.get('participant_id')]
    if len(matches) != 1:
        return set()
    person = matches[0]
    expected = name_key(approval.get('participant_name'))
    if (not expected or name_key(person.get('name')) != expected or person.get('email')
            or person.get('service_account') or person.get('role') != approval.get('role')
            or person.get('role') not in ELIGIBLE_ROLES
            or sum(name_key(row.get('name')) == expected for row in people) != 1):
        return set()
    return {person['id']}


def approved_guest_ids(asset, people, addresses):
    """Follow only verified replacement links; no approval crosses recordings."""
    from learner_api.models import StaffUser
    from .models import CurriculumVideoImport
    from .meetings.infrastructure.live_recording_migration import PREVIOUS, checked_previous
    from .meetings.infrastructure.tutor_video_rebuild import processed_source
    owner = asset
    seen = set()
    for _ in range(8):
        if str(owner.pk) in seen:
            return set()
        seen.add(str(owner.pk))
        journal = (CurriculumVideoImport.objects.filter(pk=guest_approval_id(owner)).first()
                   if processed_source(owner) else None)
        if journal is not None:
            if (journal.target_kind != APPROVAL_KIND or journal.status != 'reserved'
                    or journal.target_id != str(owner.pk) or journal.component_id != owner.component_id):
                return set()
            approval = journal.scope
            if not isinstance(approval, dict):
                return set()
            if approval.get('version') == 2:
                from .meetings.infrastructure.tutor_video_guests import confirmed_guest_group, guest_approver
                staff, accounts = guest_approver(approval.get('approved_by_staff_id'))
                return confirmed_guest_group(owner, people, staff, accounts, approval)
            identifier = approval.get('staff_id')
            if type(identifier) is not int or identifier <= 0:
                return set()
            staff = StaffUser.objects.using('enrolment').filter(pk=identifier).only('id', 'email').first()
            return confirmed_guest_ids(owner, people, staff, addresses, approval)
        if not (owner.scope or {}).get(PREVIOUS):
            return set()
        owner = checked_previous(owner)
    return set()


def has_new_guest_confirmation(asset):
    """Only a grant written after this ready render can justify another render."""
    from .models import CurriculumVideoImport
    journal = CurriculumVideoImport.objects.filter(pk=guest_approval_id(asset)).first()
    if (journal is None or journal.target_kind != APPROVAL_KIND or journal.status != 'reserved'
            or journal.target_id != str(asset.pk) or journal.component_id != asset.component_id
            or not isinstance(journal.scope, dict)):
        return False
    # evidence() revalidates the immutable journal, source, current staff grant
    # and exact unsigned participant. An inherited grant alone is not new work.
    people = evidence(asset, current_recording(asset))['people']
    confirmed = journal.scope.get('participants')
    ids = ({row.get('id') for row in confirmed if isinstance(row, dict)}
           if journal.scope.get('version') == 2 and isinstance(confirmed, list)
           else {journal.scope.get('participant_id')})
    return any(person.get('id') in ids
               and not person.get('email') and person.get('trusted_staff') is True for person in people)


def current_recording(asset):
    from .session_results import read
    rows = read(CURRENT_RECORDING_SQL,
        [asset.component_id, asset.scope['occurrence_id'], asset.target_id, asset.scope['module_id'],
         asset.scope['programme_id'], asset.scope['cohort_id'], asset.scope['group_id']])
    if len(rows) != 1:
        raise PrivacyReview('recording_occurrence_no_longer_active')
    row = rows[0]
    from .session_bunny import source_identity
    occurrence = {'join_url': row.get('occurrence_join_url'), 'online_meeting_id': row.get('occurrence_meeting_id')}
    if source_identity(row, occurrence, row) != asset.source_at_start or asset.source_url != asset.source_at_start:
        raise PrivacyReview('recording_source_identity_changed')
    row['id'] = asset.component_id
    return row


def saved_cues(recording, artifacts):
    links = recording_transcript_links(recording, artifacts)
    if not links or any(not row['timingReady'] or row['offsetSeconds'] is None for row in links):
        return []
    by_id = {row['id']: row for row in artifacts}
    cues = []
    for link in links:
        timeline = artifact_metadata(by_id[link['id']]).get('lmsTranscriptTimeline', {})
        for cue in timeline.get('cues', []):
            if isinstance(cue.get('start'), (int, float)) and isinstance(cue.get('end'), (int, float)):
                cues.append({'speaker': str(cue.get('speaker') or ''),
                             'start': cue['start'] + link['offsetSeconds'],
                             'end': cue['end'] + link['offsetSeconds']})
    return cues


def participants(source, recording, *, graph_get, graph_base):
    parsed = urlsplit(source)
    match = re.fullmatch(r'/v1\.0/users/([^/]+)/onlineMeetings/([^/]+)/recordings/[^/]+/content', parsed.path)
    if (parsed.scheme != 'https' or parsed.netloc != 'graph.microsoft.com' or parsed.query
            or parsed.fragment or not match):
        raise VideoImportError('The tutor recording has an invalid Microsoft source.')
    begin, finish = instant(recording.get('created_datetime')), instant(recording.get('end_datetime'))
    if not begin or not finish or finish <= begin:
        return [], 'recording_timing_unavailable'
    path = 'users/' + quote(unquote(match[1]), safe='') + '/onlineMeetings/' + quote(unquote(match[2]), safe='')
    reports = collection(graph_get, path + '/attendanceReports', graph_base)
    candidates = []
    for report in reports:
        start, end = instant(report.get('meetingStartDateTime')), instant(report.get('meetingEndDateTime'))
        if start and end:
            overlap = (min(end, finish) - max(start, begin)).total_seconds()
            if overlap > 0:
                candidates.append((overlap, report))
    candidates.sort(key=lambda row: row[0], reverse=True)
    if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
        return [], 'attendance_report_ambiguous'
    report = candidates[0][1]
    records = collection(graph_get, path + '/attendanceReports/' + quote(report['id'], safe='') + '/attendanceRecords', graph_base)
    people = {}
    for row in records:
        identity = row.get('identity') or {}
        identity = identity.get('user') or identity
        key = str(identity.get('id') or row.get('emailAddress') or '').casefold()
        name = str(identity.get('displayName') or '').strip()
        if not key or not name:
            continue
        current = people.setdefault(key, {'id': key, 'name': name, 'role': str(row.get('role') or '').lower(),
                                         'email': str(row.get('emailAddress') or '').strip().casefold(),
                                         'intervals': [], 'service_account': 'application' in str(identity.get('@odata.type', '')).lower()})
        if current['name'] != name or current['role'] != str(row.get('role') or '').lower():
            current['service_account'] = True  # Conflicting identity evidence is ineligible.
        if current['email'] != str(row.get('emailAddress') or '').strip().casefold():
            current['service_account'] = True
        for interval in row.get('attendanceIntervals') or []:
            joined, left = instant(interval.get('joinDateTime')), instant(interval.get('leaveDateTime'))
            if joined and left and left > joined:
                current['intervals'].append(((joined - begin).total_seconds(), (left - begin).total_seconds()))
    return list(people.values()), ''


def evidence(asset, recording):
    from .session_results import read
    artifacts = read('SELECT * FROM curriculum.live_session_artifacts WHERE occurrence_id=%s', [asset.scope['occurrence_id']])
    cues = saved_cues(recording, artifacts)
    from coach_api.shared.infrastructure.graph_client import get_graph_settings, microsoft_graph_request
    try:
        roster, reason = participants(asset.source_at_start, recording,
            graph_get=microsoft_graph_request, graph_base=get_graph_settings()['base_url'])
    except Exception:
        # Missing Graph permissions/telemetry must reduce the camera evidence,
        # never cause a raw-video fallback or persist a private provider error.
        roster, reason = [], 'attendance_unavailable'
    from .tutor_video_staff import trusted_teaching_addresses
    addresses, staff_reason = trusted_teaching_addresses()
    approved = approved_guest_ids(asset, roster, addresses) if not staff_reason else set()
    for person in roster:
        person['trusted_staff'] = bool(person.get('email') and person['email'] in addresses) or person['id'] in approved
        if person['id'] in approved:
            person['recording_guest_binding'] = binding(asset)
    return {'people': roster, 'cues': cues, 'reason': reason or staff_reason,
            'staff_verified': not staff_reason}
