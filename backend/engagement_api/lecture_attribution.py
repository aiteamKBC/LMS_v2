"""Resolve the teacher of an individual lecture using stored evidence only.

The register belongs to the occurrence, not necessarily to the module whose
timetable supplied the name. No Graph calls, media downloads or mail here.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import json
import logging
import re
from uuid import UUID

from django.db import connection, transaction
from django.utils import timezone

from curriculum_api.recording_identities import policy, teaching_aliases
from curriculum_api.session_media_policy import active_artifacts, prelecture_artifact
from curriculum_api.tutor_video_evidence import saved_cues
from curriculum_api.tutor_video_policy import ELECTION_REVISION, MIN_MARGIN, MIN_SCORE, instant, lecturer_plan, name_key
from curriculum_api.tutor_video_staff import teaching_addresses
from learner_api.models import StaffUser
from login.identity import access_for_staff, parse_access_list
from login.models import LoginAccount

from .models import FeedbackDelivery, FeedbackForm

logger = logging.getLogger(__name__)
TABLE = '"Feedback".lecture_attribution'
ATTENDANCE = 'curriculum.live_session_learner_attendance'


@dataclass(frozen=True)
class Decision:
    state: str
    reason: str
    name: str = ''


def teaching_directory():
    """Use the same verified mailboxes and explicit grants as the video editor."""
    staff = list(StaffUser.objects.using('enrolment').only(
        'id', 'email', 'username', 'access', 'access_extra', 'status'))
    aliases = list(LoginAccount.objects.using('enrolment').filter(
        subject_type='staff', subject_id__in=[s.pk for s in staff]
    ).values('subject_id', 'email', 'is_active'))
    rules = policy()
    aliases.extend(teaching_aliases(staff, rules))
    trusted = teaching_addresses(staff, aliases, excluded_staff_ids=set(rules.get('excluded_staff_ids', [])))
    names = {}
    owners = defaultdict(set)
    for person in staff:
        if not {access_for_staff(person), *parse_access_list(person.access_extra)} & {'tutor', 'coach'}:
            continue
        address = (person.email or '').strip().casefold()
        label = ' '.join((person.username or '').split())
        if label and len(label) <= 255 and '@' not in label:
            names[person.pk] = label
            owners[address].add(person.pk)
    for item in aliases:
        if item['is_active'] and item['subject_id'] in names:
            owners[(item['email'] or '').strip().casefold()].add(item['subject_id'])
    return {address: {pk: names[pk] for pk in owners[address]} for address in trusted if owners[address]}


def roster(records, start, directory):
    """Use raw Teams identity fields, never a learner's reconciled display name."""
    people = {}
    for record in records:
        identity = record.get('identity') or {}
        identity = identity.get('user') or identity
        email = str(record.get('emailAddress') or '').strip().casefold()
        key = str(identity.get('id') or email).casefold()
        tenant = str(identity.get('tenantId') or '').strip().casefold()
        label = str(identity.get('displayName') or '').strip()
        role = str(record.get('role') or '').lower()
        if not key or not label:
            continue
        row = people.setdefault(key, dict(
            id=key, tenant=tenant, name=label, role=role, email=email, intervals=[],
            service_account=False, trusted_staff=bool(email and email in directory)))
        if ((row['name'], row['email'], row['role'], row['tenant']) != (label, email, role, tenant)
                or 'application' in str(identity.get('@odata.type', '')).lower()):
            row['service_account'] = True
        for interval in record.get('attendanceIntervals') or []:
            joined, left = instant(interval.get('joinDateTime')), instant(interval.get('leaveDateTime'))
            if joined and left and left > joined:
                row['intervals'].append(((joined - start).total_seconds(), (left - start).total_seconds()))
    return list(people.values())


def _label_key(label):
    return name_key(re.sub(r'^(?:dr|prof|professor|mr|ms|mrs)\.?\s+', '', label.strip(), flags=re.I))


def speaker_digest(person):
    """Bind a reviewed external alias to a precise attendance identity."""
    if person['service_account'] or not person['trusted_staff'] or not person['email']:
        return None
    try:
        tenant, subject = UUID(person['tenant']), UUID(person['id'])
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    if not tenant.int or not subject.int:
        return None
    fields = [str(tenant), str(subject), person['email'], person['name'].casefold()]
    return hashlib.sha256(json.dumps(fields, separators=(',', ':')).encode()).hexdigest()


def approved_speakers(group_id):
    """An alias never grants teaching access or overrides speaker election."""
    if not group_id:
        return {}
    with connection.cursor() as cursor:
        cursor.execute(f"""SELECT a.staff_id, a.identity_digest, a.display_name
            FROM "Feedback".lecture_speaker_aliases a
            JOIN {TABLE} t ON t.delivery_id=a.source_delivery_id
            JOIN "Feedback".feedback_deliveries d ON d.id=t.delivery_id
            WHERE a.enabled AND a.group_id=%s AND d.group_id=a.group_id
              AND d.status<>'cancelled' AND d.attendance_source=%s
              AND t.state IN ('verified','confirmed') AND t.resolved_name=a.display_name
              AND d.tutor_name=a.display_name""", [group_id, ATTENDANCE])
        return {(pk, digest): name for pk, digest, name in cursor.fetchall()}


def decide(records, artifacts, directory, *, aliases=None):
    """Never equate attendance alone, a generic admin role or a shared name with teaching."""
    if not records:
        return Decision('pending', 'awaiting_attendance')
    parts = active_artifacts(artifacts)
    recordings = [p for p in parts if p['artifact_type'] == 'recording' and not prelecture_artifact(p)]
    if not recordings:
        return Decision('pending', 'awaiting_recording')
    winners = {}
    teaching_seconds = defaultdict(float)
    weighted_scores = defaultdict(float)
    total_seconds = 0
    handover = False
    used_alias = False
    missing = False
    for part in recordings:
        start, end = instant(part.get('created_datetime')), instant(part.get('end_datetime'))
        cues = saved_cues(part, parts)
        if not start or not end or end <= start or not cues:
            missing = True
            continue
        people = roster(records, start, directory)
        plan = lecturer_plan(people, cues, (end - start).total_seconds())
        speakers = {s['speaker_id'] for s in plan['segments'] if s['speaker_id']}
        handover |= len(speakers) > 1
        if not plan['primary_id'] or not speakers:
            return Decision('review', 'multiple_teachers' if handover else plan['reason'] or 'speaker_unverified')
        winner = next(p for p in people if p['id'] == plan['primary_id'])
        candidates = directory.get(winner['email'], {})
        if len(candidates) != 1:
            return Decision('review', 'staff_identity_ambiguous')
        pk, label = next(iter(candidates.items()))
        if not _label_key(label) or _label_key(label) != _label_key(winner['name']):
            digest = speaker_digest(winner)
            approved = (aliases or {}).get((pk, digest)) if digest else None
            if not approved or approved.casefold() != winner['name'].casefold():
                return Decision('review', 'staff_name_mismatch')
            label = approved
            used_alias = True
        if pk in winners and winners[pk] != label:
            return Decision('review', 'staff_name_mismatch')
        winners[pk] = label
        # Only count the globally elected teacher's actual segments. A weak
        # handover or a long clip of silence cannot win by duration alone.
        seconds = sum(s['end'] - s['start'] for s in plan['segments'] if s['speaker_id'] == winner['id'])
        total_seconds += (end - start).total_seconds()
        teaching_seconds[pk] += seconds
        score = next(s['score'] for s in plan['scores'] if s['id'] == winner['id'])
        weighted_scores[pk] += score * seconds
    if missing or not winners:
        return Decision('pending', 'awaiting_transcript')
    if len(winners) > 1 or handover:
        primary = max(weighted_scores, key=weighted_scores.get)
        other_seconds = total_seconds - teaching_seconds[primary]
        if (weighted_scores[primary] < MIN_SCORE * total_seconds or
                weighted_scores[primary] - 100 * other_seconds < MIN_MARGIN * total_seconds):
            return Decision('review', 'multiple_teachers')
        return Decision('verified', 'dominant_sustained_teacher', winners[primary])
    reason = 'approved_speaker_alias' if used_alias else ELECTION_REVISION
    return Decision('verified', reason, next(iter(winners.values())))


def evidence(occurrence):
    """Keep transcript text and other attendee details out of the decision record."""
    with connection.cursor() as cursor:
        cursor.execute('''SELECT jsonb_build_object(
            'identity', raw_data->'identity', 'role', raw_data->'role',
            'emailAddress',raw_data->'emailAddress','attendanceIntervals',raw_data->'attendanceIntervals')
            FROM curriculum.live_session_attendance WHERE occurrence_id=%s''', [occurrence])
        records = [json.loads(row[0]) if isinstance(row[0], str) else row[0] for row in cursor.fetchall()]
        cursor.execute('''SELECT id, occurrence_id, artifact_type, created_datetime, end_datetime,
              content_correlation_id, call_id, jsonb_build_object(
                  'lmsRetainedDuplicate',metadata->'lmsRetainedDuplicate',
                  'lmsBunnyRecording',metadata->'lmsBunnyRecording',
                  'lmsTranscriptTimeline',jsonb_build_object(
                      'version',metadata#>'{lmsTranscriptTimeline,version}',
                      'cues',(SELECT jsonb_agg(jsonb_build_object(
                           'speaker',cue->'speaker','start',cue->'start','end',cue->'end'))
                           FROM jsonb_array_elements(metadata#>'{lmsTranscriptTimeline,cues}') cue)
                  )) AS metadata
            FROM curriculum.live_session_artifacts WHERE occurrence_id=%s
              AND artifact_type IN ('recording','transcript')''', [occurrence])
        columns = [info[0] for info in cursor.description]
        return records, [dict(zip(columns, row)) for row in cursor.fetchall()]


def enqueue(delivery, scheduled_name):
    """Called within the delivery transaction only for a new finalised register."""
    with connection.cursor() as cursor:
        cursor.execute(f'''INSERT INTO {TABLE} (delivery_id,scheduled_name,state,reason,next_check_at)
            VALUES (%s,%s,'pending','awaiting_evidence',now()) ON CONFLICT DO NOTHING''',
                       [delivery.pk, scheduled_name])


def resolve(delivery_id, directory):
    with transaction.atomic(), connection.cursor() as cursor:
        delivery = FeedbackDelivery.objects.select_for_update(skip_locked=True).filter(
            pk=delivery_id, attendance_source=ATTENDANCE,
            form_id__in=FeedbackForm.objects.filter(form_type='post_lecture').values('id'),
        ).first()
        if not delivery:
            return 'skipped'
        cursor.execute(f'''SELECT created_at FROM {TABLE} WHERE delivery_id=%s AND state IN ('pending','review')
            AND next_check_at<=now() FOR UPDATE''', [delivery_id])
        row = cursor.fetchone()
        if not row:
            return 'skipped'
        if delivery.status == 'cancelled':
            cursor.execute(f"""UPDATE {TABLE} SET state='review',reason='lecture_cancelled',
                next_check_at=NULL,revision=revision+1,updated_at=now() WHERE delivery_id=%s""", [delivery_id])
            return 'skipped'
        value = decide(*evidence(delivery.occurrence_key), directory,
                       aliases=approved_speakers(delivery.group_id))
        retry_at = None
        if value.state == 'pending':
            if timezone.now() - row[0] >= timedelta(hours=24):
                value = Decision('review', value.reason)
            else:
                retry_at = timezone.now() + timedelta(minutes=5)
        if delivery.tutor_name and delivery.tutor_name != value.name:
            value = Decision('review', 'existing_label_changed')
            retry_at = None
        if (value.state == 'review' and not delivery.tutor_name
                and timezone.now() - row[0] < timedelta(hours=24)):
            retry_at = timezone.now() + timedelta(hours=4)
        if value.state == 'verified':
            FeedbackDelivery.objects.filter(pk=delivery_id).update(tutor_name=value.name, updated_at=timezone.now())
        cursor.execute(f'''UPDATE {TABLE} SET state=%s,reason=%s,resolved_name=%s,next_check_at=%s,
             revision=revision+1,updated_at=now() WHERE delivery_id=%s''',
                       [value.state, value.reason, value.name, retry_at, delivery_id])
        return value.state


def process_pending(limit=25):
    """Periodic Quality pass. A failed import must not undo attendance or block other lectures."""
    if connection.vendor != 'postgresql':
        return {}
    with connection.cursor() as cursor:
        cursor.execute(f'''SELECT delivery_id FROM {TABLE} WHERE state IN ('pending','review') AND next_check_at<=now()
            ORDER BY next_check_at,delivery_id LIMIT %s''', [limit])
        ids = [row[0] for row in cursor.fetchall()]
    if not ids:
        return {}
    directory = teaching_directory()
    result = defaultdict(int)
    for pk in ids:
        try:
            result[resolve(pk, directory)] += 1
        except Exception as exc:
            logger.warning('Could not match feedback lecturer for delivery %s (%s)', pk, type(exc).__name__)
            with connection.cursor() as cursor:
                cursor.execute(f"""UPDATE {TABLE} SET state='review', reason='evidence_unavailable',
                    next_check_at=CASE WHEN created_at>now()-interval '24 hours' THEN now()+interval '4 hours' END,
                    revision=revision+1,updated_at=now()
                    WHERE delivery_id=%s AND state IN ('pending','review') AND next_check_at<=now()""", [pk])
            result['failed'] += 1
    return dict(result)
