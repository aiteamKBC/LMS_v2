"""Aggregate projection of the existing authorised Hub reads. No record fields leave Django."""
from collections import Counter, defaultdict
from datetime import datetime, timezone

SOURCES = {'sessions', 'history', 'teaching', 'calls', 'feedback'}


def highlights(source, data):
    buckets = defaultdict(Counter)
    for row in data['responses' if source == 'feedback' else source]:
        day = row['date'] or ''
        if source in ('sessions', 'history'):
            kind = row['kind']
            if kind not in ('PR', 'MCM'):
                continue
            if source == 'sessions':
                # Mirror New Criteria, including version checks and attendance exclusions.
                if not row['answers'] or not day or day < data['start']:
                    continue
                ratings = [a['rag'] for a in row['answers']]
            else:
                if row['status'] != 'completed':
                    continue
                ratings = [rating for _, rating in (row['metrics'] or [])]
            valid = [v for v in ratings if v in ('gold', 'green', 'amber', 'red')]
            buckets[day, kind].update(total=1, base=len(valid),
                                      positive=sum(v in ('green', 'gold') for v in valid))
        elif source == 'feedback':
            if not row['tForm']:
                buckets[day, row['type']].update(total=1, base=1, positive=int(row['sentiment'] == 'Positive'))
        elif source == 'teaching':
            if row['heldSeconds'] is None:
                continue
            analysed = row.get('unified') or (row.get('analysisStatus') or row['score']).lower() == 'completed'
            buckets[day, ''].update(total=1, base=1, positive=int(analysed), recorded=int(row['recordingLinked']))
        elif source == 'calls':
            clips = row['recordings']
            rated = [c['rating'] for c in clips if c['rating'] in ('Excellent', 'Good', 'Bad')]
            buckets[day, ''].update(total=1, answered=int(row['answered']), recorded=len(clips),
                                    ratedCalls=int(bool(rated)), base=len(rated),
                                    positive=sum(v in ('Good', 'Excellent') for v in rated))
    return {
        'asOf': datetime.now(timezone.utc),
        'buckets': [dict(date=day, group=group, **counts) for (day, group), counts in buckets.items()],
    }
