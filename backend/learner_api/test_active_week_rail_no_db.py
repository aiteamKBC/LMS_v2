from copy import deepcopy
import sqlite3
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from .active_week_rail import active_week_rows, owned_component_week_sql
from .builder_activity_dates import align_reading_windows, delivery_week


class ActiveWeekRailTests(SimpleTestCase):
    def test_component_placement_sql_rebinds_only_inside_saved_owner_module(self):
        with sqlite3.connect(':memory:') as db:
            db.create_function('btrim', 1, lambda value: value.strip())
            db.executescript('''CREATE TABLE weeks(id TEXT,module_id TEXT,status TEXT);
                CREATE TABLE components(id TEXT,module_id TEXT,week_id TEXT,saved_module TEXT,saved_week TEXT);
                INSERT INTO weeks VALUES ('OLD','M','inactive'),('LIVE','M','active'),
                    ('EMPTY','M',''),('FOREIGN','OTHER','active');
                INSERT INTO components VALUES ('MOVED','M','LIVE','M','OLD'),
                    ('FALLBACK','M','OLD','M','EMPTY'),('HIDDEN','M','OLD','M','OLD'),
                    ('FOREIGN','OTHER','FOREIGN','M','EMPTY');''')
            before = list(db.iterdump())
            rows = db.execute('SELECT c.id,' + owned_component_week_sql() + ''' FROM components c
                LEFT JOIN weeks current_week ON current_week.id=c.week_id
                    AND current_week.module_id=c.saved_module AND c.module_id=c.saved_module
                LEFT JOIN weeks saved_week ON saved_week.id=c.saved_week AND saved_week.module_id=c.saved_module''').fetchall()
            self.assertEqual(dict(rows), {'MOVED': 'LIVE', 'FALLBACK': 'EMPTY', 'HIDDEN': None, 'FOREIGN': 'EMPTY'})
            self.assertEqual(list(db.iterdump()), before)

    def test_current_curriculum_rail_preserves_empty_reading_masterclass_and_undated(self):
        authored = [{'id': wid, 'module_catalogue_id': 'M', 'title': title}
                    for wid, title in [('MASTER', 'Masterclass'), ('EMPTY', 'Empty week'),
                                       ('READ', 'Reading Week'), ('LEGACY', 'Lecture 16/12/2026'),
                                       ('UNKNOWN', 'General materials')]]
        original = deepcopy(authored)
        def dates(cursor, mids, *, week_windows):
            self.assertEqual(mids, ['M'])
            week_windows.update({('M', 'LEGACY'): {'start': '2026-12-16', 'end': '2026-12-22'}})
        with patch('learner_api.active_week_rail.read_builder_activity_dates', side_effect=dates):
            result = active_week_rows(MagicMock(), [{'id': 'M', 'title': 'Module'}], authored,
                [{'moduleId': 'M', 'weekId': 'INACTIVE', 'id': 'M:70'}], '2026-12-16')
        self.assertEqual([r['weekId'] for r in result], ['MASTER', 'EMPTY', 'READ', 'LEGACY', 'UNKNOWN'])
        self.assertEqual([r['weekNumber'] for r in result], [1, 2, 3, 4, 5])
        self.assertEqual([r['id'] for r in result], ['M:1', 'M:2', 'M:3', 'M:4', 'M:5'])
        self.assertEqual(result[2]['kind'], 'reading-week')
        self.assertEqual([r['weekId'] for r in result if r['status'] == 'current'], ['LEGACY'])
        self.assertEqual(result[-1]['status'], 'unscheduled')
        self.assertEqual((result[-1]['startDate'], result[-1]['endDate']), ('', ''))
        self.assertEqual(authored, original)

    def test_reading_weeks_use_bounded_weekly_lecture_dates_without_changing_evidence(self):
        def lecture(wid, day):
            return {'id': wid, 'title': 'Lecture', 'components': [{'type': 'live-session',
                    'title': 'Live', 'settings': {'sessionDate': day}}]}
        weeks = [lecture('L10', '2026-12-16'),
                 {'id': 'R1', 'title': 'Reading Week', 'sessionDate': '2026-12-16', 'components': []},
                 {'id': 'R2', 'title': 'Reading Week', 'sessionDate': '2026-12-23', 'components': []},
                 lecture('L11', '2027-01-06')]
        original = deepcopy(weeks)
        placements = [delivery_week('M', week) for week in weeks]
        align_reading_windows(weeks, placements)
        self.assertEqual([p['start'] for p in placements],
                         ['2026-12-16', '2026-12-23', '2026-12-30', '2027-01-06'])
        self.assertEqual(weeks, original)
        for missing in (0, 3):
            changed = deepcopy(weeks)
            changed[missing]['components'] = []
            projected = [delivery_week('M', week) for week in changed]
            before = deepcopy(projected)
            align_reading_windows(changed, projected)
            self.assertEqual(projected, before)

    def test_reading_windows_do_not_override_explicit_study_or_nonweekly_dates(self):
        for finish, study in [('2027-01-07', False), ('2027-01-06', True)]:
            weeks = [{'id': 'A', 'title': 'Lecture', 'components': [{'type': 'live-session', 'title': '',
                        'settings': {'sessionDate': '2026-12-23'}}]},
                     {'id': 'R', 'title': 'Reading Week', 'components': [], 'sessionDate': '2026-12-24'},
                     {'id': 'B', 'title': 'Lecture', 'components': [{'type': 'live-session', 'title': '',
                        'settings': {'sessionDate': finish}}]}]
            if study:
                weeks[1].update(studyWeekStartDate='2026-12-28', studyWeekEndDate='2027-01-03')
            projected = [delivery_week('M', week) for week in weeks]
            before = deepcopy(projected)
            align_reading_windows(weeks, projected)
            self.assertEqual(projected, before)
