"""SELECT-only Development parity check; prints aggregate counts, never learner rows."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learner_api.free_course_hours import HOURS_SQL, activity_seconds
from scripts.verify_inclusion_canonical_targets import connect_development


def verify(connection, learner_id, course_name, expected_seconds, expected_activities):
    course_ids = connection.execute(
        'SELECT id FROM curriculum.free_courses WHERE lower(course_name)=lower(%s)',
        [course_name],
    ).fetchall()
    assert len(course_ids) == 1, 'Course identity must be unambiguous.'
    course_id = course_ids[0][0]
    rows = connection.execute(HOURS_SQL, [learner_id, [course_id]]).fetchall()
    awards = activity_seconds(rows)
    assert len(awards) == expected_activities, 'Eligible activity count differs.'
    assert all(row[3] is not None for row in rows), 'Missing historical award.'
    assert sum(awards.values()) == expected_seconds, 'Historical actual differs.'

    # Compare the complete eligible population using the identical joins/filters.
    sql = HOURS_SQL.replace('SELECT progress.free_course_ref,',
                            'SELECT progress.learner_id,progress.free_course_ref,', 1)
    sql = sql.replace('WHERE progress.learner_id=%s\n      AND progress.free_course_ref=ANY(%s)',
                      'WHERE TRUE')
    grouped = defaultdict(list)
    for owner, *row in connection.execute(sql):
        grouped[owner].append(tuple(row))
    unchanged = 0
    for owner, owner_rows in grouped.items():
        if owner == learner_id:
            continue
        before = activity_seconds([(course, component, expected, None)
                                   for course, component, expected, historical in owner_rows])
        assert activity_seconds(owner_rows) == before, 'Another learner award changed.'
        unchanged += 1
    other_historical = connection.execute('''SELECT count(*)
        FROM "Learner".learner_free_course_progress
        WHERE learner_id<>%s AND historical_actual_seconds IS NOT NULL''', [learner_id]).fetchone()[0]
    assert other_historical == 0, 'Other historical awards require review.'
    assigned_owners = connection.execute(
        'SELECT count(DISTINCT learner_id) FROM "Learner".learner_free_courses WHERE learner_id<>%s',
        [learner_id],
    ).fetchone()[0]
    return dict(environment='verified Development', transaction='read-only',
                activities=len(awards), actual_seconds=sum(awards.values()),
                other_assigned_learners=assigned_owners,
                other_learners_with_eligible_awards_unchanged=unchanged,
                other_historical_rows=other_historical,
                writes=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--learner-id', type=int, required=True)
    parser.add_argument('--course-name', required=True)
    parser.add_argument('--expected-seconds', type=int, required=True)
    parser.add_argument('--expected-activities', type=int, required=True)
    args = parser.parse_args()
    with connect_development() as connection:
        print(json.dumps(verify(connection, args.learner_id, args.course_name,
                                args.expected_seconds, args.expected_activities), sort_keys=True))
