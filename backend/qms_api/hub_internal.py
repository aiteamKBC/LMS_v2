"""Read-only summaries for the executive improvement view. Never return source records."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json

from .hub_sources import UK, external, lms
from .hub_teaching import lecture_id, saved_lectures

SOURCES = {'sessions', 'history', 'teaching', 'calls', 'feedback', 'actions'}


def teaching_ratings():
    legacy = lms("""
        SELECT DISTINCT ON (occurrence_id) occurrence_id, result->'counts' AS counts
        FROM quality_hub.quality_teachinganalysis WHERE status='completed'
        ORDER BY occurrence_id, requested_at DESC, id DESC""")
    counts = {str(row['occurrence_id']): json.loads(row['counts']) if isinstance(row['counts'], str)
              else row['counts'] for row in legacy}
    unified = {}
    for key, result in saved_lectures().order_by('created_at').values_list('session_id', 'result'):
        # Only the colour-based checklist uses the scale displayed in this view.
        unified[key] = Counter(str(answer.get('rating')).lower()
                               for code, answer in result['observations'].items()
                               if code.startswith('criterion-'))
    return counts, unified


def human_teaching():
    return external('sessions', """
        SELECT (starts_at AT TIME ZONE 'Europe/London')::date AS date,
          (SELECT jsonb_agg(lower(x.value->>'rating')) FROM jsonb_each(
            CASE WHEN jsonb_typeof(payload#>'{form,criteria}')='object'
              THEN payload#>'{form,criteria}' ELSE '{}'::jsonb END) x) AS ratings
        FROM lms_quality.review
        WHERE payload->>'reviewType'='FORM_TEACHING' AND status='completed'""")


def criteria(bucket, counts):
    base = sum(counts.get(key, 0) for key in ('green', 'gold', 'red', 'amber'))
    bucket.update(base=base, red=counts.get('red', 0), amber=counts.get('amber', 0))


def action_counts(data):
    today = datetime.now(UK).date()
    counts = Counter()
    for kind in ('tickets', 'plans', 'findings'):
        for item in data[kind]:
            state = item['status'].lower().replace(' ', '_').replace('-', '_')
            if state in ('closed', 'cancelled', 'canceled', 'completed', 'resolved', 'verified'):
                continue
            counts[kind] += 1
            if kind == 'findings':
                counts['high'] += int(item['severity'].lower() == 'high')
                counts['inProgress'] += int(state == 'in_progress')
                continue
            due = item['due']
            if not due:
                counts[kind + 'Undated'] += 1
            elif due < today:
                counts[kind + 'Late'] += 1
            elif due == today:
                counts[kind + 'Today'] += 1
            if kind == 'tickets':
                stage = {'in_progress': 'working', 'awaiting_verification': 'verification',
                         'submitted': 'verification', 'assigned': 'assigned'}.get(state)
                counts[stage or ('assigned' if item['owner'] else 'open')] += 1
                counts['urgent'] += int(not item['owner'] and item['priority'].lower() == 'high')
    return dict(counts)


def summarise(source, data):
    groups = defaultdict(Counter)
    labels = defaultdict(Counter)
    if source == 'actions':
        failed = lms("""SELECT count(*) AS signed, count(*) FILTER (WHERE failed_count>0) AS failed
                        FROM quality_hub.quality_qualityreview WHERE source_type='engagement_call'
                        AND signed_at IS NOT NULL AND status='signed'""")[0]
        groups['', 'actions'].update(**action_counts(data), **failed)
    if source == 'teaching':
        legacy, unified = teaching_ratings()
    if source == 'history':
        for review in human_teaching():
            bucket = groups[review['date'] or '', 'teaching']
            bucket.update(total=1)
            criteria(bucket, Counter(review['ratings'] or []))
    for row in data.get('responses' if source == 'feedback' else source, []):
        day = row['date'] or ''
        if source == 'sessions':
            report = row.get('old')
            if not report:
                continue
            key = day, row['kind']
            groups[key].update(total=1, red=int(report['rag'] == 'red'), amber=int(report['rag'] == 'amber'))
            labels[key].update({label for label, rating in report['metrics'] if label and rating == 'red'})
        elif source == 'history':
            bucket = groups[day, row['kind']]
            if row['status'] == 'draft':
                bucket.update(drafts=1)
            elif row['status'] == 'completed':
                ratings = {str(v).lower() for _, v in row['metrics'] or []}
                bucket.update(total=1, red=int('red' in ratings), amber=int('amber' in ratings and 'red' not in ratings))
        elif source == 'feedback':
            score = row['score']
            groups[day, row['type']].update(total=1, red=int(score is not None and float(score) < 50),
                                             tests=int(row['tForm']), testRed=int(row['tForm'] and score is not None and float(score) < 50))
        elif source == 'teaching' and row['heldSeconds'] is not None:
            bucket = groups[day, '']
            bucket.update(total=1)
            if row.get('unified') or (row.get('analysisStatus') or row['score']).lower() == 'completed':
                bucket.update(analysed=1)
                counts = unified.get(lecture_id(row['id'])) if row.get('unified') else legacy.get(row['id'])
                if counts:
                    criteria(bucket, counts)
        elif source == 'calls':
            bucket = groups[day, '']
            bucket.update(total=1, answered=int(row['answered']), clips=len(row['recordings']))
            for clip in row['recordings']:
                if clip['state'] == 'ready':
                    bucket.update(analysed=1)
                    if clip['rating'] in ('Bad', 'Good', 'Excellent') and row['answered']:
                        bucket.update(base=1, red=int(clip['rating'] == 'Bad'))
                    elif clip['score'] is not None:
                        bucket.update(numeric=1)
                    else:
                        bucket.update(unrated=1)
                elif clip['state'] in ('failed', 'error'):
                    bucket.update(failed=1)
                else:
                    bucket.update(waiting=1)
    return dict(asOf=datetime.now(timezone.utc), rows=[
        dict(date=d, group=g, metrics=dict(labels[d, g]), values=dict(counts))
        for (d, g), counts in groups.items()])
