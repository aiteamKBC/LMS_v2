"""Deterministic tutor-video decisions, independent of LMS teacher assignments.

All scores rank available evidence; they are not identity probabilities.
Missing or ambiguous evidence produces a screen-only decision.
"""
from datetime import datetime, timezone
import hashlib
import json
import math
import unicodedata

VERSION = 'tutor-video-v1'
ELECTION_REVISION = 'trusted-staff-4'
WEIGHTS = {'speech': 50, 'long_speech': 25, 'role': 20, 'attendance': 5}
MIN_SCORE = 70
MIN_MARGIN = 15
MIN_SPEECH_SECONDS = 45
WINDOW_SECONDS = 300
STEP_SECONDS = 60
LONG_TURN_SECONDS = 30
TURN_GAP_SECONDS = 2
ELIGIBLE_ROLES = frozenset({'presenter', 'coorganizer', 'organizer'})


def instant(value):
    if not value:
        return None
    try:
        value = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def name_key(value):
    return ''.join(ch for ch in unicodedata.normalize('NFKC', str(value or '')).casefold() if ch.isalnum())


def binding(asset):
    scope = asset.scope or {}
    values = [VERSION, str(asset.pk), asset.target_kind, asset.target_id, asset.component_id,
              asset.source_url, asset.source_at_start, asset.library_id, asset.collection_id,
              {key: scope.get(key, '') for key in ('module_id', 'series_id', 'occurrence_id',
               'programme_id', 'cohort_id', 'group_id', 'graph_artifact_id')}]
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def applies(asset, policy):
    if asset.target_kind != 'live_session' or not policy:
        return False
    # Disabling an already activated policy pauses its new imports; it cannot
    # silently resume the previous raw uploader for those recordings.
    if policy.get('enabled') is not True and not policy.get('activated_at'):
        return False
    enabled_at, created = instant(policy.get('activated_at')), instant(asset.created_at)
    # A malformed activation cannot silently opt a new source into raw upload.
    if enabled_at is None or created is None:
        raise ValueError('Tutor video activation metadata is incomplete.')
    return created >= enabled_at


def original_representation(asset, policy):
    if asset.target_kind != 'live_session':
        return True
    if asset.scope.get('tutor_video_version') == VERSION:
        return False
    try:
        return not applies(asset, policy)
    except ValueError:
        return False


def ranges(values, start, end, *, gap=0):
    result = []
    valid = []
    for a, b in values:
        if not all(isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x) for x in (a, b)):
            continue
        a, b = max(start, a), min(end, b)
        if b > a:
            valid.append((a, b))
    for a, b in sorted(valid):
        if result and a <= result[-1][1] + gap:
            result[-1] = (result[-1][0], max(b, result[-1][1]))
        else:
            result.append((a, b))
    return result


def seconds(values):
    return sum(b - a for a, b in values)


def joined_teaching_identities(people):
    """Rejoin IDs may share one verified mailbox; a shared name is insufficient."""
    groups = {}
    for person in people:
        email = str(person.get('email') or '').strip().casefold()
        consent = str(person.get('recording_guest_binding') or '')
        identity = (('email', email) if '@' in email else
                    ('recording', consent) if len(consent) == 64 and all(c in '0123456789abcdef' for c in consent) else None)
        if (person.get('trusted_staff') is True and not person.get('service_account')
                and identity and name_key(person.get('name'))):
            groups.setdefault((identity, name_key(person['name'])), []).append(person)
    replacements, absorbed = {}, set()
    for rows in groups.values():
        if len(rows) < 2:
            continue
        canonical = min(rows, key=lambda row: str(row['id']))
        roles = {'organizer': 3, 'coorganizer': 2, 'presenter': 1}
        replacements[canonical['id']] = {
            **canonical,
            'role': max((str(row.get('role') or '').lower().replace('-', '') for row in rows),
                        key=lambda role: roles.get(role, 0)),
            'intervals': [interval for row in rows for interval in row.get('intervals', [])],
        }
        absorbed.update(row['id'] for row in rows if row['id'] != canonical['id'])
    return [replacements.get(row['id'], row) for row in people if row['id'] not in absorbed]


def speaker_evidence(people, cues, start, end):
    if end <= start:
        return [], 'invalid_window'
    identities = {str(row.get('id', '')) for row in people}
    if '' in identities or len(identities) != len(people):
        return [], 'ambiguous_participant_identity'
    people = joined_teaching_identities(people)
    by_name = {}
    for row in people:
        by_name.setdefault(name_key(row.get('name')), []).append(row)
    assigned = {str(row['id']): [] for row in people}
    for cue in cues:
        matches = by_name.get(name_key(cue.get('speaker')), [])
        if len(matches) == 1 and name_key(cue.get('speaker')):
            assigned[str(matches[0]['id'])].append((cue.get('start'), cue.get('end')))
    scores = []
    for row in people:
        key = str(row['id'])
        speech = ranges(assigned[key], start, end)
        turns = ranges(speech, start, end, gap=TURN_GAP_SECONDS)
        long_turns = [(a, b) for a, b in turns if b - a >= LONG_TURN_SECONDS]
        long_seconds = seconds([(max(a, c), min(b, d)) for a, b in speech for c, d in long_turns
                                if min(b, d) > max(a, c)])
        scores.append({'id': key, 'name': row.get('name', ''),
            'role': str(row.get('role', '')).lower().replace('-', ''),
            'eligible': row.get('trusted_staff') is True
                        and not row.get('service_account', False) and len(by_name.get(name_key(row.get('name')), [])) == 1,
            'speech_seconds': seconds(speech), 'long_speech_seconds': long_seconds,
            'attendance_seconds': seconds(ranges(row.get('intervals', []), start, end)),
            'long_turns': long_turns})
    if not any(row.get('trusted_staff') is True for row in people):
        return scores, 'teaching_identity_unverified'
    total_speech = sum(row['speech_seconds'] for row in scores)
    total_long = sum(row['long_speech_seconds'] for row in scores)
    if not total_speech:
        return scores, 'speaker_attribution_unavailable'
    for row in scores:
        row['score'] = (
            WEIGHTS['speech'] * row['speech_seconds'] / total_speech
            + WEIGHTS['long_speech'] * row['long_speech_seconds'] / total_long if total_long else
            WEIGHTS['speech'] * row['speech_seconds'] / total_speech)
        row['score'] += WEIGHTS['role'] * (row['role'] in ELIGIBLE_ROLES)
        row['score'] += WEIGHTS['attendance'] * min(1, row['attendance_seconds'] / (end - start))
    return sorted(scores, key=lambda row: (-row['score'], row['id'])), ''


def elect(people, cues, start, end):
    scores, reason = speaker_evidence(people, cues, start, end)
    if reason:
        return None, scores, reason
    eligible = [row for row in scores if row['eligible'] and row['speech_seconds'] >= MIN_SPEECH_SECONDS]
    if not eligible:
        return None, scores, 'no_eligible_sustained_speaker'
    best = eligible[0]
    other = max((row['score'] for row in scores if row['id'] != best['id']), default=0)
    if best['score'] < MIN_SCORE or best['score'] - other < MIN_MARGIN:
        return None, scores, 'speaker_scores_ambiguous'
    return best['id'], scores, ''


def lecturer_plan(people, cues, duration):
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise ValueError('Invalid recording duration.')
    primary, overall, reason = elect(people, cues, 0, duration)
    changes = [(0.0, primary)]
    pending, pending_at, consecutive = None, 0, 0
    windows = []
    for start in range(0, max(1, math.ceil(duration - WINDOW_SECONDS + 1)), STEP_SECONDS):
        end = min(duration, start + WINDOW_SECONDS)
        winner, scores, window_reason = elect(people, cues, start, end)
        windows.append({'start': start, 'end': end, 'winner': winner, 'reason': window_reason})
        if winner is None or winner == changes[-1][1]:
            pending, consecutive = None, 0
            continue
        if winner != pending:
            pending, consecutive = winner, 1
            record = next(row for row in scores if row['id'] == winner)
            pending_at = min((a for a, b in record['long_turns']), default=start)
        else:
            consecutive += 1
        if consecutive >= 2:
            changes.append((max(changes[-1][0], float(pending_at)), winner))
            pending, consecutive = None, 0
    segments = []
    for i, (start, speaker) in enumerate(changes):
        end = changes[i + 1][0] if i + 1 < len(changes) else duration
        if end > start:
            segments.append({'start': start, 'end': end, 'speaker_id': speaker})
    return {'version': VERSION, 'primary_id': primary, 'reason': reason,
            'segments': segments, 'scores': overall, 'windows': windows}


def sample_lecturer_plan(plan, offset, duration):
    """Keep the full recording's teaching identities in an operator's test clip."""
    segments = [{'start': max(0, row['start']-offset),
                 'end': min(duration, row['end']-offset), 'speaker_id': row['speaker_id']}
                for row in plan['segments'] if row['end'] > offset and row['start'] < offset+duration]
    if not segments or segments[0]['start'] != 0 or segments[-1]['end'] != duration:
        raise ValueError('The test clip falls outside the full lecturer plan.')
    return {**plan, 'segments': segments}
