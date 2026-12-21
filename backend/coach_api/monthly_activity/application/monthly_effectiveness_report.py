"""Coach-only monthly Quality summary from the same rated reviews as the page."""
from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from coach_api.quality.application.effectiveness import effectiveness_summary
from coach_api.quality.infrastructure import quality_review_store as store


LONDON = ZoneInfo('Europe/London')
RANK = {'red': 0, 'amber': 1, 'green': 2, 'gold': 3}
PAGE_SIZE = 500
MAX_ROWS = 100000


def report_window(now):
    """The send is due from 09:00 UK time on the 25th; freeze its data there."""
    local = now.astimezone(LONDON)
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    cutoff = local.replace(day=25, hour=9, minute=0, second=0, microsecond=0)
    return start, cutoff


def load_reviews():
    """Read only the public effectiveness projection, never learner/evidence data."""
    reviews = []
    offset = 0
    while True:
        rows, next_offset = store.effectiveness_reviews(offset, PAGE_SIZE)
        reviews.extend(effectiveness_summary(row) for row in rows)
        if next_offset is None:
            return reviews
        if next_offset > MAX_ROWS:
            raise ValueError('The quality review history exceeds the monthly report limit.')
        offset = next_offset


def _meeting_rows(reviews, coach_email, cutoff):
    meetings = {}
    for review in reviews:
        if review['coachEmail'].strip().casefold() != coach_email.strip().casefold():
            continue
        instant = datetime.fromisoformat(review['startsAt'].replace('Z', '+00:00'))
        if instant >= cutoff:
            continue
        key = review['meetingKey']
        meeting = meetings.setdefault(key, {'key': key, 'startsAt': instant, 'criteria': {}})
        if instant < meeting['startsAt']:
            meeting['startsAt'] = instant
        for criterion in review['criteria']:
            rating = criterion['rating']
            if rating not in RANK:
                continue
            identity = (review['formKey'], criterion['id'])
            old = meeting['criteria'].get(identity)
            if old is None or RANK[rating] < RANK[old['rating']]:
                meeting['criteria'][identity] = {
                    'formKey': review['formKey'], 'formTitle': review['formTitle'],
                    'id': criterion['id'], 'label': criterion['label'], 'rating': rating,
                }
    return sorted(meetings.values(), key=lambda item: item['startsAt'])


def build_report(reviews, coach_email, coach_name, now):
    start, cutoff = report_window(now)
    history = _meeting_rows(reviews, coach_email, cutoff)
    previous = {}
    trend = defaultdict(lambda: {'compared': 0, 'improved': 0, 'declined': 0})
    issues = {}
    forms = {}
    result = {'coachEmail': coach_email, 'coachName': coach_name, 'start': start,
              'cutoff': cutoff, 'meetings': 0, 'assessed': 0, 'red': 0,
              'amber': 0, 'green': 0, 'gold': 0, 'recurring': 0}
    for meeting in history:
        stamp = meeting['startsAt'].astimezone(LONDON)
        month = stamp.strftime('%Y-%m')
        current = start <= stamp < cutoff
        if current:
            result['meetings'] += 1
        for identity, criterion in meeting['criteria'].items():
            rating = criterion['rating']
            prior = previous.get(identity)
            if prior in ('red', 'amber'):
                movement = trend[month]
                movement['compared'] += 1
                if RANK[rating] > RANK[prior]:
                    movement['improved'] += 1
                elif RANK[rating] < RANK[prior]:
                    movement['declined'] += 1
                if current and rating in ('red', 'amber'):
                    issues[identity] = issues.get(identity, 0) + 1
            previous[identity] = rating
            if not current:
                continue
            result['assessed'] += 1
            result[rating] += 1
            form = forms.setdefault(criterion['formKey'], {
                'title': criterion['formTitle'], 'meetings': set(), 'assessed': 0,
                'red': 0, 'amber': 0, 'criteria': {},
            })
            form['meetings'].add(meeting['key'])
            form['assessed'] += 1
            if rating in ('red', 'amber'):
                form[rating] += 1
            item = form['criteria'].setdefault(criterion['id'], {
                'label': criterion['label'], 'assessed': 0, 'red': 0, 'amber': 0,
            })
            item['assessed'] += 1
            if rating in ('red', 'amber'):
                item[rating] += 1
    result['recurring'] = len(issues)
    result['forms'] = sorted(forms.values(), key=lambda item: item['title'].casefold())
    # Six calendar months, including months with no comparable ratings. A blank
    # point is unknown, not a fabricated 0% improvement or decline.
    current_month_index = start.year * 12 + start.month - 1
    points = []
    for month_index in range(current_month_index - 5, current_month_index + 1):
        year, zero_month = divmod(month_index, 12)
        key = f'{year:04d}-{zero_month + 1:02d}'
        counts = trend.get(key)
        compared = counts['compared'] if counts else 0
        points.append({'month': key, 'compared': compared,
                       'improved': counts['improved'] if counts else 0,
                       'declined': counts['declined'] if counts else 0,
                       'improvedPct': int(counts['improved'] * 100 / compared + .5) if compared else None,
                       'declinedPct': int(counts['declined'] * 100 / compared + .5) if compared else None})
    result['trend'] = points
    return result
