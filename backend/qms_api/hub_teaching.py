"""Read-only whole-lecture assessment. No provider calls or saved review changes."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from coach_api.quality_feedback_catalog import default_feedback
from curriculum_api.attendance_link_policy import apply_reviewed_identities
from curriculum_api.attendance_link_store import identity_rules
from curriculum_api.session_media_policy import active_artifacts, artifact_metadata, transcript_timing_ready
from curriculum_api.session_results import attendance_alias_rows, attendance_identity_link_rows
from curriculum_api.session_results_policy import attendance_display_name, instant
from .hub_sources import ATTENDEE_EXCLUDED_AT, digest, lms
from .models import HubAnalysis


VERSION = 'teaching-unified-v1'
MET, PARTIAL, NOT_MET = 'Met', 'Partially Met', 'Not Met'

# Retain the original questions as evidence prompts, never as extra votes.
PROMPTS = {
    'criterion-1': ['Learning objectives: clearly explained at the start',
                    'Structure and pacing: well organised and appropriately timed'],
    'criterion-2': ['Content alignment: matches the curriculum or apprenticeship standard',
                    'Real-world examples: incorporated into the content'],
    'criterion-3': ['Learner engagement: interaction, questions, activities'],
    'criterion-4': ['Teaching methods and resources: appropriate and inclusive'],
    'criterion-5': ['Understanding checks: conducted during the session'],
}


def checklist():
    form = default_feedback('FORM_TEACHING')
    items = []
    for section in form['sections']:
        for c in section['criteria']:
            if c['type'] != 'rating':
                continue
            items.append(dict(id=c['id'], title=c['text'], source='Observation',
                              descriptors={name.title(): text for name, text in c['descriptors'].items()},
                              allowNa=c['allowNa'], prompts=PROMPTS.get(c['id'], []), rating=None))
    if [c['id'] for c in items] != [f'criterion-{n}' for n in range(1, 12)]:
        raise ValueError('Review the teaching checklist mapping before using a changed template.')
    items.extend([
        dict(id='duration', title='Session duration: minimum of two hours', source='Measured',
             rating=None, descriptors={MET: '105 minutes or more.', PARTIAL: '95 to 104 minutes.',
                                       NOT_MET: 'Fewer than 95 minutes.'}),
        dict(id='punctuality', title='Punctuality: session starts and ends on time', source='Measured',
             rating=None, descriptors={MET: 'Started at most 20 minutes late and ended at most 20 minutes early.',
                                       NOT_MET: 'Started more than 20 minutes late or ended more than 20 minutes early.'}),
        dict(id='conduct', title='Professional demeanor: maintained throughout', source='Observation',
             rating=None, descriptors={MET: 'No unprofessional behaviour in the transcript.',
                                       PARTIAL: 'One clear incident.', NOT_MET: 'Repeated or serious misconduct.'}),
        dict(id='next-steps', title='Next steps: clear follow-up activities communicated', source='Observation',
             rating=None, descriptors={MET: 'A follow-up such as homework, the next topic, assessment preparation, resources or workshops.',
                                       PARTIAL: 'Only vague follow-up.', NOT_MET: 'No follow-up communicated.'}),
    ])
    return items


def transcript_window(artifacts):
    """Cue times are seconds relative to each transcript's own creation instant."""
    spans, speakers = [], set()
    complete = True
    for part in active_artifacts(artifacts):
        origin = instant(part.get('created_datetime'))
        if not origin or not transcript_timing_ready(part):
            return None
        cues = artifact_metadata(part)['lmsTranscriptTimeline']['cues']
        if not cues:
            return None
        first, last = None, None
        for cue in cues:
            if not isinstance(cue, dict):
                return None
            start, end = cue.get('start'), cue.get('end')
            if not all(type(x) in (float, int) for x in (start, end)) or not 0 <= start < end:
                return None
            first = start if first is None else min(first, start)
            last = end if last is None else max(last, end)
            speaker = normal(cue.get('speaker'))
            if speaker:
                speakers.add(speaker)
            else:
                complete = False
        try:
            spans.append((origin + timedelta(seconds=first), origin + timedelta(seconds=last)))
        except OverflowError:
            return None
    if not spans:
        return None
    return min(a for a, _ in spans), max(b for _, b in spans), speakers if complete else None


def normal(value):
    return ' '.join(str(value or '').casefold().split())


def lecture_attendance(session):
    """Match the register using account identities and reviewed links only."""
    key, module = session['id'], session['module_catalogue_id']
    register = lms("""
        SELECT learner_profile_id, learner_email, """ + ATTENDEE_EXCLUDED_AT + """ AS excluded_at
        FROM curriculum.live_session_learner_attendance a
        WHERE occurrence_id=%s AND live_session_id=%s AND module_catalogue_id=%s
          AND (attendance_source_occurrence_id IS NULL OR attendance_source_occurrence_id=occurrence_id)
          AND attendance_status='present' AND attendance_basis IN ('teams','teams_qr') AND attended_seconds>0
    """, [key, session['live_session_id'], module])
    emails = {}
    exclusions = {}
    for entry in register:
        email = normal(entry['learner_email'])
        if not email or email in emails:
            return []
        emails[email] = entry['learner_profile_id']
        if entry.get('excluded_at'):
            exclusions[entry['learner_profile_id']] = entry['excluded_at']
    if not emails:
        return []
    raw = lms("""
        SELECT id, occurrence_id, display_name, email, role, raw_data
        FROM curriculum.live_session_attendance WHERE occurrence_id=%s AND total_attendance_seconds>0
    """, [key])
    resolved = apply_reviewed_identities(raw, attendance_alias_rows(module),
                                         attendance_identity_link_rows([key]), identity_rules([module]))
    result = []
    for row in resolved:
        learner = emails.get(normal(row['email']))
        linked = (row.get('identityRule') or {}).get('learner_profile_id')
        if learner is not None and (row['identityReviewRequired'] or
                                    (linked is not None and str(linked) != str(learner))):
            return []
        result.append(dict(display_name=attendance_display_name(row), email=row['email'], learner=learner,
                           excluded_at=exclusions.get(learner)))
    # Never shrink the denominator just because an account could not be matched.
    return result if set(emails.values()) <= {r['learner'] for r in result} else []


def participation(speakers, attendance, tutor):
    """Require an identified tutor and unambiguous speaker-to-attendee identities."""
    tutor = normal(tutor)
    if not speakers or not tutor:
        return None
    names = defaultdict(set)
    learners = set()
    found_tutor = False
    for row in attendance:
        email, learner = normal(row['email']), row['learner']
        name = normal(row['display_name'])
        if email == tutor:
            if learner is not None:
                return None
            found_tutor = True
            identity = 'tutor'
        elif row.get('excluded_at'):
            # Keep collisions visible so we never attribute an internal speaker to a learner.
            if name:
                names[name].add(f'excluded:{learner}')
            continue
        elif learner is not None:
            identity = f'learner:{learner}'
            learners.add(identity)
        else:
            # Guests do not count towards learner attendance. Keep their names
            # for collision detection when a speaker shares a display name.
            if name:
                names[name].add('other')
            continue
        if not name:
            return None
        names[name].add(identity)
    if not found_tutor or not learners or any(len(names[name]) != 1 for name in speakers):
        return None
    spoken = set.union(*(names[name] for name in speakers)) & learners
    return dict(spoke=len(spoken), attended=len(learners), percent=round(100 * len(spoken) / len(learners), 1))


def evaluate(session, artifacts, attendance=None):
    items = checklist()
    now = datetime.now(timezone.utc)
    actual_start, actual_end = instant(session.get('actual_start')), instant(session.get('actual_end'))
    result = dict(id=session['id'], version=VERSION, criteria=items, state='Needs review',
                  reason='A complete transcript timeline and scheduled start and end are required.',
                  participation=None, minutes=None, actualStart=None, actualEnd=None)
    # Display the call independently of the transcript and never substitute scheduled times.
    if actual_start and actual_end and actual_start < actual_end <= now:
        result.update(actualStart=actual_start, actualEnd=actual_end)
    window = transcript_window(artifacts)
    if window and window[0] < window[1] <= now:
        result.update(first=window[0], last=window[1])
    planned, finish = instant(session['scheduled_start']), instant(session['scheduled_end'])
    if not planned or not finish or finish <= planned:
        return result
    result.update(scheduledStart=planned, scheduledEnd=finish)
    if not window:
        return result
    first, last, speakers = window
    if last > now or first >= last or (actual_end or finish) > now:
        result['reason'] = 'The lecture must have ended and its transcript times must be confirmed.'
        return result
    minutes = int(((last - first).total_seconds() + 30) // 60)
    result['minutes'] = minutes
    if minutes < 20:
        result.update(state='Not delivered', reason='The transcript spans fewer than 20 minutes.')
        return result
    start = (first - planned).total_seconds() / 60
    end = (last - finish).total_seconds() / 60
    measured = {c['id']: c for c in items if c['source'] == 'Measured'}
    measured['duration'].update(rating=MET if minutes >= 105 else PARTIAL if minutes >= 95 else NOT_MET,
                                reason=f'{minutes} minutes from the first transcript cue to the last.')
    measured['punctuality'].update(rating=MET if start <= 20 and end >= -20 else NOT_MET,
                                  reason=f'Start {start:+.2f} min · End {end:+.2f} min relative to schedule. '
                                         'Positive values mean later.')
    result.update(state='Timing assessed', reason='Observation criteria are awaiting assessment.')
    if speakers and session['tutor']:
        if attendance is None:
            attendance = lecture_attendance(session)
        result['participation'] = participation(speakers, attendance, session['tutor'])
    return result


def lecture_inputs(key):
    rows = lms("""
        SELECT o.id::text id, o.live_session_id, o.scheduled_start, o.scheduled_end, o.actual_start, o.actual_end,
               m.module_catalogue_id, m.tutor_email tutor, m.tutor_name, m.title
        FROM curriculum.live_session_occurrences o
        JOIN curriculum.live_sessions s ON s.id=o.live_session_id
        JOIN curriculum.modules m ON m.module_catalogue_id=s.module_catalogue_id
        WHERE o.id=%s AND m.deleted_at IS NULL AND NOT coalesce(m.is_programme_deleted,false)
          AND lower(coalesce(o.status,'')) NOT IN ('cancelled','canceled')
    """, [key])
    if len(rows) != 1:
        return None
    row = rows[0]
    parts = lms("""
        SELECT occurrence_id, created_datetime, metadata
        FROM curriculum.live_session_artifacts WHERE occurrence_id=%s AND artifact_type='transcript'
        ORDER BY created_datetime, id
    """, [key])
    return row, parts


def lecture_id(key):
    return 'lecture:' + digest(str(key))


def source_version(row, parts, report):
    timelines = [(p['created_datetime'], artifact_metadata(p)['lmsTranscriptTimeline']['cues'])
                 for p in active_artifacts(parts)]
    return digest([row, timelines, report['participation'], checklist()])


def saved_lectures():
    return HubAnalysis.objects.filter(form_version=VERSION, status='completed', session_id__startswith='lecture:')


def cited_excerpts(parts, first, observations):
    """Resolve only cited ranges, using the transcript clock in hub_lecture_pilot.prepare."""
    wanted = {(clip['start'], clip['end']) for item in observations.values() for clip in item['clips']}
    excerpts = {}
    for part in active_artifacts(parts):
        offset = (instant(part['created_datetime']) - first).total_seconds()
        for cue in artifact_metadata(part)['lmsTranscriptTimeline']['cues']:
            bounds = (round(offset + cue['start'], 3), round(offset + cue['end'], 3))
            if bounds not in wanted:
                continue
            text = cue.get('text')
            # Two speakers can share a timestamp. The saved range cannot disambiguate them.
            if bounds in excerpts or not isinstance(text, str) or not text.strip():
                excerpts[bounds] = {}
                continue
            excerpts[bounds] = {'text': text.strip()}
            speaker = cue.get('speaker')
            if isinstance(speaker, str) and speaker.strip() and '@' not in speaker:
                excerpts[bounds]['speaker'] = speaker.strip()
    return excerpts


def lecture_detail(key, *, include_evidence=False):
    inputs = lecture_inputs(key)
    if not inputs:
        return None
    row, parts = inputs
    report = evaluate(row, parts)
    if report['state'] != 'Timing assessed' or not row.get('actual_end'):
        return report
    job = saved_lectures().filter(session_id=lecture_id(row['id'])).first()
    if job:
        note = ''
        if job.source_version != source_version(row, parts, report):
            # Reconstruct only the scope at save time. Still require an exact evidence digest.
            register = lecture_attendance(row)
            original = [dict(r, excluded_at=None) if r.get('excluded_at') and r['excluded_at'] > job.created_at
                        else r for r in register]
            if register == original or job.source_version != source_version(row, parts, evaluate(row, parts, original)):
                report['reason'] = 'Evidence changed since the saved assessment. Observation ratings need review.'
                return report
            note = ' Participation excludes internal accounts. Saved ratings reflect the original register.'
        observations = job.result['observations']
        if include_evidence:
            excerpts = cited_excerpts(parts, report['first'], observations)
        for item in report['criteria']:
            if item['source'] == 'Observation':
                item.update(observations[item['id']])
                if include_evidence:
                    item['clips'] = [
                        {**clip, **excerpts.get((clip['start'], clip['end']), {})}
                        for clip in item['clips']
                    ]
        report.update(state='Completed', reason=f'AI observations by {job.model}. Timing is measured separately.{note}')
    return report
